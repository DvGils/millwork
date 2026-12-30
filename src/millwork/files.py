"""Files: uploads streamed into a per-session directory, fetched over the socket.

A ``FileRef`` is what an upload becomes and what a page
shows; on the wire it carries the id, name, size and type, never the path. The
bytes travel over the session's own socket, so a file has no URL.
"""

from __future__ import annotations

import contextlib
import inspect
import logging
import mimetypes
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
import unicodedata
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field

from millwork import marks

if TYPE_CHECKING:
    from millwork.session import Session

log = logging.getLogger("millwork.files")


class FileRef(BaseModel):
    """A file the session holds. ``path`` stays on the server."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    size: int
    mime: str
    path: Path = Field(exclude=True)
    session: str = Field(exclude=True)
    node: str | None = Field(default=None, exclude=True)

    def __millwork_wire__(self) -> dict[str, Any]:
        # The tab fetches the bytes over its socket by id; a file has no URL.
        return self.model_dump(mode="json")

    @property
    def kind(self) -> str:
        major = self.mime.split("/")[0]
        if major in ("image", "audio", "video"):
            return major
        if self.mime == "application/pdf":
            return "pdf"
        if major == "text" or self.mime in ("application/json",):
            return "text"
        return "file"


def bare_path(path: str) -> str:
    """The page an address is of, however it is written."""
    return unquote(marks.bare(path))


# The name of a session's directory, which is the session's id.
_SESSION_DIR = re.compile(r"[A-Za-z0-9_-]{22}")


def _plain_type(mime: str | None) -> str | None:
    """A declared type as one ``type/subtype`` and an encoding at most. A
    browser reads anything else in such a line in ways of its own, so what
    is not plainly a type is no type."""
    if not mime:
        return None
    bare, _, rest = mime.partition(";")
    bare = bare.strip().lower()
    if not re.fullmatch(r"[a-z0-9][\w.+-]*/[a-z0-9][\w.+-]*", bare, re.ASCII):
        return None
    charset = re.fullmatch(r"\s*charset=([\w.:-]+)\s*", rest, re.ASCII | re.IGNORECASE)
    return f"{bare}; charset={charset[1]}" if charset else bare


class Reject(Exception):
    """An upload refused, with the reason. ``key`` names the theme string that
    says it to the person, filled with ``vars``; without one, as for a
    refusal of the app's own, the reason itself is what they read."""

    def __init__(
        self,
        reason: str,
        status: int = 400,
        *,
        key: str | None = None,
        vars: Mapping[str, Any] | None = None,
    ) -> None:
        self.reason = reason
        self.status = status
        self.key = key
        self.vars = dict(vars or {})
        super().__init__(reason)


def fits(size: int, max_bytes: int) -> None:
    """Refuse a file that says it is larger than an upload may be."""
    if size > max_bytes:
        mb = max_bytes // (1024 * 1024)
        raise Reject(f"the file is larger than {mb} MB", key="file_too_large", vars={"mb": mb})


# Magic bytes for the formats worth checking; anything else is accepted by extension.
_MAGIC: dict[str, tuple[bytes, ...]] = {
    "pdf": (b"%PDF",),
    "png": (b"\x89PNG",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "gif": (b"GIF87a", b"GIF89a"),
    "webp": (b"RIFF",),
    # One with nothing in it has only the end of its list of files.
    "zip": (b"PK\x03\x04", b"PK\x05\x06"),
    "docx": (b"PK\x03\x04",),
    "xlsx": (b"PK\x03\x04",),
    "pptx": (b"PK\x03\x04",),
}
# How an Office file starts once it has a password. Word and Excel wrap it in
# the container of their older formats.
_LOCKED = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OFFICE = {"docx", "xlsx", "pptx"}
_TEXT = {"txt", "md", "csv", "tsv", "json", "xml", "yaml", "yml", "html", "py"}
# What a file in UTF-16 or UTF-32 starts with.
_MARKS = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")

# What stands in a file's name for more than itself: what separates folders,
# and the rest of what Windows takes in no name.
_NOT_IN_A_NAME = frozenset('/\\:*?"<>|')
# Kinds of characters nobody sees: controls, marks that turn the direction of
# the text, halves of a pair, and ones that mean nothing outside one system.
_UNSEEN = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})
# Of those, the two that join letters or keep them apart, which Persian and
# Hindi are spelled with, and an emoji of several.
_JOINERS = frozenset("\u200c\u200d")
_PLAIN = re.compile(r"[\w.\- ()\[\]]*")
_NOT_PLAIN = re.compile(r"[^\w.\-]+")
# Device names Windows refuses as file names, whatever the extension.
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(10)),
    *(f"LPT{i}" for i in range(10)),
}


def _cut(name: str, most: int = 200) -> str:
    """A long name, cut in the stem and never in the extension: that decides
    the content check, the accept list and the MIME type."""
    if len(name) <= most:
        return name
    suffix = Path(name).suffix[:20]
    return name[: most - len(suffix)] + suffix


def _seen(name: str) -> str:
    """A name with one ``_`` for each run of what it cannot hold."""
    out, run = "", False
    for c in name:
        good = c not in _NOT_IN_A_NAME and unicodedata.category(c) not in _UNSEEN
        good = good or c in _JOINERS
        if good or not run:
            out += c if good else "_"
        run = not good
    return out


def safe_name(name: str) -> str:
    """The name of a file as a person gave it, fit to be one on any system:
    without a folder, and without what a name cannot hold. Letters with their
    accents come as one character each, where an older Mac sends two."""
    # A tab can send any length, and putting accents on letters takes some
    # versions of Python a time that grows with its square. So what is far
    # too long is cut first.
    base = _cut(Path(name).name.rstrip(". "), 1000)
    base = _cut(unicodedata.normalize("NFC", base))
    # A trailing dot or space is dropped by Windows, so the name would differ.
    cleaned = (base if _PLAIN.fullmatch(base) else _seen(base)).rstrip(". ") or "file"
    if cleaned.split(".", 1)[0].upper() in _RESERVED:
        cleaned = "_" + cleaned
    return _cut(cleaned)


def _wide(head: bytes) -> bool:
    """Whether a file starts as UTF-16 or UTF-32, the text that has NUL bytes
    in it. Either says so with its mark. UTF-16 without one is known while it
    is plain Latin, where every other byte is NUL."""
    if head.startswith(_MARKS):
        return True
    first, second = head[0::2], head[1::2]
    return len(head) > 1 and ((not any(first) and all(second)) or (not any(second) and all(first)))


def check_content(name: str, head: bytes) -> None:
    ext = Path(name).suffix.lower().lstrip(".")
    if not head:
        raise Reject("the file is empty", key="file_empty")
    if ext in _MAGIC:
        if ext in _OFFICE and head.startswith(_LOCKED):
            raise Reject("the file may be locked with a password", key="file_locked")
        if not any(head.startswith(m) for m in _MAGIC[ext]):
            raise Reject(f"the file is not a valid .{ext}", key="file_not_valid", vars={"ext": ext})
        if ext == "webp" and b"WEBP" not in head[:16]:
            raise Reject(
                "the file is not a valid .webp", key="file_not_valid", vars={"ext": "webp"}
            )
    elif ext in _TEXT:
        # Text in whatever encoding it was saved in, which a spreadsheet's
        # export seldom leaves as UTF-8. The bytes are the app's to decode.
        # A NUL byte is what tells another kind of file from text.
        if 0 in head and not _wide(head):
            raise Reject("the file is not text", key="file_not_text")


def _owner() -> str:
    """What tells one user's store from another's in a shared temp directory."""
    if hasattr(os, "getuid"):
        return str(os.getuid())
    import getpass

    return re.sub(r"[^\w.\- ()\[\]]+", "_", getpass.getuser())


class Origin(NamedTuple):
    """Where an upload was begun, and whose it is once it is in."""

    node: str
    page: str
    """The address of the page, without its query."""
    stays: bool
    """Whether the component goes with every page, as one in an assistant."""
    whose: Literal["app", "handler", "draft"]
    """The app's from then on, a handler's that is still to be told of it, or
    of a form or a chat that has not been sent."""


class Files:
    """Configuration and the store. One per app."""

    def __init__(
        self,
        root: Path | str | None = None,
        *,
        max_session_mb: int = 200,
        default_max_mb: int = 50,
        max_total_mb: int = 2000,
    ) -> None:
        self.root = (
            Path(root) if root else Path(tempfile.gettempdir()) / f"millwork-files-{_owner()}"
        )
        self.max_session_mb = max_session_mb
        self.max_total_mb = max_total_mb
        self.max_session_bytes = max_session_mb * 1024 * 1024
        self.default_max_bytes = default_max_mb * 1024 * 1024
        self.max_total_bytes = max_total_mb * 1024 * 1024
        # Bytes on disk per session, counted as they are written so that uploads
        # in flight hold their space against both quotas. Writers run in worker
        # threads, so the check and the count move together under one lock.
        self._usage: dict[str, int] = {}
        self._lock = threading.Lock()

    def used(self, session_id: str | None = None) -> int:
        """Bytes held by one session, or by every session together."""
        with self._lock:
            if session_id is not None:
                return self._usage.get(session_id, 0)
            return sum(self._usage.values())

    def _take(self, session: Session[Any], size: int) -> None:
        """Hold ``size`` more bytes for the session, or refuse: against its quota,
        the process's, and a session that has closed meanwhile (its space is gone)."""
        with self._lock:
            if session.closed:
                raise Reject("the session closed", 410)
            held = self._usage.get(session.id, 0)
            if held + size > self.max_session_bytes:
                raise Reject("the session's file quota is used up", 413, key="file_quota")
            if sum(self._usage.values()) + size > self.max_total_bytes:
                raise Reject("the server's file space is used up", 507, key="file_space")
            self._usage[session.id] = held + size

    def _release(self, session_id: str, size: int) -> None:
        with self._lock:
            left = self._usage.get(session_id, 0) - size
            if left > 0:
                self._usage[session_id] = left
            else:
                self._usage.pop(session_id, None)

    # ------------------------------------------------------------- directories

    def session_dir(self, session_id: str) -> Path:
        return self.root / session_id

    def _ensure_root(self) -> None:
        """The root is ours alone: created private, and never a path someone else owns.

        Windows has no file mode or owner id to check; its temp directory is
        per user already, and a root given explicitly is the app's own."""
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self._own_root():
            return
        if self.root.stat().st_mode & 0o077:
            os.chmod(self.root, 0o700)

    def _own_root(self) -> bool:
        """Whether there is a root, which is then this user's own. One that
        is another user's raises, and so does a link another user put in its
        place: in a temporary directory anyone can make the name first, and
        a link there stands for whatever its maker pointed it at."""
        try:
            at = os.lstat(self.root)
        except FileNotFoundError:
            return False
        if not hasattr(os, "getuid"):
            return True
        if at.st_uid != os.getuid() or self.root.stat().st_uid != os.getuid():
            raise RuntimeError(
                f"files root {self.root} is owned by another user. Remove it, or "
                "give the app a folder of its own with App(files=...)"
            )
        return True

    def discard(self, session_id: str) -> None:
        with self._lock:
            self._usage.pop(session_id, None)
        shutil.rmtree(self.session_dir(session_id), ignore_errors=True)

    def keep(self, session_ids: Collection[str]) -> None:
        """Mark the directories of these sessions as in use now. A sweep goes
        by when a directory was last changed, and one that only holds files
        does not change, so a process says in this way which are its own."""
        for session_id in session_ids:
            with contextlib.suppress(OSError):
                os.utime(self.session_dir(session_id))

    def sweep(self, older_than: float) -> int:
        """Remove session directories untouched for ``older_than`` seconds. Startup only.

        The root may be shared with other processes of the same user, whose
        sessions are alive. Each keeps its own directories from this with
        ``keep``, far more often than ``older_than``."""
        if not self._own_root() or not self.root.is_dir():
            return 0
        cutoff = time.time() - older_than
        removed = 0
        for d in self.root.iterdir():
            # Only what a session left: a directory by a session's id, and
            # never what a link by such a name points at.
            if not _SESSION_DIR.fullmatch(d.name):
                continue
            try:
                at = d.lstat()
                if stat.S_ISDIR(at.st_mode) and at.st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed

    # ------------------------------------------------------------- storing

    def store(
        self,
        session: Session[Any],
        name: str,
        chunks: Iterable[bytes],
        *,
        mime: str | None = None,
        max_bytes: int | None = None,
        accept: list[str] | None = None,
        check: bool = True,
        node: str | None = None,
    ) -> FileRef:
        """Write a file into the session's directory from an iterable of chunks."""
        writer = self.begin(
            session, name, mime=mime, max_bytes=max_bytes, accept=accept, check=check, node=node
        )
        try:
            for chunk in chunks:
                writer.write(chunk)
            return writer.finish()
        except BaseException:
            writer.abort()
            raise

    def begin(
        self,
        session: Session[Any],
        name: str,
        *,
        mime: str | None = None,
        max_bytes: int | None = None,
        accept: list[str] | None = None,
        check: bool = True,
        node: str | None = None,
        origin: Origin | None = None,
    ) -> FileWriter:
        """Start a file in the session's directory; ``write`` chunks, then ``finish``.

        The extension is checked here, the size, the quota and the content as the
        chunks come. ``mime`` is only used when the extension says nothing; what a
        browser declares is never trusted.
        """
        name = safe_name(name)
        ext = Path(name).suffix.lower()
        if accept:
            allowed = {a.lower() if a.startswith(".") else "." + a.lower() for a in accept}
            # One can have more than one dot in it, as .tar.gz does.
            if not name.lower().endswith(tuple(allowed)):
                expected = ", ".join(sorted(allowed))
                raise Reject(
                    f"{ext or 'this type'} is not accepted; expected {expected}",
                    key="file_not_accepted",
                    vars={"expected": expected},
                )
        file_id = secrets.token_urlsafe(12)
        self._ensure_root()
        directory = self.session_dir(session.id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return FileWriter(
            self,
            session,
            file_id=file_id,
            name=name,
            # The name on disk is the store's own, and an app hands it to
            # other programs: nothing of the person's but a plain extension.
            path=directory / f"{file_id}{_NOT_PLAIN.sub('_', ext)[:20]}",
            mime=mime,
            limit=max_bytes or self.default_max_bytes,
            check=check,
            node=node,
            origin=session.files.origin(node) if origin is None and node is not None else origin,
        )


class FileWriter:
    """One file being written: validates as it goes, registers on ``finish``.

    ``write`` and ``finish`` are plain blocking calls, short enough for a thread
    per chunk; nothing waits inside them.
    """

    def __init__(
        self,
        files: Files,
        session: Session[Any],
        *,
        file_id: str,
        name: str,
        path: Path,
        mime: str | None,
        limit: int,
        check: bool,
        node: str | None,
        origin: Origin | None,
    ) -> None:
        self._files = files
        self._session = session
        self.id = file_id
        self.name = name
        self.path = path
        self._mime = _plain_type(mime)
        self._limit = limit
        self._node = node
        self.origin = origin
        self._size = 0
        # Bytes counted against the quotas so far: exactly what abort gives back.
        self._reserved = 0
        self._head = b""
        self._checked = not check
        # Writes and the finish run in a thread, the abort on the loop: one
        # at a time, so an abort cannot pull the file from under a write.
        self._lock = threading.Lock()
        self.ref: FileRef | None = None
        """The file, once finished."""
        self._fh: Any = path.open("wb")
        self._done = False

    def write(self, chunk: bytes) -> None:
        with self._lock:
            self._write(chunk)

    def _write(self, chunk: bytes) -> None:
        if self._done:
            raise Reject("the upload is over")
        if not chunk:
            return
        try:
            if len(self._head) < 64:
                self._head += chunk[: 64 - len(self._head)]
            if self._size + len(chunk) > self._limit:
                mb = self._limit // (1024 * 1024)
                raise Reject(
                    f"the file is larger than {mb} MB", 413, key="file_too_large", vars={"mb": mb}
                )
            self._files._take(self._session, len(chunk))
            self._reserved += len(chunk)
            self._size += len(chunk)
            if not self._checked and len(self._head) >= 16:
                # Enough bytes to know the format: reject before the rest streams in.
                check_content(self.name, self._head)
                self._checked = True
            self._fh.write(chunk)
        except BaseException:
            self._abort()
            raise

    def finish(self) -> FileRef:
        with self._lock:
            return self._finish()

    def _finish(self) -> FileRef:
        if self._done:
            raise Reject("the upload is over")
        try:
            if not self._checked:
                check_content(self.name, self._head)
            self._fh.close()
        except BaseException:
            self._abort()
            raise
        self._done = True
        guessed = mimetypes.guess_type(self.name)[0]
        ref = FileRef(
            id=self.id,
            name=self.name,
            size=self._size,
            mime=guessed or self._mime or "application/octet-stream",
            path=self.path,
            session=self._session.id,
            node=self._node,
        )
        self._session.files.register(ref, self.origin)
        self.ref = ref
        return ref

    def abort(self) -> None:
        """Nothing half-written is left behind. Safe to call more than once."""
        with self._lock:
            self._abort()

    def _abort(self) -> None:
        if self._done:
            return
        self._done = True
        self._files._release(self._session.id, self._reserved)
        self._reserved = 0
        with contextlib.suppress(Exception):
            self._fh.close()
        self.path.unlink(missing_ok=True)


class SessionFiles:
    """The files one session holds."""

    def __init__(self, session: Session[Any]) -> None:
        self._session = session
        self._refs: dict[str, FileRef] = {}
        self._passing: set[str] = set()
        # Uploads that no handler was given yet, and where each was begun: a
        # file a person chose in a form or a chat and has not sent, and one
        # that an ``on_upload`` is still to hear of.
        self._unsent: dict[str, Origin] = {}

    def register(self, ref: FileRef, origin: Origin | None = None) -> None:
        self._refs[ref.id] = ref
        if origin is not None and origin.whose != "app":
            self._unsent[ref.id] = origin

    def origin(self, node: str, page: str | None = None) -> Origin:
        """Where an upload for this node is begun: on ``page``, which is what
        the tab had on the screen, or on the page the session is on."""
        session = self._session
        tree = session.tree
        component = tree.components.get(node) if tree is not None else None
        kind = getattr(component, "type", None)
        whose: Literal["app", "handler", "draft"] = "app"
        if kind in ("Form", "Chat"):
            whose = "draft"
        elif kind == "FileUpload" and getattr(component, "on_upload", None) is not None:
            whose = "handler"
        return Origin(
            node,
            bare_path(session.path if page is None else page),
            tree is not None and tree.stays(node),
            whose,
        )

    def left(self, origin: Origin) -> bool:
        """Whether the person has gone to another page than the one an upload
        was begun on. That page may have a component by the same id. While a
        page is still being opened nothing is left yet: when it does not
        come, the session stays where it was."""
        if self._session.tree is None or origin.stays:
            return False
        return origin.page != bare_path(self._session.path)

    def sent(self, *file_ids: str) -> dict[str, Origin]:
        """These are given to a handler: of an upload, a form that was
        submitted or a message that was sent. From here they are the app's
        to keep. What is returned undoes it."""
        return {i: self._unsent.pop(i) for i in file_ids if i in self._unsent}

    def not_sent(self, given: Mapping[str, Origin]) -> None:
        """The handler these were meant for does not run after all."""
        self._unsent.update((i, origin) for i, origin in given.items() if i in self._refs)
        self.drop_unsent()

    def drop_unsent(self) -> None:
        """Forget the files that no handler was given, when their page is
        left. One in a form or a chat goes with that as well, when it is
        closed, as the tab's draft does. An upload does not: its place can be
        off the page for a moment, and its handler is told all the same."""
        tree = self._session.tree
        if tree is None:
            return
        page = bare_path(self._session.path)
        for file_id, origin in list(self._unsent.items()):
            missing = origin.node not in tree.nodes
            if self.left(origin) or (missing and (origin.whose == "draft" or origin.page != page)):
                self.remove(file_id)

    def forget(self) -> None:
        """The session is over and its files are deleted: none are listed."""
        self._refs.clear()
        self._passing.clear()
        self._unsent.clear()

    def get(self, file_id: str) -> FileRef | None:
        """The file with this id, or ``None``."""
        return self._refs.get(file_id)

    def all(self) -> list[FileRef]:
        """Every file the session holds."""
        return list(self._refs.values())

    def passing(self, file_id: str) -> None:
        """Mark a file as one that is only on its way to the tab: a copy made
        for a download. It is forgotten once the tab has its bytes, so that
        a button pressed a hundred times holds one copy at a time and not a
        hundred against the session's quota."""
        self._passing.add(file_id)

    def served(self, file_id: str) -> None:
        """The tab has all of a file's bytes."""
        if file_id in self._passing:
            self.remove(file_id)

    def remove(self, file_id: str) -> bool:
        """Forget a file and delete it from disk; its quota is freed. False if unknown."""
        self._passing.discard(file_id)
        self._unsent.pop(file_id, None)
        ref = self._refs.pop(file_id, None)
        if ref is None:
            return False
        self._session.app.files._release(ref.session, ref.size)
        ref.path.unlink(missing_ok=True)
        return True

    def add(self, content: bytes | str | Path, *, name: str, mime: str | None = None) -> FileRef:
        """Make a session file from server-side data or an existing path."""
        if isinstance(content, Path):
            data: Iterable[bytes] = _read_chunks(content)
        elif isinstance(content, str):
            data = [content.encode("utf-8")]
        else:
            data = [content]
        files = self._session.app.files
        return files.store(
            self._session, name, data, mime=mime, max_bytes=files.max_session_bytes, check=False
        )


def _read_chunks(path: Path, size: int = 1 << 16) -> Iterable[bytes]:
    with path.open("rb") as fh:
        while chunk := fh.read(size):
            yield chunk


def content_to_file(
    session: Session[Any], content: Any, name: str, mime: str | None, *, passing: bool = False
) -> FileRef:
    """What ``Download`` and ``s.download`` accept: a FileRef, bytes, text or a callable.
    A file made here with ``passing`` is the session's until the tab has it."""
    if callable(content):
        content = content()
    if inspect.isawaitable(content):
        if inspect.iscoroutine(content):
            content.close()
        raise TypeError(
            f"the content of {name} is still to be awaited. A handler awaits it "
            "first, as in s.download(name, await make())"
        )
    if isinstance(content, FileRef):
        return content
    if isinstance(content, bytes | bytearray):
        ref = session.files.add(bytes(content), name=name, mime=mime)
    elif isinstance(content, str):
        ref = session.files.add(content, name=name, mime=mime or "text/plain")
    elif isinstance(content, Path):
        ref = session.files.add(content, name=name, mime=mime)
    else:
        raise TypeError(f"cannot download a {type(content).__name__}")
    if passing:
        session.files.passing(ref.id)
    return ref

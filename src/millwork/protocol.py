"""The wire protocol between a session on the server and a tab in the browser.

Every message is JSON inside an envelope ``{"seq": n, "msg": {...}}``. The
server numbers what it sends so a reconnecting tab can say how far it got;
the client numbers its own messages the same way for logging. ``msg.type``
discriminates the payload.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter

PROTOCOL_VERSION = 5


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Node(Wire):
    """One node of a page. Children are ids, so a page is a flat table."""

    id: str
    type: str
    props: dict[str, Any] = Field(default_factory=dict)
    children: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- server -> client


class Mount(Wire):
    type: Literal["mount"] = "mount"
    root: str
    nodes: dict[str, Node]
    title: str | None = None
    # Where the page is, with its query. A tab that comes back is given the
    # page the session is on by then, and may have missed how it got there.
    path: str | None = None
    # The visits of the session to its pages, counted, and the one this page
    # was come to with. Asked for again with another query it is the same
    # page on a new visit, and a tab keeps what it holds of it.
    visit: int = 0
    since: int = 0
    # The highlights on the page, which a tab that is given a page has
    # none of yet.
    marks: list[dict[str, Any]] = Field(default_factory=list)


class SetOp(Wire):
    op: Literal["set"] = "set"
    id: str
    props: dict[str, Any]


class UnsetOp(Wire):
    op: Literal["unset"] = "unset"
    id: str
    keys: list[str]


class SpliceOp(Wire):
    """A long list prop that changed in places. Each edit is ``(start, delete,
    items)`` in positions of the list as the tab has it, in ascending order
    and without overlap, so the tab rebuilds the list in one pass and every
    item the edits leave alone stays the object it was."""

    op: Literal["splice"] = "splice"
    id: str
    prop: str
    edits: list[tuple[int, int, list[Any]]]


class ChildrenOp(Wire):
    op: Literal["children"] = "children"
    id: str
    children: list[str]


class AddOp(Wire):
    op: Literal["add"] = "add"
    node: Node


class RemoveOp(Wire):
    op: Literal["remove"] = "remove"
    id: str


PatchOp = Annotated[
    SetOp | UnsetOp | SpliceOp | ChildrenOp | AddOp | RemoveOp, Field(discriminator="op")
]


class Patch(Wire):
    type: Literal["patch"] = "patch"
    ops: list[PatchOp]


class Stream(Wire):
    """A chunk of the chat stream addressed to a Chat node. Never touches the tree."""

    type: Literal["stream"] = "stream"
    node: str
    chunk: dict[str, Any]


class Command(Wire):
    type: Literal["command"] = "command"
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class SessionInfo(Wire):
    type: Literal["session"] = "session"
    id: str
    resume: str
    protocol: int = PROTOCOL_VERSION
    # Custom component versions, so a tab that outlived a deploy fetches fresh sources.
    components: dict[str, str] = Field(default_factory=dict)
    # The number of the last message heard of the tab this is said to.
    heard: int | None = None


class Ask(Wire):
    type: Literal["ask"] = "ask"
    request: str
    node: str
    timeout: float | None = None


class ServerError(Wire):
    type: Literal["error"] = "error"
    message: str
    fatal: bool = False


class Head(Wire):
    """A byte stream for a request starts: its metadata. Binary frames follow, then
    the ``reply``."""

    type: Literal["head"] = "head"
    request: str
    payload: Any = None


class Reply(Wire):
    """The end of a request: what it produced, or why it failed. Unnumbered: a
    request lives within one socket connection and is never replayed.

    With an error, the payload can be a word for the tab about it: ``left``
    for an upload whose page the session is not on any more."""

    type: Literal["reply"] = "reply"
    request: str
    payload: Any = None
    error: str | None = None


ServerMessage = Annotated[
    Mount | Patch | Stream | Command | SessionInfo | Ask | ServerError | Head | Reply,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------- client -> server


# As long as the path of a page gets, with its query: what a server takes
# as the address of a request is no longer than this.
PATH_LIMIT = 16 * 1024


class Hello(Wire):
    type: Literal["hello"] = "hello"
    path: str = Field(max_length=PATH_LIMIT)
    session: str | None = None
    resume: str | None = None
    seq: int = 0
    protocol: int = PROTOCOL_VERSION
    # The bundle the tab runs, as its page named it. A client that is not
    # the bundle names none.
    bundle: str | None = None
    # The browser's time zone by its name, such as Europe/Amsterdam.
    timezone: str | None = Field(None, max_length=64)
    # The theme the tab is drawn in, by its stamp. A client that draws
    # nothing names none.
    theme: str | None = Field(None, max_length=64)
    # What this tab calls itself for as long as its page is loaded. It numbers
    # its messages, and sends again what the session had not heard when a
    # connection went. A client that sends nothing again names nothing.
    line: str | None = Field(None, max_length=32)
    # The id of who the page was drawn for, as its header names them, for a
    # tab that runs the bundle.
    user: str | None = None


# A node's id, which the server made and a tab says back.
NodeId = Annotated[str, Field(max_length=4096)]


def _one_line(name: str) -> str:
    if not name.isprintable():
        raise ValueError("a name is plain text on one line")
    return name


# What happened on a node, or what is asked of it: a word of its component's,
# or a few. It is written to the log as it came, so it is short and has
# nothing in it that ends a line.
EventName = Annotated[str, Field(min_length=1, max_length=64), AfterValidator(_one_line)]
# Printable ASCII, short: it goes into every binary frame's header as is.
RequestId = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[\x21-\x7e]+$")]


class Event(Wire):
    type: Literal["event"] = "event"
    node: NodeId
    name: EventName
    payload: Any = None
    # What the tab calls this one event, when it waits to hear that the
    # session is done with it. It is said back as it came.
    tag: str | None = Field(default=None, max_length=32)
    # The visit of a page the tab had on the screen, as its mount counts them.
    # The session can be on the next one by the time this comes in, with a
    # node of the same id on it.
    visit: int | None = None


class Answer(Wire):
    type: Literal["answer"] = "answer"
    request: RequestId
    payload: Any = None


class Navigate(Wire):
    type: Literal["navigate"] = "navigate"
    path: str = Field(max_length=PATH_LIMIT)
    # What the tab calls this one, which the page that comes of it says back.
    # The browser's own buttons can be further on by then.
    asked: int | None = None


class Request(Wire):
    """Something the session answers over the socket without a render: a handler's
    return value (a Combobox ``search``), a file (``file``), or an upload (``upload``,
    where ``size`` bytes follow as binary frames). The ``reply`` carries ``request``."""

    type: Literal["request"] = "request"
    node: NodeId
    name: EventName
    request: RequestId
    payload: Any = None
    size: int | None = Field(default=None, ge=0)


class Cancel(Wire):
    type: Literal["cancel"] = "cancel"
    request: RequestId


ClientMessage = Annotated[
    Hello | Event | Answer | Navigate | Request | Cancel, Field(discriminator="type")
]


class Envelope(Wire):
    seq: int
    msg: ServerMessage | ClientMessage


server_message = TypeAdapter(ServerMessage)
client_message = TypeAdapter(ClientMessage)


def pack(seq: int, msg: BaseModel) -> str:
    """Serialise one message for the wire."""
    return Envelope(seq=seq, msg=msg).model_dump_json()  # type: ignore[arg-type]


def unpack_client(text: str) -> tuple[int, Hello | Event | Answer | Navigate | Request | Cancel]:
    """Parse one message from the browser. Raises ``pydantic.ValidationError``."""
    env = Envelope.model_validate_json(text)
    msg = client_message.validate_python(env.msg.model_dump())
    return env.seq, msg


# ---------------------------------------------------------------- binary frames

# A chunk of a request's byte stream, either direction: one byte with the length
# of the request id, the id in ASCII, then the bytes. Ids are short and ASCII by
# construction (the tab makes them), so the header is at most 33 bytes.
MAX_REQUEST_ID = 32


def pack_frame(request: str, data: bytes) -> bytes:
    rid = request.encode("ascii")
    if not 0 < len(rid) <= MAX_REQUEST_ID:
        raise ValueError("request id must be 1 to 32 ASCII characters")
    return bytes([len(rid)]) + rid + data


def unpack_frame(frame: bytes) -> tuple[str, bytes]:
    """Raises ``ValueError`` for a frame that is not ours."""
    if not frame:
        raise ValueError("empty frame")
    n = frame[0]
    if not 0 < n <= MAX_REQUEST_ID or len(frame) < 1 + n:
        raise ValueError("bad frame header")
    return frame[1 : 1 + n].decode("ascii"), bytes(frame[1 + n :])

"""A session: one browser tab's state and tree, and the steps that change them.

Nothing in this file waits. Every method of a session is a step: it runs
from its first line to its last with nothing else in between, so a session
is never caught halfway through a change. Whatever waits on a session's
behalf (a handler, a hook, a request, the session's own life) is in
``millwork.work`` and reaches the state through these steps.

A session never holds a socket. What it has to say goes into its outbox,
and a connection carries it to the tab. It outlives its connection for a
grace period, so a reload or a dropped connection keeps its state.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hmac
import inspect
import logging
import re
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Literal, overload
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from starlette.datastructures import QueryParams

from millwork import context, marks, offers, outline, work
from millwork.chat import ChatTurn, Thread, UIMessage
from millwork.connection import REPLACED, Connection, End, Pipe
from millwork.files import FileRef, Origin, Reject, SessionFiles, bare_path, content_to_file
from millwork.forms import (
    START,
    Issue,
    Stray,
    file_dicts,
    files_in,
    offered,
    resolve_files,
    validate,
)
from millwork.nodes import Component, Lazy, Tree, build, diff
from millwork.outbox import Outbox
from millwork.protocol import (
    Answer,
    Command,
    Event,
    Mount,
    Patch,
    Reply,
    Request,
    ServerError,
    SessionInfo,
    Stream,
    pack,
)
from millwork.scope import Scope, Timer
from millwork.signal import Signal
from millwork.tasks import Task
from millwork.turn import Turn
from millwork.ui import Button, Custom, Dialog, DropdownMenu, Input, Sheet, Tabs, Text, Textarea
from millwork.ui.chat import Chat
from millwork.ui.files import Download, FileUpload
from millwork.ui.form import Form, _about
from millwork.visitors import Visitor, new_id

if TYPE_CHECKING:
    from pydantic import BaseModel

    from millwork.app import App, PageDef

log = logging.getLogger("millwork.session")

RENDER_COALESCE_SECONDS = 0.05
# Messages from the tab still being handled; further ones are dropped until
# the backlog clears, so a flood cannot grow the set of children without bound.
MAX_INFLIGHT = 64
# How many tabs a session remembers the last message of.
LINES_KEPT = 8
# How many of the starts a form has had are kept for the drafts made from
# them. A form that is drawn with another ``initial`` more often than this
# under one draft refuses that draft.
STARTS_KEPT = 16
# What a session's page is doing: being opened or left, or there to be used.
SWITCHING, READY = "switching", "ready"


@dataclass
class Want:
    """A page the session is to go to: its first, or a navigation."""

    path: str
    first: bool = False
    done: asyncio.Future[None] | None = None
    own: bool = False
    """Whether the app's code for this session asked for it, where the
    others come from the tab, a link or the back button, or from outside."""
    asked: int | None = None
    """What the tab that asked for it calls it."""
    by: str | None = None
    """The component whose handler asked for it."""


def _of_the_app(path: str) -> None:
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://|//", path):
        raise ValueError(
            f"{path!r} is not a page of this app, which is where a session goes: "
            "a ui.Link or a ui.Button with that href leads to another site"
        )


GONE = "is no longer on the page"


@dataclass
class Plan:
    """A handler that is to run in a turn, as an event was sorted into."""

    handler: Callable[..., Any]
    args: tuple[Any, ...]
    where: str
    said: str
    """How a failure is logged."""
    event: Event | None = None
    question: tuple[str, bool] | None = None
    form: str | None = None
    visit: int | None = None
    """The visit of a page the handler belongs to. A handler that is not of
    a page (a task's ``on_done``, a toast's button) has none."""
    typed: bool = False
    """The event is what was typed into a text field. The tab shows that by
    itself, and sends it right before a press that follows it."""
    pressed: bool = False
    """The event is a press, which a person expects to see something of.
    Any other event tells of what the tab shows already, a value typed, a
    row chosen, a panel folded, and keeping that is all its handler has to
    do. What a custom component emits is its own to mean."""
    offered: tuple[Tree, int] | None = None
    """For an event that asks for something to be done, the page that
    offered it, and how much of the app's code had run for the session when
    that was drawn. None for one that tells of a value, which is heard
    whatever the page has become since."""
    more: dict[str, Any] = field(default_factory=dict)
    files: dict[str, Origin] = field(default_factory=dict)
    """The uploads the handler is given, with where each was begun."""
    answers: tuple[_Ask, Any] | None = None
    """The question of ``s.ask`` the event answers, and with what, once a
    handler the component has of its own is through with it."""


def _drawn(tree: Tree, node_id: str) -> bool:
    """Whether a form is on the page and the tab has it drawn. One inside a
    closed dialog is not: the tab draws what a dialog holds when it opens,
    and a form that is drawn anew shows nothing of its last submit."""
    if node_id not in tree.nodes:
        return False
    at = node_id.find("/")
    while at != -1:
        above = tree.nodes.get(node_id[:at])
        if above is not None and above.type in ("Dialog", "Sheet") and not above.props.get("open"):
            return False
        at = node_id.find("/", at + 1)
    return True


def names(name: str, node_id: str, component: Component | None, above: Mapping[str, str]) -> bool:
    """Whether a name stands for this component: its id, its key, or the
    end of its id from a component it sits in on. ``one/qty`` is the
    ``qty`` in ``one``, for a key that several have. A key may hold a slash
    itself, and the part behind it is no name: what stands before a name
    in an id is the id of one of the components above, which ``above``
    gives for each."""
    if node_id == name or (component is not None and component.key == name):
        return True
    if not node_id.endswith("/" + name):
        return False
    holder = node_id[: -len(name) - 1]
    at = above.get(node_id)
    while at is not None and len(at) > len(holder):
        at = above.get(at)
    return at == holder


class Session[S]:
    def __init__(self, app: App, page: PageDef, params: dict[str, Any], path: str) -> None:
        self._loop = asyncio.get_running_loop()
        self.id = secrets.token_urlsafe(16)
        self.resume_token = secrets.token_urlsafe(24)
        self.app = app
        self.page = page
        self.params = params
        self.path = path
        # The query of the path, read once for each path the session is on.
        self._query: tuple[str, QueryParams] | None = None
        self.user: Any = None
        # The time zone of the browser the tab runs in, as the tab named it
        # when it last connected. None when it named none, or one this
        # Python has no data for.
        self.timezone: ZoneInfo | None = None
        # The browser it was opened from, when the app identifies visitors.
        # An id of its own until the socket says which browser it is, and for
        # good when the browser brought no cookie.
        self._visitor = Visitor(new_id()) if app.visitors is not None else None
        # The path prefix the app runs under, as the tab's socket arrived under it,
        # for anything the session renders into a browser URL.
        self.base = ""
        # Who opened it, for the per-client cap: the user's id, or the address.
        self.client: str | None = None
        self.created = time.monotonic()
        # When its tab last went away, for the caps: the session longest without
        # a tab makes room first.
        self.detached_at = self.created

        # Its life. A session is open or over, its page is being switched or
        # is ready, and a page whose connect returned is owed a close.
        self.over = False
        self.stage = SWITCHING
        self.owed: PageDef | None = None
        self.visit = 0
        # The page that was shown last, and the visit it was come to with. With
        # another query it is the same page.
        self.since = 0
        self._page_shown: tuple[PageDef, str] | None = None
        # Whether it was a handler of the session's that asked for the page
        # that is being opened.
        self._sent_on = False
        # The last visit that a handler ended by going to another page, and
        # the component that was for.
        self._sent_on_from: tuple[int, str | None] = (0, None)
        # What the tab calls the navigation that is under way.
        self._answers: int | None = None
        # What each form of the page was last sent with.
        self._submitted: dict[str, Any] = {}
        """Counts the pages the session has been on, so that what was meant
        for one page is not done to the next."""
        self.end_reason: str | None = None
        self.end_to: str | None = None
        self._end_asking: asyncio.Future[str | None] | None = None
        self._end_code = REPLACED
        self.scope = Scope(f"session {self.id[:6]}")
        self.turn = Turn()
        self.turn.on_free = self._turn_free
        self.outbox = Outbox()
        self.conn: Connection | None = None
        self._wanted: deque[Want] = deque([Want(path, first=True)])
        # Whether the address the tab opened at is a page the session went on
        # from without drawing it, so that the page it lands on takes that
        # address's place in the tab's history.
        self._replaces = False
        # How many pages in a row the session has gone on from undrawn.
        self._passed = 0
        self._previous: (
            tuple[
                PageDef,
                dict[str, str],
                str,
                Tree | None,
                set[Signal],
                list[marks.Mark],
                dict[str, str],
            ]
            | None
        ) = None
        # The signals the page the session is on follows.
        self._following: set[Signal] = set()
        self._wake: asyncio.Future[None] = self._loop.create_future()
        self.ended: asyncio.Future[None] = self._loop.create_future()
        """Done when the session is over."""
        self.opened: asyncio.Future[BaseException | None] = self._loop.create_future()
        """Done when the first page has connected, or could not: with what
        its connect raised, or None."""
        self.gone: asyncio.Future[None] = self._loop.create_future()
        """Done when nothing of the session is left: its page is closed."""
        self.falls_back = True
        """Whether a page that refuses with NotFound or Forbidden lands on
        the app's page for that. The test harness raises it instead."""
        self.runs_connect = True

        # The sign-in it runs on, and when that runs out in seconds since the
        # epoch. None without one: a public visitor, a proxy's or Dev's user.
        self.sign_in: str | None = None
        self.sign_in_expires: float | None = None
        self._expiry: Timer | None = None
        # The sign-in's key and the user as identified, for asking the app's
        # ``recheck`` about them again, and the timer that asks for a tab that
        # only sits open.
        self._identified: tuple[str, Any] | None = None
        self._recheck: Timer | None = None
        self._grace: Timer | None = None

        self.state: S = app.make_state()
        self.tree: Tree | None = None
        # Which tab of a ``Tabs`` the browser said it shows, by node id, for
        # the ones whose lazy parts go by it. The browser is the only word
        # on this. It keeps its choice for a node from one page to the next
        # and says it again whenever the ``Tabs`` are new to it, so what it
        # said is kept until the node is gone from the page.
        self._showing: dict[str, str] = {}
        # What the search of a Combobox last answered with, by node: the
        # choices it has on offer that are not on the page.
        self._found: dict[str, deque[frozenset[str]]] = {}
        # What each form was told is wrong with it at its last submit.
        self._form_issues: dict[str, list[Any]] = {}
        # What each form on the page has opened with, by the name of the
        # start, the last one used last. A draft is of the start it was
        # made from, which is not the form's last when the page has drawn
        # the form again under a person who is still editing.
        self._starts: dict[str, dict[str, Any]] = {}
        # Lazy parts to build at the next render whether they show or not.
        self._parts_due: set[str] = set()
        # What events pass through one at a time, in the order they came in,
        # on their way to the turn.
        self.door = asyncio.Lock()
        self.files = SessionFiles(self)
        self.tasks: list[Task[Any]] = []
        self._tasks_started = 0
        self._signals_fired = 0
        self._render_due = False
        # Due, and its time has come while a handler holds the turn: it is
        # drawn as the turn comes free.
        self._render_late = False
        self._render_timer: Timer | None = None
        # When the last drawing that came at its own time was done, on the
        # loop's clock.
        self._drawn_at = float("-inf")
        # Whether what a handler did is drawn as its turn ends. The test
        # harness turns it off: there a handler's end waits like any other
        # change, so that what a test sees does not depend on how fast the
        # machine runs it.
        self.answers_at_once = True
        # The node whose `change` a handler has taken and no drawing has
        # followed yet.
        self._typed: str | None = None
        self._print_asked = False
        self._moves_heard: list[str] = []
        self._events_heard: list[tuple[str, str, bool]] = []
        # The events the tab was told are not taken, until whoever deals
        # with them is through.
        self._refused: set[str] = set()
        # The component that is to get the keyboard once the next drawing
        # has gone out, by the name it was asked for with, and whether that
        # was said after another page was asked for, and so is for that one.
        self._focus_asked: str | None = None
        self._focus_is_for_next = False
        # The names of what is to go back to its default once the next
        # drawing has gone out.
        self._resets_asked: list[str] = []
        # The highlights the session holds, and the list the tab has of them.
        self._marks: list[marks.Mark] = []
        # What each name stands for on the page as it is, kept from one
        # drawing to the next.
        self._places: dict[str, tuple[str, str | None, Any] | None] = {}
        # The parts of the tables and charts a mark was looked up in, for
        # the tree they were read from.
        self._part_index: dict[str, dict[str, Any]] = {}
        self._places_ids: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())
        self._places_of: Tree | None = None
        self._marks_sent: list[dict[str, Any]] = []
        self._mark_serial = 0
        self._asks: dict[str, _Ask] = {}
        # The tabs the session has had last, by their own names for themselves,
        # and the number of the last message heard of each. A tab that was
        # copied takes the session over, and the first can take it back.
        self._lines: dict[str, int] = {}
        self._toast_actions: dict[str, Callable[..., Any]] = {}
        # Requests in flight by id, each with the connection it came in on.
        self._requests: dict[str, tuple[asyncio.Task[Any] | None, Connection]] = {}
        # The handler request in flight per node and name: a newer one cancels it.
        self._queries: dict[tuple[str, str], asyncio.Task[Any]] = {}
        self._file_slots = asyncio.Semaphore(FILE_SLOTS)
        self._inflight = 0
        self._overflowed = False
        self._busy = False
        self._title_shown: str | None = None
        self.on_failure: Callable[[str, BaseException], None] | None = None
        """Told of every exception the session caught from the app's code, after the
        log line: a page function, a handler, a hook. The test harness raises them."""
        self.on_unheard: Callable[[Event, str], None] | None = None
        """Told of every event the page did not take, with the reason. The test
        harness raises on them."""
        # The failure page's tree, while it is what the tab shows in place of
        # a page whose function raised.
        self._failure: Tree | None = None
        # Development warnings: each is said once per session; counters tell a
        # handler that changed nothing, and a thread that changed state, apart.
        self._warned: set[str] = set()
        # Icon files already looked for in the public folder.
        self._icon_files: set[str] = set()
        self._strays_seen: set[tuple[str, Stray]] = set()
        self._slow_builds = 0
        # How often code of the app began for this session, or went on after
        # a wait the session knows of. While it stands still, nothing on the
        # loop has written to the state but what was running already.
        self._runs = 0
        # What that count was when the page was last drawn.
        self._runs_drawn = 0
        self._noop_watch: tuple[str, int] | None = None
        self._threads: dict[str, Thread] = {}

    # What waits: the session's life and the awaited half of its API. They
    # are written in ``millwork.work`` and change nothing but through steps.
    ask = work.ask
    confirm = work.confirm
    end = work.end
    leave = work.leave
    stream = work.stream
    navigate_to = work.navigate_to
    stay_current = work.stay_current
    wait_for_task = work.wait_for_task

    # ------------------------------------------------------------- reading

    @property
    def query(self) -> QueryParams:
        """What follows the ``?`` of the path the tab is on, read like a dict.

        ``s.query.get("view", "all")`` is one value, the last when the name
        comes more than once, and ``s.query.getlist("tag")`` is every value
        of a name. Each is text as the address spelled it, decoded, and it is
        whatever the person typed there, to be checked like any input.

        In a handler it is that of the address the page is on its way to,
        when a handler before it went to the same page with another query.
        Three filters that are ticked in a row each add their own."""
        path = self.path
        if self._wanted and context.current() is self and context.visit() is not None:
            going = self._wanted[-1].path
            if marks.bare(going) == marks.bare(path):
                path = going
        if self._query is None or self._query[0] != path:
            self._query = (path, QueryParams(path.split("#", 1)[0].partition("?")[2]))
        return self._query[1]

    @property
    def closed(self) -> bool:
        """Whether the session is over."""
        return self.over

    @property
    def ready(self) -> bool:
        """Whether the session has a page that is there to be used: its
        connect has returned and it is mounted."""
        return not self.over and self.stage == READY

    @property
    def visitor(self) -> Visitor:
        """The browser this session was opened from, with ``App(identify_visitors=True)``.

        ``s.visitor.id`` is the same in every tab of one browser, signed in
        or not, and it is what an app without sign-in pins what it keeps to.
        A browser that refuses the cookie is a visitor of its own in every
        tab."""
        if self._visitor is None:
            raise RuntimeError("s.visitor needs App(identify_visitors=True)")
        return self._visitor

    @visitor.setter
    def visitor(self, visitor: Visitor) -> None:
        self._visitor = visitor

    @property
    def connected(self) -> bool:
        """Whether a tab is on the session right now. False while the tab is
        gone, for a reload, a sleep or a dropped network, and the session
        waits for it to come back."""
        return self.conn is not None

    @property
    def has_tab(self) -> bool:
        return self.conn is not None

    @property
    def inflight(self) -> int:
        """Messages from the tab whose handling has not finished."""
        return self._inflight

    @property
    def _effects(self) -> int:
        """What the session has said and started so far, for telling a handler
        that changed nothing."""
        return self.outbox.posted + self._tasks_started + self._signals_fired

    def text(self, key: str, **vars: Any) -> str:
        """A framework message in the theme's words, for toasts and errors."""
        return self.app.theme.text(key, **vars)

    def owns_resume(self, token: str | None) -> bool:
        return token is not None and hmac.compare_digest(self.resume_token, token)

    def can(self, path: str) -> bool:
        """Whether this session's user may open the page at ``path``, for a
        link or a button that should only be there for who can follow it. It
        asks the page's own rule, so the answer is the one the page gives."""
        resolved = self.app.locate(path)
        if resolved is None:
            raise LookupError(f"no page at {path}")
        page, params = resolved
        return self.app.may(self.user, page, params).ok

    def leaving_for(self, to: str | None) -> str:
        """Where this session's tab goes when it is sent away: ``to``, or the
        login page for a page that needs a sign-in, or its own public page."""
        if to is not None:
            return to
        path = self.path.split("#", 1)[0]
        return path if self.page.public else f"/_mw/login?{urlencode({'next': path})}"

    # ------------------------------------------------------------- ending

    def dismiss(
        self,
        message: str | None = None,
        *,
        to: str | None = None,
        asking: asyncio.Future[str | None] | None = None,
        code: int = REPLACED,
    ) -> None:
        """End the session. It is over as this returns: nothing more runs on
        it, nothing more is sent for it but the word that it ended, and its
        place among the app's sessions is free.

        With a ``message`` its tab is told why, and stops instead of
        connecting again. ``to`` sends the tab somewhere. While that is still
        being asked, ``asking`` is the future that will say, and ``to`` is
        where the tab goes if it does not. Without a message the tab is told
        nothing, and one that is still there connects again as new.

        The first to end a session decides what its tab is told. What is
        still owed after this, seeing its work out and closing its page, is
        done by the session's life.
        """
        if self.over:
            return
        self.over = True
        self._unfollow()
        self.end_reason, self.end_to = message, to
        self._end_asking, self._end_code = asking, code
        self.app.sessions.pop(self.id, None)
        self.outbox.seal()
        conn, self.conn = self.conn, None
        if conn is not None:
            conn.close(self._notice())
        for task in list(self.tasks):
            # Told to stop as well as stopped: work in a thread cannot be
            # cancelled, and stops where it next looks at whether it was.
            task.cancel()
        self.scope.cancel()
        for ask in self._asks.values():
            if not ask.future.done():
                ask.future.set_result(None)
        # Nobody gets to the pages that were still wanted.
        self._drop_wanted()
        self.ended.set_result(None)
        if not self._wake.done():
            self._wake.set_result(None)

    def _notice(self) -> End | None:
        """What a tab of a session that is over is told, if anything."""
        if self.end_reason is None:
            return None
        return End(self.end_reason, self.end_to, self._end_asking, self._end_code)

    # -------------------------------------------------------- connections

    def hears(self, line: str, seq: int) -> bool:
        """Whether a message of the tab that calls itself ``line`` is a new
        one. A message that was on its way as the connection went can come in
        on the old connection and once more on the new one."""
        if seq <= self._lines.get(line, 0):
            return False
        if line in self._lines:
            self._lines[line] = seq
        return True

    def attached(self, conn: Connection, last_seq: int) -> None:
        """A tab connected, or came back. It takes the place of the
        connection the session had, which is told so and closes its socket:
        a duplicated tab cannot go on acting on the session."""
        if self.over:
            # The tab of a session that ended is told what its session was.
            conn.close(self._notice())
            return
        old, self.conn = self.conn, conn
        # Of a tab that comes back after so many others that it is forgotten,
        # nobody knows what was heard, and it is told so: what it sent is not
        # sent again.
        if conn.line is not None and (conn.line in self._lines or last_seq <= 0):
            self._lines[conn.line] = self._lines.pop(conn.line, 0)
            while len(self._lines) > LINES_KEPT:
                del self._lines[next(iter(self._lines))]
        if old is not None:
            old.close(code=REPLACED)
            self._drop_requests(old)
        if self._grace is not None:
            self._grace.cancel()
            self._grace = None
        # A tab with nothing seen gets the page as it stands, unless nothing
        # has been said yet: then it follows from the start, so what the
        # first connect hook says before the page is drawn reaches it.
        if last_seq <= 0:
            last_seq = 0 if self.outbox.seq == 0 else -1
            # Its forms are drawn anew, with nothing of their last submit.
            self._form_issues = {}
        conn.bind(self, last_seq)
        if self.tree is not None and (self.tree is self._failure or self._render_due):
            # A reload is how a person tries a page that failed again. And
            # what changed while no tab was there has not been drawn.
            self.refresh()

    def replies(self) -> list[str]:
        """Every reply that is on its way, as far as it has come, for a tab
        that was given the page as it stands: the page holds the finished
        messages, and a reply that is being written is the stream's. That
        work is under way is said as well, which the page does not show."""
        said = [
            pack(0, Stream(node=thread.reply._node, chunk=chunk))
            for thread in self._threads.values()
            if thread.reply is not None
            for chunk in thread.reply.said()
        ]
        if self._busy:
            said.append(pack(0, Command(name="activity", args={"busy": True})))
        return said

    def in_zone(self, zone: ZoneInfo | None) -> None:
        """The tab said which time zone it is in. A tab that comes back from
        another one, its laptop moved or its clock set, has a page that was
        drawn for the old one, and that is drawn again."""
        if zone == self.timezone:
            return
        self.timezone = zone
        if self.tree is not None:
            self.refresh()

    def detached(self, conn: Connection) -> None:
        """A connection is gone. Only the session's current one counts."""
        if self.conn is not conn:
            return
        self.conn = None
        self.detached_at = time.monotonic()
        self._drop_requests(conn)
        if not self.over:
            self._grace = self.scope.later(self.app.session_grace, self._grace_over)

    def _grace_over(self) -> None:
        self._grace = None
        if self.conn is None:
            self.dismiss()

    def hello(self) -> str:
        """What a connection says first: which session this is."""
        info = SessionInfo(
            id=self.id,
            resume=self.resume_token,
            components=self.app.component_versions,
            heard=self._lines.get(self.conn.line) if self.conn and self.conn.line else None,
        )
        return pack(self.outbox.seq, info)

    def mounted(self) -> str | None:
        """The page as it was last drawn, for a tab that cannot be caught up
        from the outbox. No page function runs for it."""
        tree = self.tree
        if tree is None or self.stage != READY:
            return None
        # With the marks the tab was last given, which are the ones of the
        # page as it was last drawn. What changed since is said behind the
        # next drawing, to this tab as to any.
        return pack(
            self.outbox.seq,
            Mount(
                root=tree.root,
                nodes=tree.nodes,
                title=self._title_shown,
                path=self.path,
                visit=self.visit,
                since=self.since,
                marks=self._marks_sent,
            ),
        )

    # ----------------------------------------------------------- sign-in

    def watch_sign_in(self, sign_in: tuple[str, float] | None) -> None:
        """End the session when the sign-in it runs on expires: the sign-in's
        id and its expiry in seconds since the epoch, or None without one.
        Called again when the tab comes back, since the person may have signed
        in anew."""
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self.sign_in, self.sign_in_expires = sign_in or (None, None)
        if sign_in is not None and not self.over:
            delay = sign_in[1] - time.time()
            if delay <= 0:
                # It ran out while the session was being connected. That is
                # acted on here and now, before anything of the page is sent,
                # and not a moment later when a timer gets round to it.
                self._sign_in_expired()
            else:
                self._expiry = self.scope.later(delay, self._sign_in_expired)

    def _sign_in_expired(self) -> None:
        self._expiry = None
        if not self.over and self.sign_in is not None:
            self.app.end_sign_in(self.sign_in, self.user)

    def watch_user(self, identified: tuple[str, Any] | None) -> None:
        """Keep asking the app's ``recheck`` about this session's user for as
        long as the session lives: ``identified`` is the sign-in's key and
        the user as identified, as the request that opened or resumed the
        session carried them. Asked when the last answer runs out, so a tab
        that only sits open is as current as one that is being used."""
        self._identified = identified
        if self._recheck is not None:
            self._recheck.cancel()
            self._recheck = None
        auth = self.app.auth
        if auth is None or auth.recheck is None or identified is None or self.over:
            return
        # A little past the moment the answer runs out. The ask finds it run
        # out even when the loop calls the timer early, since what is left by
        # then is less than a step of the clock, which counts as nothing.
        self._recheck = self.scope.later(auth.ask_again_in(*identified) + 0.01, self._recheck_due)

    def _recheck_due(self) -> None:
        self._recheck = None
        self.scope.start(work.recheck(self), "recheck")

    # ------------------------------------------------------------- pages

    def navigate(self, path: str) -> None:
        """Go to another page on this session: its connect runs, the tab's history
        updates. This returns at once; ``navigate_to`` is the same, awaited."""
        self.want(path)

    def want(self, path: str, asked: int | None = None) -> asyncio.Future[None]:
        """Ask for another page. The future is done when the session is on
        it, or has given up on getting there."""
        own = context.current() is self
        if own:
            _of_the_app(path)
        done: asyncio.Future[None] = self._loop.create_future()
        if self.over:
            done.set_result(None)
            return done
        if len(self._wanted) >= MAX_INFLIGHT:
            if not self._overflowed:
                self._overflowed = True
                log.warning("session %s: %d messages pending, dropping", self.id, MAX_INFLIGHT)
                self.post(ServerError(message=self.text("too_many_actions"), fatal=False))
            done.set_result(None)
            return done
        by = context.node() if own else None
        self._wanted.append(Want(path, done=done, own=own, asked=asked, by=by))
        # Work that asks for another page goes there with it: what it
        # says from here on is not for the page it began on.
        context.on_visit(None)
        if not self._elsewhere(self._woken):
            self._woken()
        return done

    def _woken(self) -> None:
        if not self._wake.done():
            self._wake.set_result(None)

    def _drop_wanted(self) -> None:
        """Give up on the pages that are still asked for. Whoever waits to
        be on one of them goes on."""
        while self._wanted:
            want = self._wanted.popleft()
            if want.done is not None and not want.done.done():
                want.done.set_result(None)

    def idle(self) -> asyncio.Future[None]:
        """For the session's life: done when a page is wanted or the session
        is over."""
        if self._wanted or self.over:
            ready: asyncio.Future[None] = self._loop.create_future()
            ready.set_result(None)
            return ready
        if self._wake.done():
            self._wake = self._loop.create_future()
        return self._wake

    def take_wanted(self) -> Want:
        """The next page to go to. From here until it is settled the page is
        being switched: nothing is drawn and no event of the page left is
        acted on."""
        self.stage = SWITCHING
        want = self._wanted.popleft()
        self._sent_on = want.own
        if self._leads_away(want):
            self._sent_on_from = (self.visit, want.by)
        if want.asked is not None:
            # A page that sends the session on is answered by the next one.
            self._answers = want.asked
        return want

    def aim(self, want: Want) -> tuple[PageDef, dict[str, str], str, str] | None:
        """Where a navigation leads: the page, its parameters, the path and
        the fragment. None, with the tab told, when the session's user may
        not go there at all."""
        path, _, fragment = want.path.partition("#")
        path = marks.spelled(path)
        if self.app.serves(path):
            # One of the app's own routes or mounts, which is no page. The
            # browser asks for it itself, as it does when the address is
            # typed, and the session stays on the page it has.
            asked: dict[str, Any] = {"path": path}
            if fragment:
                asked["hash"] = fragment
            self.command("load", **asked, **self._answer_to())
            self._stays()
            return None
        page, params = self.app.locate(path) or self.app.fallback("not_found", path)
        if self.app.auth is not None and not page.public and self.user is None:
            # Signed in there, the tab comes to this page, as it does when the
            # address is typed.
            to = f"{path}#{fragment}" if fragment else path
            login = f"/_mw/login?{urlencode({'next': to})}"
            self.command("load", path=login, **self._answer_to())
            self._stays()
            return None
        return page, params, path, fragment

    def _answer_to(self) -> dict[str, int]:
        answers, self._answers = self._answers, None
        return {} if answers is None else {"asked": answers}

    def _show(self, first: bool, fragment: str) -> None:
        """Tell the tab which page the session is on now and put the page
        there. A tab that opened at this page's own address has nothing to
        be told."""
        here = bare_path(self.path)
        if self._page_shown is None or (
            self._page_shown[0] is not self.page or self._page_shown[1] != here
        ):
            self._page_shown = (self.page, here)
            self.since = self.visit
            self._submitted = {}
        if not first or self._replaces:
            args: dict[str, Any] = {
                "path": self.path,
                "title": self.page.title,
                **self._answer_to(),
            }
            if fragment:
                # A fragment names a heading: the tab scrolls to it after the mount.
                args["hash"] = fragment
            if self._replaces:
                args["replace"] = True
            self.command("navigate", **args)
        self._replaces = False
        self._passed = 0
        self._mount()

    def _stays(self) -> None:
        """The page that was asked for does not come: the session is on the
        page it has, which is ready again. What was not drawn while it was
        on its way out is drawn now: what a handler changed before it asked
        for the other page, and a tab that was opened meanwhile.

        A page that sent the session on before it was drawn has nothing on
        the tab yet. It is the page the session has, so it is shown now,
        unless yet another page is asked for."""
        if self.tree is None:
            if not self._wanted:
                self.stage = READY
                self._show(False, "")
            return
        self.stage = READY
        if self._showing or self._render_due:
            self.refresh()

    def enter(self, page: PageDef, params: dict[str, Any], path: str) -> None:
        """Step onto the page a navigation leads to, for its connect to run.
        What the session was on is kept, to go back to if that fails."""
        self._previous = (
            self.page,
            self.params,
            self.path,
            self.tree,
            self._unfollow(),
            self._marks,
            self._showing,
        )
        if marks.bare(path) != marks.bare(self.path):
            # On another page the tab's strips start over, on their first
            # tab, so what they were on is not what this page is drawn by.
            self._showing = {}
        # A mark is for one visit of a page: this one's are over, the ones
        # that waited for the page that comes are its own now, and the ones
        # for another page wait on.
        here = marks.bare(path)
        self._marks = [
            replace(m, page=None) if m.page == here else m
            for m in self._marks
            if m.page is not None
        ]
        # What was asked of the page that is left is not asked of this one.
        # The keyboard asked for after this page was is.
        self._print_asked = False
        self._resets_asked = []
        self._moves_heard = []
        # The tab keeps what it said until it is answered, and there is no
        # drawing of the page that is left to say it behind. For a component
        # that goes along to the next page this drawing is not its last word.
        told, self._events_heard = self._events_heard, []
        for node, tag, _ in told:
            self.command("heard", node=node, tag=tag, through=False)
        if not self._focus_is_for_next:
            self._focus_asked = None
        self._focus_is_for_next = False
        self.page, self.params, self.path = page, params, path
        self.tree = None
        self._slow_builds = 0

    def fall_back(self, kind: str, message: str | None) -> None:
        """Land on the app's page for a page that refused, under the path
        that was asked for."""
        self.page, self.params = self.app.fallback(kind, self.path, message)
        # Nor is the keyboard it asked for, what it put back, or a mark that
        # was for it.
        self._focus_asked = None
        self._resets_asked = []
        self._marks = [m for m in self._marks if m.page is not None]
        # What the page that refused followed before it did is not this
        # page's to follow.
        self._unfollow()

    def take_owed(self) -> PageDef | None:
        """The page that is owed a close, which it is not after this."""
        page, self.owed = self.owed, None
        return page

    def settle_page(self, want: Want, outcome: str, error: BaseException | None = None) -> None:
        """A page's connect has had its outcome: ``ok``, ``unhooked`` (its
        hook was skipped, so no close is owed), ``failed`` or ``cancelled``.
        The page is ready and mounted, or the session is back on the page
        it came from, or, for a first page that failed, over."""
        if self.over:
            if outcome == "ok":
                # Its connect returned all the same, so it is owed a close.
                self.owed = self.page
            if not self.opened.done():
                self.opened.set_result(error)
            return
        if outcome in ("ok", "unhooked"):
            self.owed = self.page if outcome == "ok" else None
            self.visit += 1
            for ask in list(self._asks.values()):
                if not ask.future.done():
                    ask.future.set_result(None)
            self._asks.clear()
            if self._wanted and self._passed >= MAX_PASSED:
                # Pages that send the session on to one another without
                # end would keep the loop to themselves. It stays here.
                log.error(
                    "session %s: %d pages in a row sent it on from their connect; it stays on %s",
                    self.id,
                    self._passed,
                    self.path,
                )
                self._drop_wanted()
            if self._wanted:
                # Another page was asked for while this one connected, by
                # its hook or by the tab. The session goes on at once, so
                # this page is not drawn and the tab is not told of it. A
                # tab that was opened at this page's address has it in its
                # history, and the page that does come takes its place there.
                self._replaces = self._replaces or want.first
                self._passed += 1
            else:
                self.stage = READY
                _, _, fragment = want.path.partition("#")
                self._show(want.first, fragment)
            if not self.opened.done():
                self.opened.set_result(None)
        elif want.first:
            if not self.opened.done():
                self.opened.set_result(error)
            self.dismiss(self.text("page_failed"), code=4500)
        else:
            # The tab keeps the page it came from, already closed. What the
            # failed connect wrote to the state stays.
            assert self._previous is not None
            self._unfollow()
            # The keyboard was asked for in a page that did not come, and
            # so was what that page put back.
            self._focus_asked = None
            self._resets_asked = []
            said = self._showing
            (
                self.page,
                self.params,
                self.path,
                self.tree,
                following,
                self._marks,
                self._showing,
            ) = self._previous
            # What the tab said of its strips meanwhile was said of the
            # page it is still on.
            self._showing = {**self._showing, **said}
            for signal in following:
                self.follow(signal)
            if following:
                # What fired while the session was on its way followed
                # nothing here, and the page may show what is no longer so.
                self._render_due = True
            self._stays()
            self.post(ServerError(message=self.text("page_failed"), fatal=False))
            # The tab's address can be the other page's already, when it went
            # there by the browser's own buttons.
            self.command("stay", path=self.path, **self._answer_to())
        self._previous = None

    # ------------------------------------------------------------- sending

    def post(self, msg: Any) -> bool:
        """Say something to the tab: numbered, kept for replay, and sent by
        whatever connection the session has. Dropped once the session is over."""
        return self.outbox.post(msg)

    def _failed(self, where: str, exc: BaseException) -> None:
        if self.on_failure is not None:
            self.on_failure(where, exc)

    def _unheard(self, event: Event, why: str) -> None:
        """An event the page does not take. In a tab that is a press that
        does nothing. The test harness is told, and fails the test that
        sent it."""
        if self.on_unheard is not None:
            self.on_unheard(event, why)
        self._let_go(event)

    def _let_go(self, event: Event) -> None:
        """Tell the tab that nothing comes of an event it may wait for."""
        # A list whose row was dropped waits to hear of it, and a move that
        # is not taken leaves the row where it was, which the tab shows as
        # soon as it is told.
        # While a page is being opened there is no node to look at.
        node = self.tree.nodes.get(event.node) if self.tree is not None else None
        if event.name == "move" and (node is None or node.type == "Sortable"):
            self.command("moved", node=event.node)
        # A form can be sent again once it hears that there is no answer
        # coming, and a field and a chat that were emptied as their text was
        # sent put it back. On a page that is being left, or in a window that
        # is shut by now, there is no place for it, and the person is shown
        # what they typed.
        if event.tag is not None:
            self._refused.add(event.tag)
            left = (
                not self.ready
                or self.tree is None
                or node is None
                or offers.veiled(self.tree, event.node, False) is not None
                or self.of_another_page(event)
                or self.outdated(event)
                or self._being_left()
            )
            self.command(
                "heard", node=event.node, tag=event.tag, through=True, taken=False, left=left
            )

    def _dealt_with(self, event: Event) -> None:
        """Tell the tab that the session is done with an event it ran no
        handler for, unless it was told that already. The tab keeps what it
        said until it hears so."""
        if event.tag is None:
            return
        if event.tag in self._refused:
            self._refused.discard(event.tag)
        elif not self.over:
            self.command("heard", node=event.node, tag=event.tag, through=True)

    def command(self, name: str, **args: Any) -> None:
        """An instruction to the tab: toast, navigate, clipboard."""
        if name == "form_issues":
            # Kept for the page as data, which says what a form shows.
            # What the tab lays right itself is said once.
            again = any(i.get("code") == "form_changed" for i in args.get("issues") or ())
            if args.get("issues") and not again:
                self._form_issues[str(args.get("node"))] = list(args["issues"])
            else:
                self._form_issues.pop(str(args.get("node")), None)
        self.post(Command(name=name, args=args))

    def toast(
        self,
        message: str,
        tone: str = "default",
        title: str | None = None,
        action: tuple[str, Callable[..., Any]] | None = None,
    ) -> None:
        """A toast; ``action=(label, handler)`` adds a button that runs the handler once."""
        args: dict[str, Any] = {"message": message, "tone": tone, "title": title}
        if action is not None:
            label, handler = action
            token = secrets.token_urlsafe(8)
            self._toast_actions[token] = handler
            while len(self._toast_actions) > 20:
                self._toast_actions.pop(next(iter(self._toast_actions)))
            args["action"] = {"id": token, "label": label}
        self.command("toast", **args)

    def clipboard(self, text: str) -> None:
        """Put text on the tab's clipboard."""
        self.command("clipboard", text=text)

    def print(self) -> None:
        """Open the browser's print dialog on the page, which is also how a
        person saves it as a PDF. It opens after the page has been drawn
        again, so what the handler changed first is what gets printed."""
        self._print_asked = True
        self.refresh()

    def logout(self) -> None:
        """Sign out: clear the cookie and send the tab to the login page, or
        where the app's ``on_logout`` says."""
        self.command("logout")

    def named(self, name: str) -> list[str]:
        """The ids of the components a name stands for, in the order they
        are on the page: every component with that key, or the one with
        that id. The one rule for whatever takes a component's name."""
        tree = self.tree
        if tree is None:
            return []
        return [i for i in tree.nodes if names(name, i, tree.components.get(i), tree.above)]

    def place(self, name: str) -> tuple[str, str | None] | None:
        """Where a name points: the id of the first component it stands
        for, or the id of a form and the pointer of a field of it, for a
        name that is the form's, a slash, and the field's. None for a name
        that stands for nothing on the page, and for one that names a row
        of a table or a value of a chart, which only a highlight takes."""
        spot = self._spot(name)
        return None if spot is None or spot[2] is not None else spot[:2]

    def _spot(self, name: str) -> tuple[str, str | None, Any] | None:
        """A place with the part of it a name points at: a row of a table
        by its key, or a value along a chart's axis, for a name that is
        the component's, a slash, and that. None for a whole component."""
        tree = self.tree
        if tree is None:
            return None
        if self._places_of is not tree:
            # What a name stands for holds for as long as the page has the
            # same components, which it does through most drawings. One
            # that became another kind under the same key, a placeholder
            # that is a table now, is not the same.
            ids = (tuple(tree.nodes), tuple(node.type for node in tree.nodes.values()))
            if ids != self._places_ids or len(self._places) > 256:
                self._places, self._places_ids = {}, ids
            self._places_of, self._part_index = tree, {}
        if name in self._places:
            return self._places[name]
        spot, of_data = self._place(tree, name)
        if not of_data:
            # A row or a value is of the data, which the next drawing may
            # have changed under the same components.
            self._places[name] = spot
        return spot

    def _place(self, tree: Tree, name: str) -> tuple[tuple[str, str | None, Any] | None, bool]:
        """Where a name points in this tree, and whether that hangs on the
        rows of a table or the points of a chart."""
        ids = self.named(name)
        if ids:
            return (ids[0], None, None), False
        of_data = False
        at = name.rfind("/")
        while at > 0:
            for holder in self.named(name[:at]):
                node = tree.nodes[holder]
                if node.type == "Form" and outline.has_field(node.props, name[at:]):
                    return (holder, name[at:], None), of_data
                if node.type in marks.OF_DATA:
                    of_data = True
                    if holder not in self._part_index:
                        self._part_index[holder] = marks.parts(node.type, node.props)
                    if name[at + 1 :] in self._part_index[holder]:
                        return (holder, None, self._part_index[holder][name[at + 1 :]]), True
            at = name.rfind("/", 0, at)
        return None, of_data

    def highlight(
        self,
        name: str | None,
        color: str | None = "blue",
        *,
        style: str = "solid",
        step: int | None = None,
        seconds: float | None = None,
        label: str | None = None,
        scroll: bool = False,
        page: str | None = None,
    ) -> None:
        """Mark a component for the person to find: a border around it, in
        a color, drawn over the page. ``name`` is a key or an id, or a
        form's name, a slash and a field's, as ``order/amount``. A table's
        name, a slash and a row's key is that row, as ``orders/1042``, and
        a chart's name, a slash and a value along its axis is what the
        chart shows for it, as ``sales/2026-03``: the bars, the points or
        the slice.

        ``color`` is ``red``, ``orange``, ``yellow``, ``green``, ``blue``,
        ``pink``, ``primary`` or ``ring``, each a color of the theme, or a
        hex code. Without one it is blue.
        ``style`` is ``solid``, ``pulse`` or ``trace``, a light that goes
        around the component. Marks with a ``step`` show one step after the
        other, each when the ones before it are done, and the others show
        together. ``label`` is a word on a mark that has no step.

        A mark goes when the person points at its component, presses it or
        types in it, after ``seconds`` on the screen when that is given,
        and when the page is left. ``s.highlight(name, None)``
        takes it off, and ``s.highlight(None)`` takes all off. One for a
        component that is not on the page yet, a field of a dialog that is
        closed, shows when it is. ``page`` is the path of another page,
        for a mark that shows when the person gets there. ``scroll=True``
        brings the component into view when the mark shows.

        A mark asked for by work that began on a page the person has left
        since, a reply that took its time, is not set: the component it
        means is not one of the page they are on."""
        if name is None:
            self._marks = []
        elif color is None:
            self._marks = [m for m in self._marks if m.name != name]
        else:
            if not isinstance(name, str) or not name:
                raise TypeError("s.highlight() takes the key or the id of a component")
            color, style, step, seconds, label, page = marks.checked(
                color, style, step, seconds, label, page
            )
            if page is None and self._begun_elsewhere(name):
                return
            if page is None and self._wanted:
                # Set behind a navigation: for the page that was asked for.
                page = marks.bare(self._wanted[-1].path)
            elif page == marks.bare(self.path) and not self._wanted:
                page = None
            self._mark_serial += 1
            mark = marks.Mark(
                self._mark_serial, name, color, style, step, seconds, label, scroll, page
            )
            # One mark for a name on a page: a new one takes the old one's place.
            kept = [m for m in self._marks if (m.name, m.page) != (name, page)]
            self._marks = [*kept, mark][-marks.KEPT :]
        # Sent behind the next drawing, which shows what a handler that
        # set it opened as well.
        self.refresh()

    def marked(self, event: Event) -> None:
        """The tab says a mark is done: the person got to its component, or
        its time ran out. The mark goes, and with it the steps before it:
        someone who used the field of step two has done step one. No
        handler of the app's hears of it."""
        payload = event.payload if isinstance(event.payload, dict) else {}
        n = payload.get("n")
        mark = next((m for m in self._marks if type(n) is int and m.n == n), None)
        if self.over or mark is None or mark.page is not None:
            return
        gone = {mark.n}
        if payload.get("what") == "touched" and mark.step is not None:
            gone |= {
                m.n
                for m in self._marks
                if m.page is None and m.step is not None and m.step < mark.step
            }
        self._marks = [m for m in self._marks if m.n not in gone]
        self._send_marks()

    def _send_marks(self) -> None:
        """Give the tab the marks of this page as they stand, when they are
        other than the ones it has."""
        if self.tree is None or self.tree is self._failure or self.stage != READY:
            return
        if not self._marks and not self._marks_sent:
            return
        found, _ = marks.now(self._marks, self._spot)
        if found != self._marks_sent:
            self._marks_sent = found
            self.command("marks", list=found)

    @overload
    def outline(
        self,
        *,
        within: str | None = ...,
        as_text: Literal[False] = ...,
        rows: int = ...,
        chars: int = ...,
    ) -> dict[str, Any] | None: ...
    @overload
    def outline(
        self, *, within: str | None = ..., as_text: Literal[True], rows: int = ..., chars: int = ...
    ) -> str: ...
    @overload
    def outline(
        self, *, within: str | None = ..., as_text: bool, rows: int = ..., chars: int = ...
    ) -> dict[str, Any] | str | None: ...
    def outline(
        self,
        *,
        within: str | None = None,
        as_text: bool = False,
        rows: int = 5,
        chars: int = 200,
    ) -> dict[str, Any] | str | None:
        """The page as data: what it holds for the person in front of it,
        said by each of its components. For an assistant in the app, which
        reads it to answer what is on the page and where.

        A dict for each component, with its id, its type, its key when it
        has one, and what a person reads on it: a label, a text, a value
        the page holds, a table's columns and first rows, a form's fields.
        What it holds is under ``children``. ``as_text=True`` gives it as
        text, a line for each component, for a model's prompt.

        It is made from what was sent to the tab and holds less: nothing of
        a hidden component, of a table's fields that have no column, of a
        password, or of the props of an app's own component. What a press
        would bring up is in it and says that it does not show now, as a
        closed dialog does, or that it may not, where the browser keeps
        whether a group is folded. It is the page as it was last drawn, so
        a handler reads it before what it changed itself is in it.

        ``within`` names the component to start at, by key or id, and
        gives None, or no text, for a name that finds nothing or only what
        is hidden. So does a session that has no page drawn yet, as in a
        ``connect`` hook.
        ``rows`` is how many rows of a table or a chart and how many of a
        chat's last messages are given, and ``chars`` where a text is
        cut."""
        ids = None
        if within is not None:
            # Of several with that name, the first that shows.
            ids = self.named(within)
            if not ids:
                return "" if as_text else None
        shown, nowhere = marks.now(self._marks, self._spot)
        found = outline.outline(
            self.tree,
            within=ids,
            rows=rows,
            chars=chars,
            showing=self._showing,
            issues=self._form_issues,
            currency=self.app.theme.currency,
            marks=shown,
            nowhere=nowhere,
        )
        if not as_text:
            return found
        return outline.as_text(found, outline.pointed(self.tree) if self.tree else {})

    def _begun_elsewhere(self, name: str) -> bool:
        """Whether work that is under way began on a page the person has left
        since, a reply that was still being written or a handler that waited
        for a task. What it says of a component by its name is not said of
        this page's, unless that goes with every page."""
        began = context.visit()
        if began is None or began >= self.since:
            return False
        ids = self.named(name)
        return not (ids and self.tree is not None and all(map(self.tree.stays, ids)))

    def reset(self, key: str) -> None:
        """Put the component with this key back to its default: the draft an
        input holds, a form's fields, a tab strip's choice.

        It happens once the next drawing has gone out, so a default the
        handler changed first is the one the component goes back to. Asked by
        work that began on a page the person has left since, nothing is put
        back: the component by that key is another page's."""
        if self._begun_elsewhere(key):
            return
        ids = self.named(key)
        # A form that is put back shows nothing of its last submit.
        self._form_issues = {
            k: v
            for k, v in self._form_issues.items()
            if not any(k == i or k.startswith(i + "/") for i in ids)
        }
        self._resets_asked.append(key)
        self._nudge(now=True)

    def focus(self, name: str) -> None:
        """Put the keyboard in a component, named by its key or its id, or
        in the first thing in it that takes the keyboard. Of several with
        that key it is the first on the page.

        It happens once the next drawing has gone out. So a handler can open
        a dialog and name a field in it, and one that asks for another page
        first names a field of that page. The last one asked for before that
        drawing is the one that gets it. A field the keyboard should be in
        whenever the page is put on a tab says so itself, with
        ``autofocus=True``."""
        if not self._wanted and self._begun_elsewhere(name):
            return
        self._focus_asked = name
        self._focus_is_for_next = bool(self._wanted)
        self._refresh_now()

    def download(self, filename: str, content: Any, mime: str | None = None) -> FileRef:
        """Send a file to the tab without a button: the tab fetches it over the
        socket. Bytes, text, a path or a callable make a copy that is the
        session's until the tab has it. A ``FileRef`` is sent as it is and
        stays the session's file."""
        ref = content_to_file(self, content, filename, mime, passing=True)
        self.command("download", id=ref.id, filename=filename)
        return ref

    def _download_made(self, component: Download, content: Any) -> None:
        """Send what a ``Download`` holds, or what its callable made."""
        try:
            self.download(component.filename, content, component.mime)
        except Exception as exc:
            self._download_failed(component, exc)

    def _download_failed(self, component: Download, exc: Exception) -> None:
        log.error("download %s failed", component.filename, exc_info=exc)
        self._failed(f"the download of {component.filename}", exc)
        self.toast(self.text("download_failed"), tone="destructive")

    # ------------------------------------------------------------- chat

    def chat(self, key: str) -> Thread:
        """The messages of the Chat with this key; created on first use."""
        thread = self._threads.get(key)
        if thread is None:
            thread = self._threads[key] = Thread()
        return thread

    def drop_chat(self, key: str) -> None:
        """Forget the thread under this key, unless a reply is running in it: the
        Chat with that key starts empty next time. An app whose threads live in
        a store keeps only the open one in the session this way."""
        thread = self._threads.get(key)
        if thread is not None and not thread.busy:
            del self._threads[key]

    def _chat_message(self, event: Event, component: Chat) -> None:
        """A user turn: record the message, run the handler as this thread's turn."""
        if component.key is None:
            log.warning("a Chat needs a key to keep its messages")
            return
        thread = self.chat(component.key)
        thread.limit = component.max_messages
        payload = event.payload if isinstance(event.payload, dict) else {}
        text = str(payload.get("text") or "").strip()
        if thread.busy:
            self.toast(self.text("wait_for_reply"), tone="warning")
            # The second of two presses on a suggestion has been answered.
            asked = next((m for m in reversed(thread.messages) if m.role == "user"), None)
            if asked is None or {"type": "text", "text": text} not in asked.parts:
                self._let_go(event)
            return
        if len(text) > component.max_chars:
            self.toast(self.text("message_too_long"), tone="warning")
            self._let_go(event)
            return
        files: list[FileRef] = []
        for sent in payload.get("files") or []:
            if not isinstance(sent, dict):
                continue
            ref = self.files.get(str(sent.get("id")))
            if ref is None or ref.node != event.node:
                # Not without it: what is asked can be about that file.
                name = str(sent.get("name") or "")
                self.toast(self.text("file_gone", name=name), tone="warning")
                self._let_go(event)
                return
            files.append(ref)
        if component.attachments is not None:
            files = files[: component.attachments.max_files]
        # A command is a message on its own: one that takes no words is sent
        # with none.
        command = payload.get("command")
        if not isinstance(command, str) or not command:
            command = None
        elif all(command != listed.id for listed in component.commands):
            # No tab of the bundle's sends a command its composer does not list.
            log.warning("message on %s names a command the chat does not offer", event.node)
            self._unheard(event, "does not offer that command")
            return None
        self.files.sent(*(ref.id for ref in files))
        if not text and not files and command is None:
            return
        parts: list[dict[str, Any]] = []
        if text:
            parts.append({"type": "text", "text": text})
        for ref in files:
            parts.append(
                {
                    "type": "file",
                    "mediaType": ref.mime,
                    "url": "",
                    "filename": ref.name,
                    "fileId": ref.id,
                }
            )
        metadata: dict[str, Any] = {"at": time.time()}
        if command is not None:
            metadata["command"] = command
        message = UIMessage(
            id=secrets.token_urlsafe(8), role="user", parts=parts, metadata=metadata
        )
        thread._add(message)
        self._chat_run(event.node, thread, message)

    def _chat_run(self, node_id: str, thread: Thread, message: UIMessage) -> None:
        """Run ``on_message`` for a user message the thread holds: a new one, or one
        sent again after an edit or a regenerate."""
        files = [
            ref
            for p in message.parts
            if p.get("type") == "file"
            and isinstance(p.get("fileId"), str)
            and (ref := self.files.get(p["fileId"])) is not None
        ]
        command = (message.metadata or {}).get("command")
        turn = ChatTurn(
            self, node_id, thread, message, files, command if isinstance(command, str) else None
        )
        handler = self.tree.handler(node_id, "message") if self.tree else None
        self.refresh()
        if handler is None:
            return
        # The turn is not held while a reply streams: tool steps, tasks and
        # inline components render meanwhile; the composer is disabled by `busy`.
        thread.turn_task = self.scope.start(
            work.chat_turn(self, handler, turn), "chat turn", done=lambda _: self._chat_done(thread)
        )
        if thread.turn_task is None:
            self._chat_done(thread)

    def _chat_done(self, thread: Thread) -> None:
        """A reply is over, however it ended: the chat is free again."""
        thread.turn_task = None
        thread.reply = None
        for asked in thread.asked.values():
            asked.future.cancel()
        thread.asked.clear()
        if thread.inflight is not None:
            thread._add(thread.inflight)
            thread.inflight = None
        self.refresh()

    def _chat_stop(self, event: Event, component: Chat) -> Plan | None:
        thread = self.chat(component.key) if component.key else None
        if thread is not None and thread.turn_task is not None:
            thread.turn_task.cancel()
        handler = self.tree.handler(event.node, "stop") if self.tree else None
        return self._plain(handler, None) if handler is not None else None

    def _chat_answer(self, event: Event, component: Chat) -> None:
        """The person's answer to a question in the reply: one of the
        values the question offers, while it is open."""
        thread = self.chat(component.key) if component.key else None
        payload = event.payload if isinstance(event.payload, dict) else {}
        ask_id, value = payload.get("id"), payload.get("value")
        asked = thread.asked.get(ask_id) if thread and isinstance(ask_id, str) else None
        if asked is None or asked.future.done():
            self._unheard(event, f"has no open question with the id {ask_id!r}")
        elif not isinstance(value, str) or value not in asked.values:
            self._unheard(event, f"asks a question that does not offer {value!r}")
        else:
            asked.future.set_result(value)

    def _chat_target(
        self, event: Event, component: Chat, role: str
    ) -> tuple[Thread, int, dict[str, Any]] | None:
        """The thread and the index of the message an action names, when it is
        one of this chat's with the expected role and the thread is free."""
        if component.key is None:
            self._unheard(event, "has no key, so no thread")
            return None
        thread = self.chat(component.key)
        payload = event.payload if isinstance(event.payload, dict) else {}
        message_id = payload.get("id")
        index = thread.find(message_id) if isinstance(message_id, str) else None
        if index is None or thread.messages[index].role != role:
            said = "message of the user's" if role == "user" else "answer"
            self._unheard(event, f"has no {said} with the id {message_id!r}")
            return None
        return thread, index, payload

    def _chat_feedback(self, event: Event, component: Chat) -> Plan | None:
        """Thumbs up or down on an assistant message, with a comment; kept in the
        message's metadata so it shows after a reload, and given to ``on_feedback``."""
        target = self._chat_target(event, component, "assistant")
        if target is None:
            return None
        thread, index, payload = target
        value = payload.get("value")
        if value not in ("up", "down", None):
            self._unheard(event, f"takes 'up', 'down' or None as feedback, not {value!r}")
            return None
        comment = str(payload.get("comment") or "").strip()[:2000] or None
        message = thread.messages[index]
        metadata = dict(message.metadata or {})
        if value is None:
            metadata.pop("feedback", None)
        else:
            metadata["feedback"] = {"value": value, "comment": comment}
        message.metadata = metadata or None
        handler = self.tree.handler(event.node, "feedback") if self.tree else None
        if handler is not None:
            return self._plain(handler, message, value, comment)
        self.refresh()
        return None

    def _chat_action(self, event: Event, component: Chat) -> Plan | None:
        target = self._chat_target(event, component, "assistant")
        if target is None:
            return None
        thread, index, payload = target
        action = payload.get("action")
        if not any(a.id == action for a in component.actions):
            self._unheard(event, f"has no action {action!r}")
            return None
        handler = self.tree.handler(event.node, "action") if self.tree else None
        if handler is not None:
            return self._plain(handler, thread.messages[index], action)
        self._unheard(event, "has no handler for action")
        return None

    def _chat_regenerate(self, event: Event, component: Chat) -> None:
        """Answer a user message again: the assistant message named and everything
        after it go, and ``on_message`` runs for the user message before it."""
        if not component.regenerate:
            self._unheard(event, "does not answer again, with regenerate=False")
            return
        target = self._chat_target(event, component, "assistant")
        if target is None:
            return
        thread, index, _ = target
        if thread.busy:
            self.toast(self.text("wait_for_reply"), tone="warning")
            return
        user = next(
            (i for i in range(index - 1, -1, -1) if thread.messages[i].role == "user"), None
        )
        if user is None:
            self._unheard(event, "has no message before that answer to answer again")
            return
        # A turn can have given more than one answer, and they all go.
        thread.truncate(user + 1)
        self._chat_run(event.node, thread, thread.messages[user])

    def _chat_edit(self, event: Event, component: Chat) -> None:
        """A user message with new text: what followed it goes, and it is answered again."""
        if not component.edit:
            self._unheard(event, "takes no edits, with edit=False")
            return
        target = self._chat_target(event, component, "user")
        if target is None:
            return
        thread, index, payload = target
        if thread.busy:
            self.toast(self.text("wait_for_reply"), tone="warning")
            self._let_go(event)
            return
        text = str(payload.get("text") or "").strip()
        if len(text) > component.max_chars:
            self.toast(self.text("message_too_long"), tone="warning")
            self._let_go(event)
            return
        message = thread.messages[index]
        files = [p for p in message.parts if p.get("type") == "file"]
        if not text and not files:
            self._unheard(event, "takes no edit that leaves a message empty")
            return
        message.parts = ([{"type": "text", "text": text}] if text else []) + files
        thread.truncate(index + 1)
        self._chat_run(event.node, thread, message)

    def spawn(self, coro: Any, what: str = "work") -> asyncio.Task[Any] | None:
        """Run a coroutine for this session: it is one of the session's own,
        stopped when the session ends, and a failure it lets out is logged.
        On a session that is over it does not run at all, and there is no
        task to return."""
        self._tasks_started += 1
        child = self.scope.start(coro, what)
        if child is not None:
            context.begins(child.done)
        return child

    # ------------------------------------------------------------- tasks

    def task(
        self,
        work: Any,
        *args: Any,
        label: str | None = None,
        key: str | None = None,
        replace: bool = False,
        delay: float | None = None,
        timeout: float | None = None,
        on_done: Callable[..., Any] | None = None,
        quiet: bool = False,
        **kwargs: Any,
    ) -> Task[Any]:
        """Start work the session owns."""
        self._tasks_started += 1
        if key is not None:
            for existing in self.tasks:
                if existing.key == key and not existing.done:
                    if not replace:
                        context.begins(partial(getattr, existing, "done"))
                        return existing
                    existing.cancel()
        name = label or getattr(work, "__name__", None) or "task"
        task: Task[Any] = Task(self, name, key, quiet)
        task._on_done = on_done
        if on_done is not None:
            task._observed = True
        if not self.over:
            self.tasks.append(task)
        # On a session that is over the scope starts nothing, and the task
        # ends as cancelled there and then.
        task._begin(work, args, kwargs, timeout, delay)
        context.begins(lambda: task.done)
        self._signal_activity()
        if delay and not self.over:
            self.refresh()
        return task

    def later(self, delay: float, work: Any, *args: Any, **kwargs: Any) -> Task[Any]:
        """``task``, started after ``delay`` seconds."""
        return self.task(work, *args, delay=delay, **kwargs)

    def thread(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Task[Any]:
        """``task`` for a sync function: it runs in a worker thread."""
        return self.task(fn, *args, **kwargs)

    def _task_finished(self, task: Task[Any]) -> None:
        """A task reached a terminal status: run ``on_done`` as a handler, then render."""
        on_done = getattr(task, "_on_done", None)
        if on_done is not None and not self.over:
            # One of the session's own, so it ends with the session, and none
            # for a task the end itself cancelled.
            self._start_turn(self._plain(on_done, task), "on_done")
        if len(self.tasks) > 50:
            self.tasks = [t for t in self.tasks if not t.done][-50:] + [
                t for t in self.tasks if t.done
            ][-10:]
        self.refresh()

    # ------------------------------------------------------------- turns

    def _plain(self, handler: Callable[..., Any], *args: Any) -> Plan:
        """A handler that is not an event's own: a task's ``on_done``, a
        chat's ``on_stop``."""
        name = getattr(handler, "__name__", handler)
        return Plan(handler, (self, *args), f"the handler {name}", f"handler {name} failed")

    def _start_turn(self, plan: Plan, name: str) -> None:
        """Run a handler as a child that takes its turn. The scope gives the
        turn back when the child is done, however it ends."""
        self._inflight += 1
        self.scope.start(work.turn(self, plan), name, done=self._turn_done)

    def _turn_done(self, child: asyncio.Task[Any] | None) -> None:
        self._inflight -= 1
        if child is not None:
            self.turn.give_back(child)

    def _code_runs(self) -> None:
        """Code of the app begins for this session, or goes on after a wait
        the session knows of: on a task, on the user, on another page."""
        self._runs += 1

    def _handler_begins(self, event: Event | None = None) -> int:
        if event is not None and event.name == "change":
            # From here on, not from where the handler ends: one that waits
            # for a task lets other handlers in before it is done, and one
            # that raises has still put its value in state.
            self._typed = event.node
        if event is not None and event.name == "submit":
            self._submitted[event.node] = event.payload
        return self._effects

    def _handler_held(self, plan: Plan, seconds: float) -> None:
        """A handler kept its turn for ``seconds``, its waits on a task, on
        the user and on another page left out. One that kept it for long is
        warned about: nothing was drawn for its session in that time, and
        for as much of it as the handler did not await, no session was
        served."""
        ms = seconds * 1000
        if self.over or ms <= SLOW_HANDLER_MS:
            return
        self.warn(
            f"slow-handler:{plan.where}",
            f"{plan.where} ran for {ms:.0f} ms. The page is not drawn while a handler "
            "runs, and while it does not await, every other session waits as well. Work "
            "that takes time goes in a task that the handler itself awaits, as in "
            "result = await s.task(work), which runs a plain function in a thread",
        )

    def _move_heard(self, event: Event, through: bool) -> None:
        """A handler is done with a row that was dropped in a ``Sortable``,
        or with an event the tab waits to hear of, however it ended. The
        tab is told so after the next drawing, and with ``through`` that the
        page as drawn is the last word on it. A handler that raised, or left
        work behind that may still store something, has not said that."""
        node = self.tree.nodes.get(event.node) if self.tree is not None else None
        if event.name == "move" and node is not None and node.type == "Sortable":
            self._moves_heard.append(event.node)
        if event.tag is not None:
            self._events_heard.append((event.node, event.tag, through))

    def _handler_ended(self, plan: Plan, before: int, event: Event) -> None:
        if plan.pressed and plan.answers is None:
            self._noop_watch = (plan.where, before)
        if event.name == "change":
            self._typed = event.node

    # ------------------------------------------------------------- asking

    def open_ask(self, component: Component) -> _Ask:
        """Put a question on the page. Its future gets the answer."""
        request = secrets.token_urlsafe(8)
        component = _unlazy(component)
        if not isinstance(component, Component):
            raise TypeError("a question is a component, and this lazy function returned none")
        asked = _askable(component)
        if not _overlaid(asked):
            # A handler is waiting on the answer, so the question goes in
            # front of the page and not at the foot of it.
            asked = Dialog(asked, open=True, on_close=_noop)
        ask = _Ask(request, asked, self._loop.create_future(), by=context.node())
        self._asks[request] = ask
        self._refresh_now()
        return ask

    def close_ask(self, ask: _Ask) -> None:
        if self._asks.get(ask.request) is ask:
            del self._asks[ask.request]
        self._refresh_now()

    def _confirm_dialog(
        self,
        title: str,
        description: str | None,
        ok: str | None,
        cancel: str | None,
        destructive: bool,
        dismissable: bool = True,
    ) -> Component:
        buttons = _ConfirmButtons(
            children=[
                Button(
                    cancel or self.text("cancel"),
                    key="cancel",
                    variant="outline",
                    on_click=_noop,
                ),
                Button(
                    ok or self.text("ok"),
                    key="ok",
                    variant="destructive" if destructive else "primary",
                    on_click=_noop,
                ),
            ]
        )
        return _ConfirmDialog(
            *([Text(description)] if description else []),
            title=title,
            size="sm",
            footer=buttons,
            dismissable=dismissable,
        )

    def _ask_root(self, request: str) -> str:
        return f"{self.tree.root if self.tree else 'root'}/@ask:{request}"

    def _in_an_open_ask(self, node: str) -> bool:
        """Whether a node is a question that waits for its answer, or is in one."""
        for request in self._asks:
            root = self._ask_root(request)
            if node == root or node.startswith(root + "/"):
                return True
        return False

    def _answered(self, event: Event, component: Component) -> _Ask | None:
        """The open question an event is the answer to, or None: it is in
        none, or for its component's own handler alone."""
        for request, ask in self._asks.items():
            prefix = self._ask_root(request)
            if event.node != prefix and not event.node.startswith(prefix + "/"):
                continue
            if ask.future.done():
                return ask
            if event.name == "submit" and isinstance(component, Form):
                # From one that takes none it goes on, to be refused.
                return None if component.disabled or component.read_only else ask
            if event.name in ("close", "cancel"):
                # Nor is it an answer from a dialog that cannot be dismissed
                # or a form that shows no Cancel to press.
                shut = not getattr(component, "dismissable", True)
                none = isinstance(component, Form) and not component.cancel
                return None if shut or (event.name == "cancel" and none) else ask
            if event.name == "click" and event.node.endswith(("/ok", "/cancel")):
                return ask
            return None
        return None

    def _answer(self, ask: _Ask, event: Event, component: Component) -> None:
        """Answer a question with an event nothing else is to be done for."""
        answer: Any = None
        if isinstance(component, Form) and event.name == "submit":
            answer, issues, draft = self._form_draft(event.node, component, event.payload)
            if issues:
                said = [i.model_dump() for i in issues]
                self.command("form_issues", node=event.node, issues=said)
                return
            self._files_sent(draft)
        elif event.name == "click":
            answer = _answer_of(event)
        ask.future.set_result(answer)

    # ------------------------------------------------------------- rendering

    def refresh(self) -> None:
        """Draw the page within ``RENDER_COALESCE_SECONDS``, together with
        whatever else changes it in that time: many calls are one patch.
        For what happens beside a handler, a task's report or news from
        another session."""
        if self.over or self._elsewhere(self.refresh):
            return
        self._render_due = True
        if self._render_timer is None:
            self._render_timer = self.scope.later(RENDER_COALESCE_SECONDS, self._render_tick)

    def follow(self, signal: Signal) -> None:
        """Draw the page again whenever ``signal`` fires, for as long as the
        session is on the page it is on now. Said in the page's ``connect``
        hook, or in a handler. Leaving the page ends it, and so does the
        end of the session."""
        if not isinstance(signal, Signal):
            raise TypeError(f"s.follow() takes a millwork.Signal, not {type(signal).__name__}")
        if self.over:
            return
        self._following.add(signal)
        signal._add(self)

    def _unfollow(self) -> set[Signal]:
        """Follow nothing any more. What was followed, for a page the
        session may come back to."""
        following, self._following = self._following, set()
        for signal in following:
            signal._drop(self)
        return following

    def _nudge(self, now: bool = False) -> None:
        """``refresh()``. With ``now`` it is the drawing a person is waiting
        on."""
        (self._refresh_now if now else self.refresh)()

    def _elsewhere(self, do: Callable[..., Any], *args: Any) -> bool:
        """Have something done on the session's loop when it is asked for from
        somewhere else: a thread, or code of another loop. False on the loop
        itself, where the caller goes on."""
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if here is self._loop:
            return False
        # The loop is closed when the app has stopped, and nothing is done.
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(do, *args)
        return True

    def _refresh_now(self) -> None:
        """Draw the page for what a person is waiting on: the end of a
        handler, a question put to them. That is as the turn comes free,
        with no timer to wait out, unless the page was drawn less than
        ``RENDER_COALESCE_SECONDS`` ago. Then it is drawn when that time is
        over, counted from the end of that drawing, so events that come
        without a pause are still twenty drawings a second at most."""
        if self._elsewhere(self._refresh_now):
            return
        if not self.answers_at_once:
            self.refresh()
            return
        if self.over:
            return
        self._render_due = True
        wait = self._drawn_at + RENDER_COALESCE_SECONDS - self._loop.time()
        if wait > 0:
            if self._render_timer is None:
                self._render_timer = self.scope.later(wait, self._render_tick)
        elif self.turn.free:
            # Nobody is going to give the turn back: the loop's next step
            # draws.
            if self._render_timer is not None:
                self._render_timer.cancel()
            self._render_timer = self.scope.later(0, self._render_tick)
        else:
            # No timer here. One with no delay would run before or after
            # the turn is given back, as the loop happens to order the two.
            self._render_late = True

    def _render_tick(self) -> None:
        self._render_timer = None
        if self.turn.free:
            self._draw()
        else:
            # A handler is in the middle of its turn. The page is drawn when
            # it is done, and never from state it has half changed.
            self._render_late = True

    def _turn_free(self) -> None:
        if self._render_late:
            self._draw()

    def _draw(self) -> None:
        """Draw what is due, at its own time: its timer fired or a handler
        ended, and the turn is free."""
        if self._render_timer is not None:
            self._render_timer.cancel()
            self._render_timer = None
        # Whatever comes of it, nothing is late after this: a turn given
        # back later on finds no drawing left to make at that moment.
        self._render_late = False
        if self._wanted or not self._render_due:
            # Another page is asked for: the handler that asked may have
            # left state this page has no way to show, and the page that is
            # coming is drawn from it anyway. Or the page was drawn
            # meanwhile, by a handler that needed it as it stood.
            return
        if self.conn is None and self.tree is not None:
            # Nobody is there to see it. It stays due, and the tab that
            # comes back gets one drawing for all that changed meanwhile.
            # A handler that needs the page as it stands still draws it.
            return
        self.render()
        if not self._render_due:
            self._drawn_at = self._loop.time()

    def _before_handler(self, event: Event | None) -> None:
        """Draw the page before a handler that follows a value typed into a
        field, when that value has not been drawn yet.

        A field shows what was typed into it before the server has heard of
        it, and a patch is the difference between two drawings. A handler
        that clears the field's value right after the typing, a Post button
        pressed at once, would give a drawing equal to the one from before
        the typing: no patch, and the tab keeps the text. With a drawing in
        between, the tab is told the typed value and then the cleared one.
        The next value of the same field needs none, so typing and dragging
        stay one drawing for many changes."""
        typed = self._typed
        if typed is None:
            return
        if event is not None and event.name == "change" and event.node == typed:
            return
        self._render_due = True
        self.render()

    def flush(self) -> None:
        """Render now what is due, if the turn is free. For the test harness,
        which does not wait out the timer."""
        if self._render_timer is not None:
            self._render_timer.cancel()
            self._render_timer = None
        if self._render_due:
            self._render_tick()

    def _mount(self) -> None:
        """Put the page on a tab that has nothing of it: no page yet, or the
        failure page."""
        self._render_due = self._render_late = False
        if self.since == self.visit:
            # What the forms of the page before were told is not this page's,
            # and neither is what they opened with. With another query it is
            # the same page, and a draft on it goes on.
            self._form_issues = {}
            self._starts = {}
        failed_before = self.tree is not None and self.tree is self._failure
        self._runs_drawn = self._runs
        try:
            tree = self._page_tree()
        except Exception as exc:
            # A page that fails again under its failure page says so in a
            # toast, as a page that fails under itself does.
            self._render_failed(exc, told=failed_before)
            if failed_before:
                # What the failure page says follows what was raised this time.
                again = self._failure_tree(exc)
                if again is not None and self.tree is not None:
                    ops = diff(self.tree, again)
                    self.tree = self._failure = again
                    if ops:
                        self.post(Patch(ops=ops))
                return
            # The tab has nothing of this page to keep, so the failure is
            # said where the page would be. A later render that works is
            # mounted in its place.
            failure = self._failure_tree(exc)
            if failure is None:
                self.post(ServerError(message=self.text("render_failed"), fatal=False))
                return
            tree = self._failure = failure
        else:
            self._failure = None
        self.tree = tree
        self.files.drop_unsent()
        self._title_shown = self._title(tree)
        # The marks of this page go with it: the ones the tab had were the
        # last page's.
        self._marks_sent = [] if self._failure else marks.now(self._marks, self._spot)[0]
        self.post(
            Mount(
                root=tree.root,
                nodes=tree.nodes,
                title=self._title_shown,
                path=self.path,
                visit=self.visit,
                since=self.since,
                marks=self._marks_sent,
            )
        )
        if self._failure is None:
            self._after_drawing()

    def _after_drawing(self) -> None:
        """What was asked for the page as it is now, sent behind the
        drawing that made it so: the patch, or the whole page."""
        if self._focus_asked is not None:
            name, self._focus_asked = self._focus_asked, None
            place = self.place(name)
            if place is not None and place[1] is not None:
                self.command("focus", id=place[0], field=place[1])
            elif place is not None:
                self.command("focus", id=place[0])
            else:
                self.warn(
                    f"focus:{name}",
                    f"s.focus({name!r}) names nothing on the page: no component has"
                    " that key or that id",
                )
        self._send_resets()
        if self._print_asked:
            # The page the handler meant to print.
            self._print_asked = False
            self.command("print")
        if self._moves_heard:
            # The lists whose move a handler has dealt with. Said behind
            # the drawing, so the tab can tell a row the page moved from
            # one it left where it was, and send that one back.
            heard, self._moves_heard = self._moves_heard, []
            for node in heard:
                self.command("moved", node=node)
        if self._events_heard:
            # The events a handler has dealt with that the tab waits to
            # hear of, each by the name the tab gave it. Said behind the
            # drawing, so what a component then has from the page is the
            # page's answer to it.
            told, self._events_heard = self._events_heard, []
            for node, tag, through in told:
                self.command("heard", node=node, tag=tag, through=through)
        self._send_marks()

    def _send_resets(self) -> None:
        """Tell the tab what goes back to its default, with the defaults the
        page has as it is drawn now."""
        asked, self._resets_asked = self._resets_asked, []
        for name in asked:
            self.command("reset", ids=self.named(name))

    def _title(self, tree: Tree) -> str | None:
        """The tab's title: the root ``Page``'s own when it has one, else the page's."""
        root = tree.nodes[tree.root]
        title = root.props.get("title") if root.type == "Page" else None
        return title if isinstance(title, str) else self.page.title

    def render(self) -> None:
        """Draw the page from the state as it stands and say what changed.
        Only when the page is ready and nobody is in the middle of a turn."""
        self._render_late = False
        if self.over or self.stage != READY or not self._render_due:
            return
        self._render_due = False
        if self.tree is None or self.tree is self._failure:
            self._mount()
            return
        self._runs_drawn = self._runs
        tree = self._build()
        if tree is None:
            # Not at some later drawing that works, whenever that is. What
            # was to go back to its default does so on the page that stays.
            self._focus_asked = None
            self._send_resets()
            return
        ops = diff(self.tree, tree)
        self._check_keyless(self.tree, tree)
        self.tree = tree
        self.files.drop_unsent()
        self._typed = None
        if ops:
            self.post(Patch(ops=ops))
        self._after_drawing()
        title = self._title(tree)
        if title != self._title_shown:
            self._title_shown = title
            self.command("title", title=title)
        watch, self._noop_watch = self._noop_watch, None
        # With a lazy part kept as it was, what the handler changed may be
        # drawn there, to show when its tab is opened.
        quiet = watch is not None and not ops and self._effects == watch[1] and not tree.kept
        self._signal_activity()
        if watch is not None and quiet:
            self.warn(
                f"noop:{watch[0]}",
                f"{watch[0]} changed nothing the page shows: no patch, no command, "
                "no task, no signal. A forgotten await, state the page does not draw, or a "
                "handler that should not be one?",
            )

    def _check_keyless(self, old: Tree, new: Tree) -> None:
        """A run of keyless same-type siblings whose length changed is a data list
        without keys: every row after the change is redrawn instead of moved.
        The length is that of the places, a None among them counted: children
        that are written out, one of them there or not, keep their places."""
        for node_id, kind in new.keyless_runs.items():
            before, now = old.components.get(node_id), new.components[node_id]
            if before is not None and len(before.children) != len(now.children):
                self.warn(
                    f"keyless:{node_id}",
                    f"{node_id} is a list of {kind} rows without keys; give each a key so "
                    "a change moves rows instead of redrawing them",
                )

    def _check_forms(self, tree: Tree) -> None:
        """A field or a key that is misspelled in what a form is told of its
        fields changes nothing on the page. Each is looked into once, for the
        model and not for the form, which may be drawn for every record."""
        for node_id in tree.session_bound:
            form = tree.components.get(node_id)
            if not isinstance(form, Form):
                continue
            for stray in form._strays:
                # By its name: a model may be made anew at every drawing.
                name = form.model.__name__
                if (name, stray) in self._strays_seen:
                    continue
                self._strays_seen.add((name, stray))
                said = _about(form, stray)
                if said is not None:
                    self.warn(f"form:{name}:{stray}", f"in the form of {name} at {node_id}, {said}")

    def _check_shares(self, tree: Tree) -> None:
        """A progress bar's value is a share from 0 to 1. One given as a
        percentage is drawn full, which looks like a bar that works."""
        for node_id, node in tree.nodes.items():
            value = node.props.get("value") if node.type == "Progress" else None
            # A sum of shares can come out a hair above 1, which is 1.
            if isinstance(value, int | float) and value > 1.001:
                self.warn(
                    f"share:{node_id}",
                    f"{node_id} is a ui.Progress with the value {value:g}, which is drawn "
                    "as a full bar: a value is a share from 0 to 1, so half is 0.5",
                )

    def _check_icons(self, tree: Tree) -> None:
        """The icons a page gives as files under ``/public/``. One that is
        not in the public folder draws nothing, and where it should be is
        easy to miss on a page, so it is said here, once. An app that serves
        ``/public`` itself has no folder to look in."""
        folder = self.app.public_dir
        if folder is None:
            return
        for path in tree.icon_files - self._icon_files:
            self._icon_files.add(path)
            if not (folder / path.removeprefix("/public/")).is_file():
                self.warn(
                    f"icon:{path}", f"the icon {path} names a file that is not in the public folder"
                )

    def warn(self, key: str, message: str) -> None:
        """A development warning: one log line per session and key, and in debug mode a
        toast as well, so the author sees it where it happened."""
        if key in self._warned:
            return
        self._warned.add(key)
        log.warning("%s: %s", self.page.path, message)
        if self.app.debug:
            self.command("toast", message=message, tone="warning", title="millwork")

    def _signal_activity(self) -> None:
        """Tell the tab when work starts and ends, so it can keep a host that scales
        to zero awake while a task or a reply is running."""
        busy = any(not t.done for t in self.tasks) or any(th.busy for th in self._threads.values())
        if busy != self._busy:
            self._busy = busy
            self.command("activity", busy=busy)

    def _failure_tree(self, error: BaseException) -> Tree | None:
        """The framework's page for a page function that raised, or None when
        that cannot be built either."""
        from millwork.app import _failed_view

        token = context.bind(self)
        try:
            return build(_failed_view(self, error))
        except Exception:
            log.exception("the failure page of %s could not be built", self.page.path)
            return None
        finally:
            context.unbind(token)

    def _render_failed(self, exc: BaseException, told: bool) -> None:
        """The page function raised: logged, and said to the tab as a toast
        when the tab keeps showing what it had."""
        log.exception("page %s failed to render", self.page.path)
        self._failed(f"the page function of {self.page.path}", exc)
        if told:
            self.post(ServerError(message=self.text("render_failed"), fatal=False))

    def _build(self) -> Tree | None:
        """The page's tree, or None when the page function raised: the tab
        keeps the page it has and is told."""
        try:
            return self._page_tree()
        except Exception as exc:
            self._render_failed(exc, told=True)
            return None

    def _page_tree(self) -> Tree:
        # Bound for the render and the build: wire values (a FileRef, a task)
        # read the current session while the tree is walked.
        token = context.bind(self)
        try:
            started = time.perf_counter()
            root: Any = self.page.render(self)
            if isinstance(root, Lazy):
                # Nothing above it could say that it does not show.
                root = root.result()
            took = time.perf_counter() - started
            if not isinstance(root, Component):
                raise TypeError(
                    f"page {self.page.path} returned {type(root).__name__}, not a component"
                )
            if self._asks:
                # On a copy, since the page function can return a component
                # that it keeps, for every session.
                asks = [
                    ask.component.model_copy(update={"key": f"@ask:{request}"})
                    for request, ask in self._asks.items()
                ]
                root = root.model_copy(update={"children": [*root.children, *asks]})
            last = self.tree if self.tree is not self._failure else None
            tree = build(root, last=last, showing=self._showing, wanted=self._parts_due)
            if tree.icon_files:
                self._check_icons(tree)
            self._check_shares(tree)
            self._check_forms(tree)
            for node_id, (kind, said) in tree.undrawn.items():
                if node_id == tree.root and self._asks:
                    # The questions of a page are drawn whatever its root is.
                    continue
                # Once for a component, since a list may have one in every row.
                self.warn(
                    f"undrawn:{kind}",
                    f"the {kind} at {node_id} was given {said} to hold, and it draws nothing "
                    "inside it. A text goes in one of its props, a component beside it",
                )
            # The lazy functions are the page function in parts, so their
            # time is its time.
            ms = (took + tree.spent) * 1000
            # Two slow builds in a row: a page that does I/O is slow every time,
            # while one wall-clock hiccup (a collection, a busy process) is not.
            self._slow_builds = self._slow_builds + 1 if ms > SLOW_PAGE_MS else 0
            if self._slow_builds >= 2:
                self.warn(
                    "slow-page",
                    f"the page function took {ms:.0f} ms. It builds the tree and nothing "
                    "else, so I/O belongs in connect or a task. A tree that is slow for "
                    "its size alone shows fewer rows at a time, or has the tabs that are "
                    "not the open one in ui.lazy",
                )
            if self._showing:
                self._showing = {k: v for k, v in self._showing.items() if k in tree.nodes}
            if self._found:
                self._found = {k: v for k, v in self._found.items() if k in tree.nodes}
            if self._form_issues:
                self._form_issues = {k: v for k, v in self._form_issues.items() if _drawn(tree, k)}
            self._note_starts(tree)
            return tree
        finally:
            context.unbind(token)

    # ------------------------------------------------------------- events

    def event(self, event: Event) -> None:
        """The tab says something happened on a node. It is looked at by a
        child of the session, which takes its turn if a handler is to run."""
        if self.over:
            return
        if event.visit is None:
            event = event.model_copy(update={"visit": self.visit})
        if self._inflight >= MAX_INFLIGHT and not (
            self._inflight < 2 * MAX_INFLIGHT and self._in_an_open_ask(event.node)
        ):
            # An answer to an open question resolves a waiting handler and
            # starts no new work, so it passes the bound: the backlog cannot
            # clear without it. It has a bound of its own, as far again.
            if not self._overflowed:
                self._overflowed = True
                log.warning("session %s: %d messages pending, dropping", self.id, MAX_INFLIGHT)
                self.post(ServerError(message=self.text("too_many_actions"), fatal=False))
            self._let_go(event)
            self._dealt_with(event)
            return
        self._overflowed = False
        self._inflight += 1
        self.scope.start(
            work.event(self, event),
            f"event {event.name} on {event.node}",
            done=self._turn_done,
        )

    # A tab has a page on the screen until the next one is there, so what comes
    # in can be of a page that was left, or of the same page as it was with
    # another query. Four rules, by what the tab says it had on the screen:
    #
    # - What is of another page is not acted on. This page can have a node by
    #   the same id.
    # - What a person entered goes along to the page with another query, and
    #   waits for it. The tab goes on showing it.
    # - What they pressed does not. The button was on the page as it was.
    # - The parts that go with every page, and a toast, are of no page, and
    #   a press on one waits as well. It does not when a handler asked for the
    #   page: that is the second press of a double click on it.
    #
    # Whatever is not acted on is said to be unheard, for who waits for it.

    def _of_no_page(self, event: Event) -> bool:
        if event.node.startswith("toast:"):
            return True
        # While a page is being opened, the one that is left has the parts.
        tree = self.tree or (self._previous[3] if self._previous else None)
        return tree is not None and tree.stays(event.node)

    def waits(self, event: Event) -> bool:
        """Whether an event is kept until the page that is being opened is
        there."""
        if self.ready:
            return False
        return self.entered(event) or (self._of_no_page(event) and not self._sent_on)

    def of_another_page(self, event: Event) -> bool:
        """Whether an event is of a page the session has left. What stays over
        the pages, a header say, is of none. But a button there whose handler
        went to another page has been pressed: another press on it, on the
        page as it was, is the second of a double click."""
        visit = event.visit or 0
        if visit >= self.since:
            return False
        if self._of_no_page(event):
            left, by = self._sent_on_from
            return visit <= left and event.node == by and not self.entered(event)
        return True

    def outdated(self, event: Event) -> bool:
        """Whether an event is a press on this page as it was before it was
        asked for again."""
        return (
            (event.visit or 0) < self.visit
            and not self.entered(event)
            and not self._of_no_page(event)
        )

    def entered(self, event: Event) -> bool:
        """Whether an event says what a person entered: the value of a field,
        the rows that are ticked, a message, a form with something else in it
        than it was last sent with, which the second press of a double click
        has not. A toast is gone once its button is pressed, so that press is
        kept like something entered."""
        match event.name:
            case "change" | "edit" | "message":
                return True
            case "select":
                return isinstance(event.payload, list)
            case "submit":
                return bool(self._submitted.get(event.node, _noop) != event.payload)
        return event.node.startswith("toast:")

    def again(self, plan: Plan) -> Plan | None:
        """What a plan comes to once the page it was made on was asked for
        again, for whoever holds the turn. None when there is nothing left
        to do."""
        self.files.not_sent(plan.files)
        event = plan.event
        if event is None:
            return None
        if self.of_another_page(event) or self.outdated(event):
            self._unheard(event, "was on the page as it was before")
            return None
        return self.sort(event)

    def shown(self, event: Event) -> None:
        """The tab says which tab of a ``Tabs`` is open. It says so when the
        ``Tabs`` appear, when the choice changes and when the socket opens,
        so saying it twice changes nothing. The lazy parts under the ``Tabs``
        go by it. No handler of the app's hears of it."""
        if self.over or not isinstance(event.payload, str):
            return
        if self.tree is None or self.stage != READY:
            # On its way to a page. What is said now is for the page that
            # comes, or for the one gone back to, and is read when either is
            # drawn. The tab's word is not checked against a page here, so
            # there is a bound on how much of it is kept.
            if event.node in self._showing or len(self._showing) < SHOWING_KEPT:
                self._showing[event.node] = event.payload
            return
        component = self.tree.components.get(event.node)
        if (
            not isinstance(component, Tabs)
            or "value" in component.model_fields_set
            or event.payload not in component.tab_ids()
        ):
            log.debug("tab %r of %s is not one to show", event.payload, event.node)
            return
        before = component.shown(self._showing.get(event.node))
        self._showing[event.node] = event.payload
        if before != event.payload:
            # Other than what the page was drawn by, so it is drawn again.
            self._refresh_now()

    def _searched(self, node_id: str, options: Any) -> None:
        """A search answered with these options, which its field now has
        on offer. A tab shows the answer to its last search, and one that
        crossed a newer search on the way, so a few are kept."""
        if not isinstance(options, list):
            return
        values = frozenset(
            o["value"]
            for o in options
            if isinstance(o, dict) and type(o.get("value")) is str and not o.get("disabled")
        )
        self._found.setdefault(node_id, deque(maxlen=FOUND_KEPT)).append(values)

    def kept_part(self, node_id: str) -> str | None:
        """The lazy part that holds this node as it was at an earlier render."""
        return self.tree.kept_part(node_id) if self.tree is not None else None

    def bring_up(self, node_id: str) -> bool:
        """Draw the page now with the kept part a node is in built again, so
        the node is as the page has it. For whoever holds the turn. False
        when the part cannot be built, and then nothing in it is to be
        called."""
        tried: set[str] = set()
        while (part := self.kept_part(node_id)) is not None:
            if part in tried or self.over or self.stage != READY:
                return False
            # A part inside the one just built can be kept in its turn, so
            # the ones on the way down are all asked for.
            tried.add(part)
            self._parts_due = set(tried)
            try:
                self._render_due = True
                self.render()
            finally:
                self._parts_due = set()
        return True

    def answer(self, msg: Answer) -> None:
        """The tab answered an ``ask``. Asks arrive with tasks; until then, log."""
        log.warning("answer for unknown request %s", msg.request)

    def sort(self, event: Event) -> Plan | None:
        """What an event comes to: done here and now when it needs no turn,
        or a handler to run in one.

        Everything the tab sends is untrusted: the node must exist in the
        current tree, a disabled component takes no events, an upload refers
        only to files uploaded for that node, a form submit is validated
        before its handler sees it.
        """
        if self.tree is None or self.over or self.stage != READY:
            return None
        if event.node.startswith("toast:") and event.name == "action":
            handler = self._toast_actions.pop(event.node[6:], None)
            if handler is None:
                log.debug("toast action %s unknown or already used", event.node[6:])
                return None
            return Plan(handler, (self, None), "a toast action", "toast action failed")
        component = self.tree.components.get(event.node)
        if component is None:
            log.debug("event %r for unknown node %r", event.name, event.node)
            self._let_go(event)
            return None
        ask = self._answered(event, component)
        if ask is not None:
            if ask.future.done() or ask.taking is not None:
                self._unheard(event, "is in a question that is being answered")
                return None
            if self.tree.handler(event.node, event.name) in (None, _noop):
                self._answer(ask, event, component)
                return None
        shut = _shut(self.tree, component, event)
        if shut is not None:
            log.debug("event %r on node %r dropped, which %s", event.name, event.node, shut)
            self._unheard(event, shut)
            return None
        payload = event.payload

        if isinstance(component, Chat):
            chat_events: dict[str, Callable[[Event, Chat], Plan | None]] = {
                "message": self._chat_message,
                "stop": self._chat_stop,
                "feedback": self._chat_feedback,
                "action": self._chat_action,
                "regenerate": self._chat_regenerate,
                "edit": self._chat_edit,
                "answer": self._chat_answer,
            }
            starts_a_reply = event.name in ("message", "regenerate", "edit")
            if starts_a_reply and self.tree.handler(event.node, "message") is None:
                self._unheard(event, "has no handler for message")
                return None
            if event.name in chat_events:
                return chat_events[event.name](event, component)

        if event.name == "download" and isinstance(component, Download):
            token = context.bind(self)
            try:
                content = component.content
                if callable(content):
                    content = content()
                if inspect.isawaitable(content):
                    # What an async function makes is waited for in a turn,
                    # as a handler is.
                    name = component.filename
                    return Plan(
                        work.awaited_download,
                        (self, component, content),
                        f"the download of {name}",
                        f"download {name} failed",
                    )
                self._download_made(component, content)
            except Exception as exc:
                self._download_failed(component, exc)
            finally:
                context.unbind(token)
            return None

        handler = self.tree.handler(event.node, event.name)
        if isinstance(component, Custom) and event.name not in component.events:
            # No handler by the event's own name, so it goes to the one
            # for every event, which is told the name as well.
            handler = component.on_event
            payload = (event.name, payload)
        if handler is None:
            log.warning("no handler for %s on %s", event.name, event.node)
            self._unheard(event, f"has no handler for {event.name}")
            return None

        try:
            drawn = self.tree.nodes.get(event.node)
            # A component of the app's own is drawn under its own name,
            # which may be one of the catalog's.
            if drawn is not None and not isinstance(component, Custom):
                found = frozenset().union(*self._found.get(event.node, ()))
                payload = offers.given(self.tree, drawn, event.name, payload, found)
        except offers.Refused as refused:
            # No tab of the bundle's sends this, so it is worth a line.
            log.warning("%s on %s %s", event.name, event.node, refused)
            self._unheard(event, str(refused))
            return None

        given: dict[str, Origin] = {}
        if event.name == "upload" and isinstance(component, FileUpload):
            # The tab echoes the upload route's answers; the session's own records are
            # the truth, and only files uploaded for this node count.
            ids = [d.get("id") for d in payload or [] if isinstance(d, dict)]
            payload = [
                ref
                for i in ids
                if isinstance(i, str)
                and (ref := self.files.get(i)) is not None
                and ref.node == event.node
            ][: component.max_files if component.multiple else 1]
            if not payload:
                return None
            given = self.files.sent(*(ref.id for ref in payload))

        form: str | None = None
        if event.name == "submit" and isinstance(component, Form):
            form = event.node
            instance, issues, draft = self._form_draft(event.node, component, payload)
            if issues:
                self.command(
                    "form_issues", node=event.node, issues=[i.model_dump() for i in issues]
                )
                return None
            given = self._files_sent(draft)
            payload = instance

        return Plan(
            handler,
            (self, payload),
            f"the {event.name} handler on {event.node}",
            f"handler {event.name} on {event.node} failed",
            event=event,
            question=_confirmation(component, event),
            form=form,
            visit=self.visit,
            typed=event.name == "change" and isinstance(component, Input | Textarea),
            pressed=_is_press(component, event.name),
            offered=(self.tree, self._runs_drawn)
            if _asks_for_something(component, event.name)
            else None,
            files=given,
            answers=(ask, payload if form is not None else _answer_of(event))
            if ask is not None
            else None,
        )

    def still_offers(self, plan: Plan, asked: bool = False) -> bool:
        """Whether the page still offers what a press asked for, now that
        the press has its turn. For whoever holds the turn.

        A press that waited was made on the page as it was before the
        handlers in front of it ran. One of them may have disabled its
        button, taken its row away, asked a question or gone to another
        page, as the first press of a double click does, and then there is
        nothing left to press.

        The page is not drawn for what someone else has changed in the
        meantime. That is for the handler to find, which can say so, where a
        press that is dropped says nothing. A question draws it, so once a
        person has answered one, ``asked``, the handler also runs for what
        is gone by then."""
        event = plan.event
        if plan.offered is None or event is None:
            return True
        page, runs = plan.offered
        why: str | None
        if self._being_left():
            # The page may have no way to show what the handler that asked
            # for the other one has left in state.
            why = "is on a page that is being left"
        elif any(ask.by == event.node for ask in self._asks.values()):
            why = "has asked a question that is still open"
        elif runs == self._runs:
            return True
        else:
            if self._render_due and self._runs_drawn != self._runs:
                self.render()
            why = self._withdrawn(event, page)
            if asked and why == GONE:
                why = None
        if why is None:
            return True
        log.debug("event %r on node %r came too late, which %s", event.name, event.node, why)
        self._unheard(event, why)
        return False

    def _being_left(self) -> bool:
        """Whether a handler has asked for another page, which is still to
        be opened."""
        return any(self._leads_away(want) for want in self._wanted)

    def _leads_away(self, want: Want) -> bool:
        """Whether a handler of this page has left it with that. A person
        who follows a link has not taken back what they pressed before, and
        a route of the app's leaves the session on its page."""
        return want.own and not self.app.serves(marks.spelled(want.path.partition("#")[0]))

    def _withdrawn(self, event: Event, page: Tree) -> str | None:
        """Why the page as it is drawn now does not offer what an event asks
        for that was taken on an earlier drawing of it, or None when it
        does."""
        at = self.tree.now_at(event.node, page) if self.tree is not None else None
        if at is None:
            return GONE
        if not self.bring_up(at) or self.tree is None:
            return "is in a part of the page that cannot be built"
        component = self.tree.components.get(at)
        if component is None:
            return GONE
        shut = _shut(self.tree, component, event.model_copy(update={"node": at}))
        if shut is not None:
            return shut
        if self.tree.handler(at, event.name) is None:
            return f"has no handler for {event.name}"
        try:
            offers.given(self.tree, self.tree.nodes[at], event.name, event.payload)
        except offers.Gone:
            return GONE
        except offers.Refused as refused:
            return str(refused)
        return None

    def _note_starts(self, tree: Tree) -> None:
        """Keep what each form of a tree opens with, next to the last few
        it opened with before."""
        starts: dict[str, dict[str, Any]] = {}
        for node, component in tree.components.items():
            if not isinstance(component, Form):
                continue
            kept = self._starts.get(node, {})
            drawn = tree.nodes.get(node)
            opened = drawn.props.get("initial") if drawn is not None else None
            start = opened.get(START) if isinstance(opened, Mapping) else None
            if isinstance(start, str):
                # A copy, since the page may hand the form an object of its own
                # and change it afterwards, and the draft is of what it held
                # now. One by the same name is the same to a tab and can hold
                # something else behind it, another secret say.
                kept.pop(start, None)
                try:
                    kept[start] = copy.deepcopy(component.initial)
                except Exception:
                    kept[start] = component.initial
                while len(kept) > STARTS_KEPT:
                    del kept[next(iter(kept))]
            if kept:
                starts[node] = kept
        self._starts = starts

    def _start_of(self, node: str, form: Form, sent: Any) -> tuple[Any, bool]:
        """What a draft was made from, and whether that is still known. A
        draft that names no start is taken to be of the form as it is."""
        start = sent.get(START) if isinstance(sent, Mapping) else None
        if not isinstance(start, str):
            return form.initial, True
        kept = self._starts.get(node, {})
        if start not in kept:
            return None, False
        # Used last, so the last to go.
        kept[start] = kept.pop(start)
        return kept[start], True

    def _form_draft(
        self, node: str, form: Form, sent: Any
    ) -> tuple[BaseModel | None, list[Issue], Any]:
        """What a submit comes to: the instance, or the issues, and the draft
        they were made of. The draft is first brought back to what the form
        on the page could have sent, since the tab is not trusted with the
        fields the form hides or leaves out, nor with a choice or a range
        that only the form narrows."""
        drawn = self.tree.nodes.get(node) if self.tree is not None else None
        spec = drawn.props.get("schema") if drawn is not None else None
        began = time.perf_counter()
        initial, known = self._start_of(node, form, sent)
        if not known:
            # The rows of the draft say which rows they were of a start that
            # is not kept any more, so what they hold unshown is not known.
            said = Issue(pointer="", message=self.text("form_changed"), code="form_changed")
            return None, [said], sent
        lookup = self._form_file(node, initial)
        # One the form itself opened with is the app's to know of.
        own = {file["id"] for _, file in file_dicts(initial)}
        gone = [
            self._file_gone(at, str(file["name"]))
            for at, file in file_dicts(sent)
            if file["id"] not in own and lookup(file["id"]) is None
        ]
        if gone:
            # Shown in the tab still, from the session before this one say.
            return None, gone, sent
        draft = resolve_files(sent, lookup)
        instance: BaseModel | None = None
        issues: list[Issue] = []
        if isinstance(spec, Mapping):
            draft, issues = offered(spec, draft, initial, self.text)
        if issues:
            # What the form as it was drawn refuses, and next to it what the
            # model does, so that a person hears of all of it at once. A
            # validator may count on the limits that were broken here, so one
            # that fails on them says nothing.
            at = {issue.pointer for issue in issues}
            with contextlib.suppress(Exception):
                _, wrong = validate(form.model, draft, self.text)
                issues += [issue for issue in wrong if issue.pointer not in at]
        else:
            instance, issues = validate(form.model, draft, self.text)
        # How long a draft takes to check is for whoever wrote it to say, so
        # it counts as what reading its client costs.
        self.app.pace(self.client or "?").took(time.perf_counter() - began)
        return instance, issues, draft

    def _file_gone(self, at: str, name: str) -> Issue:
        return Issue(pointer=at, message=self.text("file_gone", name=name), code="file_gone")

    def _form_file(self, node: str, initial: Any) -> Callable[[str], Any]:
        """A lookup for the files a form's draft refers to: uploaded for that
        form, or what the form opened with, or none."""
        opened = files_in(initial)

        def lookup(file_id: str) -> Any:
            ref = self.files.get(file_id)
            if ref is not None and (ref.node == node or file_id in opened):
                return ref
            return opened.get(file_id)

        return lookup

    def _files_sent(self, draft: Any) -> dict[str, Origin]:
        """The files in a draft that goes to a handler are the app's now."""
        if isinstance(draft, FileRef):
            return self.files.sent(draft.id)
        inside = draft.values() if isinstance(draft, dict) else draft
        given: dict[str, Origin] = {}
        if isinstance(draft, dict | list):
            for value in inside:
                given.update(self._files_sent(value))
        return given

    # --------------------------------------------------------- requests

    def request(self, conn: Connection, msg: Request, pipe: Pipe | None) -> None:
        """Begin answering a ``request`` with a ``reply``, for the connection
        it came in on. Registered here, in the step, so that a ``cancel`` or
        the bytes right behind it on the socket find it. What is registered
        here is taken back by the scope when the child is done, however it
        ends, and that includes a child that never ran a line."""
        if self.over:
            conn.forget(msg.request)
            return
        if msg.request in self._requests:
            if pipe is not None:
                conn.forget(msg.request)
            conn.say(Reply(request=msg.request, error="duplicate request"))
            return
        if len(self._requests) >= MAX_REQUESTS:
            conn.forget(msg.request)
            conn.say(Reply(request=msg.request, error="too many requests"))
            return
        key = (msg.node, msg.name) if msg.name not in ("file", "upload") else None
        self._requests[msg.request] = (None, conn)
        child = self.scope.start(
            work.request(self, conn, msg, pipe, self.visit),
            f"request {msg.name} on {msg.node}",
            done=lambda done: self._request_done(conn, msg.request, key, done),
        )
        if child is None or msg.request not in self._requests:
            return
        self._requests[msg.request] = (child, conn)
        if key is not None:
            # A newer handler request on the same node and name takes the
            # place of the one in flight: a search never answers for what was
            # typed before.
            previous = self._queries.get(key)
            if previous is not None:
                previous.cancel()
            self._queries[key] = child

    def _request_done(
        self,
        conn: Connection,
        request: str,
        key: tuple[str, str] | None,
        child: asyncio.Task[Any] | None,
    ) -> None:
        self._requests.pop(request, None)
        conn.forget(request)
        if child is not None:
            # A request takes the turn only to have a kept part built, and
            # gives it back itself. This is for one that ended before it
            # could.
            self.turn.give_back(child)
        if key is not None and self._queries.get(key) is child:
            del self._queries[key]
        if child is None or child.cancelled():
            # Cancelled by the tab, a newer request, or the connection going
            # away: the reply, if it still has somewhere to go, says so.
            conn.say(Reply(request=request, error="cancelled"))

    def cancel(self, request: str) -> None:
        entry = self._requests.get(request)
        if entry is not None and entry[0] is not None:
            entry[0].cancel()

    def _drop_requests(self, conn: Connection) -> None:
        """Every request belongs to the connection it came in on: when that
        goes, so do they."""
        for child, theirs in list(self._requests.values()):
            if theirs is conn and child is not None:
                child.cancel()

    def upload_spec(self, node_id: str, field: str | None) -> tuple[list[str] | None, int]:
        """What an upload for this node may be: ``(accept, max_bytes)``. Raises ``Reject``."""
        from millwork.forms import field_spec, file_fields

        if self.tree is None:
            # Another page is being opened.
            raise Reject("no page to upload to", key="file_interrupted")
        component = self.tree.components.get(node_id)
        accept: list[str] | None
        max_mb: int | None
        if offers.veiled(self.tree, node_id) is not None:
            # Closed or hidden, it shows no way to send a file.
            raise Reject("no upload component for this node")
        if isinstance(component, FileUpload) and not component.disabled:
            accept, max_mb = component.accept, component.max_size_mb
        elif isinstance(component, Chat) and component.attachments and not component.disabled:
            accept, max_mb = component.attachments.accept, component.attachments.max_size_mb
        elif isinstance(component, Form) and not (component.disabled or component.read_only):
            # The pointer of a file field in the draft; a list index is dropped to find
            # it in the spec, which knows list items without an index.
            pointer = re.sub(r"/\d+(?=/|$)", "", field or "")
            # The form as it was drawn: with what ``overrides`` set for the
            # field, and without a field that ``fields`` left out.
            drawn = self.tree.nodes[node_id].props.get("schema")
            schema = drawn if isinstance(drawn, dict) else field_spec(component.model)
            spec = file_fields(schema).get(pointer)
            if spec is None:
                raise Reject("no file field at this pointer")
            accept, max_mb = spec.get("accept"), spec.get("max_size_mb")
        else:
            raise Reject("no upload component for this node")
        return accept, (max_mb * 1024 * 1024 if max_mb else self.app.files.default_max_bytes)


def _confirmation(component: Component, event: Event) -> tuple[str, bool] | None:
    """The question to ask before this event's handler runs, if the component wants one.

    ``Button.confirm`` and ``MenuItem.confirm`` carry the text, and a
    destructive button or item asks it in the dialog's destructive style.
    The style alone asks nothing: whether an action can be undone is the
    app's knowledge, not the framework's.
    """
    if isinstance(component, Button) and event.name == "click" and component.confirm:
        return component.confirm, component.variant == "destructive"
    payload = event.payload
    action = payload[0] if isinstance(payload, list | tuple) and payload else payload
    for item in _menu_items(component, event.name):
        if item.id != action:
            continue
        confirm = getattr(item, "confirm", None)
        if confirm:
            return confirm, bool(getattr(item, "destructive", False))
    return None


def _menu_items(component: Component, event: str) -> list[Any]:
    """The items the event picks from: a table's row actions, a file card's
    actions, a chat message's actions, or a dropdown menu's items."""
    if event == "action":
        return getattr(component, "row_actions", None) or getattr(component, "actions", None) or []
    if event == "select" and isinstance(component, DropdownMenu):
        return component.items
    return []


@dataclass
class _Ask:
    request: str
    component: Component
    future: asyncio.Future[Any]
    by: str | None = None
    """The component whose handler asked it, by its node."""
    taking: asyncio.Future[None] | None = None
    """While a handler of the question's own is at work on the answer, and
    nothing else answers it: done when the handler is."""


class _ConfirmDialog(Dialog):
    """The window of a confirm: a Dialog that says it wants an answer, which
    a screen reader tells apart from a window to read or to fill in."""

    def wire_extra(self) -> dict[str, Any]:
        return {"alert": True}


class _ConfirmButtons(Component):
    """The footer of a confirm dialog: a row the session recognises by its button keys."""

    type: ClassVar[str] = "Row"
    gap: int = 2
    justify: Literal["end"] = "end"


_said_no_zones = False


def zone_of(name: str | None) -> ZoneInfo | None:
    """The time zone a tab named, or None for no name and for a name there
    is no zone by."""
    global _said_no_zones
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except Exception:
        # The name is whatever a client sent, and a lookup fails in more
        # ways than one.
        pass
    try:
        ZoneInfo("UTC")
    except Exception:
        if not _said_no_zones:
            _said_no_zones = True
            log.warning(
                "this Python has no time zone data, so s.timezone is None in every "
                "session. The tzdata package brings it"
            )
    else:
        log.debug("a tab named a time zone there is none by: %r", name)
    return None


# The events that are someone's press on a thing that shows nothing of it
# by itself.
_PRESSES = frozenset({"click", "submit", "action", "row_click"})


def _is_press(component: Component, event: str) -> bool:
    if isinstance(component, Custom):
        return False
    # A menu closes at a choice, and a table's ``select`` is rows ticked.
    return event in _PRESSES or (event == "select" and isinstance(component, DropdownMenu))


def _asks_for_something(component: Component, event: str) -> bool:
    """Whether an event asks for something to be done, where the others tell
    of a value: a press, and what closes a window, a form or an alert."""
    if isinstance(component, Custom):
        return False
    return event in ("close", "cancel", "dismiss") or _is_press(component, event)


def _shut(tree: Tree, component: Component, event: Event) -> str | None:
    """Why a component of a page takes no such event as the page is drawn, or
    None when it does."""
    veil = offers.veiled(tree, event.node, isinstance(component, Custom))
    if veil is not None:
        return veil
    if _emptied(component, event):
        return None
    for off in ("disabled", "loading"):
        if getattr(component, off, False) and not _despite_disabled(component, event):
            return f"is {off}"
    says = event.name == "submit" or (event.name == "change" and not isinstance(component, Form))
    if says and isinstance(component, Form | Input | Textarea) and component.read_only:
        return "is read-only"
    return None


def _answer_of(event: Event) -> bool | None:
    """What a press answers a question with: OK, or nothing."""
    return True if event.name == "click" and event.node.endswith("/ok") else None


def _noop(*args: Any, **kwargs: Any) -> None:
    return None


def _askable(component: Component) -> Component:
    """A copy whose Dialog opens and closes, and whose Forms submit, into the ask."""
    update: dict[str, Any] = {}
    if isinstance(component, Dialog | Sheet):
        update["open"] = True
        if component.on_close is None:
            update["on_close"] = _noop
    if isinstance(component, Form):
        # The tab sends a submit and a cancel only where there is a handler.
        update |= {
            name: _noop for name in ("on_submit", "on_cancel") if getattr(component, name) is None
        }
    for name in ("footer", "action"):
        slot = _unlazy(getattr(component, name, None))
        if isinstance(slot, Component):
            update[name] = _askable(slot)
    children = [_unlazy(c) for c in component.children]
    update["children"] = [_askable(c) if isinstance(c, Component) else c for c in children]
    return component.model_copy(update=update)


def _emptied(component: Component, event: Event) -> bool:
    """Whether a field tells that it is empty, which one that is emptied as
    it is sent does right behind its text. The handler of that text can have
    shut the field by then, and the page would go on with what was sent."""
    if not isinstance(component, Input | Textarea) or not component.clear_on_submit:
        return False
    return event.name == "change" and event.payload == ""


def _despite_disabled(component: Component, event: Event) -> bool:
    """What a disabled component still takes. A disabled chat starts no
    reply: it takes no message, no edit and no second try. A reply can
    still be stopped and rated, a question it asks can be answered, and a
    message's actions still run. A disabled form takes no submit and can
    still be left."""
    if isinstance(component, Chat):
        return event.name in ("stop", "feedback", "action", "answer")
    return isinstance(component, Form) and event.name == "cancel"


def _overlaid(component: Component) -> bool:
    """Whether a question brings its own Dialog or Sheet, as itself or
    somewhere inside."""
    if isinstance(component, Dialog | Sheet):
        return True
    parts = [*component.children, getattr(component, "footer", None)]
    parts.append(getattr(component, "action", None))
    return any(_overlaid(part) for part in parts if isinstance(part, Component))


def _unlazy(part: Any) -> Any:
    """A lazy part as what it comes to. A question is on the page until it
    is answered, so its parts are built when it is asked."""
    return part.result() if isinstance(part, Lazy) else part


# Pages in a row that may send the session on from their connect without
# one of them being drawn.
MAX_PASSED = 20

# A page function slower than this is doing more than building a tree.
SLOW_PAGE_MS = 20
# A handler that keeps its turn for longer than this has kept a person
# waiting for the page, and is doing work that belongs in a task.
SLOW_HANDLER_MS = 250
# How many open tabs the session keeps on a tab's word while it has no page
# to check them against.
SHOWING_KEPT = 64
# The answers of a field's search whose options count as on offer.
FOUND_KEPT = 4
# Requests in flight per session, of any kind, and files streaming out at once.
MAX_REQUESTS = 32
FILE_SLOTS = 4

"""The session's life over a socket that is not one: grace, the end, replay,
delivery, render failures."""

import asyncio
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from starlette.responses import PlainTextResponse

import millwork as mw
from millwork import ui
from millwork.connection import REPLACED, Connection
from millwork.outbox import OUTBOX_KEEP
from millwork.protocol import Event, Reply
from millwork.session import Session


class State(BaseModel):
    count: int = 0
    boom: bool = False
    not_a_component: bool = False


def make_app(tmp_path: Path, grace: float = 0.05) -> tuple[mw.App, dict[str, Any]]:
    log: dict[str, Any] = {"closed": 0}
    app = mw.App(
        "l",
        state=State,
        public=None,
        bundle_dir=tmp_path,
        session_grace=grace,
        files=mw.Files(tmp_path / "files"),
    )

    @app.page("/")
    def home(s: mw.Session[State]) -> Any:
        if s.state.boom:
            raise RuntimeError("render broke")
        if s.state.not_a_component:
            return "nope"
        return ui.Page(
            ui.Text(str(s.state.count), key="count"),
            ui.Button("+", key="inc", on_click=inc),
            ui.Button("fail", key="fail", on_click=fail),
            ui.Button("ask", key="ask", on_click=ask),
            ui.Button("run", key="run", on_click=run),
        )

    @home.close
    async def closed(s: mw.Session[State]) -> None:
        log["closed"] += 1
        if log.get("close_raises"):
            raise RuntimeError("close hook broke")

    async def inc(s: mw.Session[State], _: Any) -> None:
        s.state.count += 1

    async def fail(s: mw.Session[State], _: Any) -> None:
        raise ValueError("handler broke")

    async def ask(s: mw.Session[State], _: Any) -> None:
        log["answer"] = await s.confirm("Sure?")
        log["after"] = s.closed

    async def run(s: mw.Session[State], _: Any) -> None:
        async def forever() -> None:
            await asyncio.sleep(60)

        log["task"] = s.task(forever, label="forever")

    return app, log


class Wire:
    """A fake socket: what the session sent, decoded, a switch to make sends
    fail, and a way for the tab to go away."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.seqs: list[int] = []
        self.broken = False
        self.closed_with: int | None = None
        self.conn: Connection | None = None
        self._gone: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def send_text(self, text: str) -> None:
        if self.broken:
            raise ConnectionError("gone")
        env = json.loads(text)
        self.seqs.append(env["seq"])
        self.messages.append(env["msg"])

    async def send_bytes(self, data: bytes) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        await self._gone
        return {"type": "websocket.disconnect"}

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code

    def drop(self) -> None:
        """The tab goes away."""
        if not self._gone.done():
            self._gone.set_result(None)

    def types(self) -> list[str]:
        return [m["type"] for m in self.messages]


class SlowWire(Wire):
    """A socket whose writes yield, as a real one does."""

    async def send_text(self, text: str) -> None:
        await asyncio.sleep(0)
        await super().send_text(text)


async def serve(session: Session[Any], wire: Wire, seq: int) -> None:
    """One connection's life, as the websocket endpoint lives it."""
    conn = wire.conn = Connection(wire, "test")
    try:
        session.attached(conn, seq)
        await conn.run()
    finally:
        session.detached(conn)
        conn.close()
        await wire.close(conn.code)


async def attach(session: Session[Any], wire: Wire, seq: int = 0) -> None:
    asyncio.ensure_future(serve(session, wire, seq))
    await flush(session)


async def open_session(app: mw.App, wire: Wire) -> Session[Any]:
    app._begin()
    resolved = app.resolve("/")
    assert resolved is not None
    page, params = resolved
    session: Session[Any] = Session(app, page, params, "/")
    assert app.admit(session)
    asyncio.ensure_future(serve(session, wire, 0))
    assert await session.opened is None
    await flush(session)
    return session


async def flush(session: Session[Any]) -> None:
    """Run what the session has under way, then its coalesced render now instead
    of after the timer, and let the tab hear it."""
    for _ in range(20):
        await asyncio.sleep(0)
    session.flush()
    for _ in range(10):
        await asyncio.sleep(0)


async def click(session: Session[Any], key: str) -> None:
    session.event(Event(node=f"root/{key}", name="click"))
    await flush(session)


async def over(session: Session[Any]) -> None:
    session.dismiss()
    await session.gone


async def test_grace_closes_the_session_once_and_a_reattach_cancels_it(tmp_path: Path) -> None:
    app, log = make_app(tmp_path, grace=0.05)
    wire = Wire()
    session = await open_session(app, wire)
    session.files.add(b"x", name="x.bin")
    assert app.files.session_dir(session.id).is_dir()

    # A tab that goes away starts the grace timer; one that comes back in time cancels it.
    wire.drop()
    await flush(session)
    assert not session.connected and session._grace is not None
    back = Wire()
    await attach(session, back)
    assert session._grace is None and session.connected
    await asyncio.sleep(0.1)  # the grace timer is the thing under test
    assert not session.closed and log["closed"] == 0

    # A connection the session does not have is ignored when it goes; the
    # live one going starts the clock.
    session.detached(Connection(Wire(), "stale"))
    assert session.connected
    back.drop()
    await flush(session)
    await asyncio.sleep(0.1)
    await session.gone
    assert session.closed and log["closed"] == 1
    assert session.id not in app.sessions
    assert not app.files.session_dir(session.id).exists()

    # Ending again is a no-op, and a connection going after the end starts no timer.
    session.dismiss()
    assert back.conn is not None
    session.detached(back.conn)
    assert log["closed"] == 1 and session._grace is None


async def test_the_end_cancels_work_and_the_handler_waiting_on_an_ask(tmp_path: Path) -> None:
    app, log = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)

    await click(session, "run")
    task = log["task"]
    assert task.status == "running"
    await click(session, "ask")
    assert session._asks and any(n.endswith("/ok") for n in session.tree.nodes)  # type: ignore[union-attr]

    log["close_raises"] = True
    await over(session)
    # The hook's failure is logged, not raised, and the session is still over.
    assert session.closed and log["closed"] == 1
    assert task.status == "cancelled"
    # The handler was cancelled at the ask: it never ran on past the end.
    assert "answer" not in log and "after" not in log
    assert session.turn.free and not session.scope.children
    # Nothing renders or runs after the end.
    session.refresh()
    assert not session._render_due
    before = len(wire.messages)
    await click(session, "inc")
    assert len(wire.messages) == before and session.state.count == 0


async def test_replay_window_and_full_mount_outside_it(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)
    assert wire.types() == ["session", "mount"]
    for _ in range(3):
        await click(session, "inc")
    assert wire.types().count("patch") == 3
    last = wire.seqs[-1]

    # Exactly caught up: nothing to replay, and no mount either.
    again = Wire()
    await attach(session, again, last)
    assert again.types() == ["session"]
    # Behind by two patches: those two come back, in order, with their original seqs.
    again = Wire()
    await attach(session, again, last - 2)
    assert again.types() == ["session", "patch", "patch"] and again.seqs[1:] == [last - 1, last]
    # A tab that claims more than was ever sent, or one that has seen nothing,
    # gets the page as it stands, under the number of the last thing said.
    for claimed in (last + 5, 0):
        again = Wire()
        await attach(session, again, claimed)
        assert again.types() == ["session", "mount"] and again.seqs[1] == last
        assert again.messages[1]["nodes"]["root/count"]["props"]["content"] == "3"

    # Once the outbox has forgotten the tab's position, the mount is the only option.
    for _ in range(OUTBOX_KEEP + 2):
        session.toast("x")
    await flush(session)
    first = session.outbox._items[0][0]
    assert first > last
    again = Wire()
    await attach(session, again, first - 1)  # the oldest kept message is the next one
    assert again.types() == ["session"] + ["command"] * OUTBOX_KEEP and again.seqs[1] == first
    again = Wire()
    await attach(session, again, first - 2)  # one message older than kept: a mount
    assert again.types() == ["session", "mount"]
    await over(session)


async def test_a_failing_send_ends_the_connection_and_what_was_said_is_replayed_later(
    tmp_path: Path,
) -> None:
    app, log = make_app(tmp_path, grace=0.05)
    wire = Wire()
    session = await open_session(app, wire)
    last = wire.seqs[-1]
    wire.broken = True
    await click(session, "inc")
    # The socket is treated as gone: no connection, grace running, the message kept for replay.
    assert not session.connected and session._grace is not None
    assert len(wire.messages) == 2 and session.outbox.seq == last + 1
    assert not session.closed
    fresh = Wire()
    await attach(session, fresh, last)
    assert session._grace is None
    assert fresh.types() == ["session", "patch"]
    assert fresh.messages[1]["ops"] == [
        {"op": "set", "id": "root/count", "props": {"content": "1"}}
    ]
    # With no tab coming back, the grace ends the session.
    fresh.broken = True
    await click(session, "inc")
    await asyncio.sleep(0.1)  # the grace timer is the thing under test
    await session.gone
    assert session.closed and log["closed"] == 1 and session.id not in app.sessions


async def test_a_second_connection_closes_the_first_socket(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)
    first, second = Wire(), Wire()
    session = await open_session(app, first)
    await attach(session, second)
    assert first.closed_with == REPLACED and second.closed_with is None
    await click(session, "inc")
    # The superseded socket receives nothing more; the new one gets the patch.
    assert len(first.messages) == 2 and second.types() == ["session", "mount", "patch"]
    await over(session)


async def test_a_press_is_drawn_at_once_and_the_next_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet = 0.2
    monkeypatch.setattr(sys.modules[Session.__module__], "RENDER_COALESCE_SECONDS", quiet)
    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)

    def count_shown() -> str:
        return session.tree.nodes["root/count"].props["content"]

    # Nothing was drawn for a while: a click is answered in the loop's next
    # turns, with no timer to wait out.
    await asyncio.sleep(quiet * 1.25)
    session.event(Event(node="root/inc", name="click"))
    await turns()
    assert wire.types().count("patch") == 1 and count_shown() == "1"

    # One more right behind it waits for the rest of that time.
    session.event(Event(node="root/inc", name="click"))
    await turns()
    assert wire.types().count("patch") == 1 and session._render_due
    await asyncio.sleep(quiet * 1.25)
    assert wire.types().count("patch") == 2 and count_shown() == "2"
    await over(session)


class Draft(BaseModel):
    text: str = ""
    posted: list[str] = []
    first: int = 0
    second: int = 0
    ticked: bool = False
    slow: float = 0.0


def draft_app(tmp_path: Path, drawn: list[Any]) -> mw.App:
    """A field and a button to post it with, two numbers that belong
    together, and a second page to leave for. ``drawn`` gets what the first
    page was drawn from, and when."""
    app = mw.App("d", state=Draft, public=None, bundle_dir=tmp_path)

    def typed(s: mw.Session[Draft], value: str) -> None:
        s.state.text = value

    def post(s: mw.Session[Draft], _: Any) -> None:
        s.state.posted.append(s.state.text)
        s.state.text = ""

    def tick(s: mw.Session[Draft], value: bool) -> None:
        s.state.ticked = value

    def more(s: mw.Session[Draft], _: Any) -> None:
        s.state.first += 1
        s.state.second += 1

    async def both(s: mw.Session[Draft], _: Any) -> None:
        # In the middle of a change while it waits, with a drawing asked
        # for before the wait.
        s.state.first += 1
        s.refresh()
        await asyncio.sleep(0.12)
        s.state.second += 1

    def leave(s: mw.Session[Draft], _: Any) -> None:
        # What the page shows is gone, and so is the page.
        s.state.first = -1
        s.navigate("/list")

    def try_the_door(s: mw.Session[Draft], _: Any) -> None:
        # The page asked for does not come, and this one stays.
        s.state.first += 1
        s.state.second += 1
        s.navigate("/closed")

    async def leave_when_sure(s: mw.Session[Draft], _: Any) -> None:
        if await s.confirm("Sure?"):
            await asyncio.sleep(0.005)
            s.state.first = -1
            s.navigate("/list")

    @app.page("/")
    def home(s: mw.Session[Draft]) -> Any:
        began = time.perf_counter()
        if s.state.slow:
            time.sleep(s.state.slow)
        drawn.append((s.state.first, s.state.second, began, time.perf_counter()))
        if s.state.first < 0:
            raise RuntimeError("nothing to show")
        return ui.Page(
            ui.Input(value=s.state.text, on_change=typed, key="box"),
            ui.Button("post", key="post", on_click=post),
            ui.Checkbox(checked=s.state.ticked, on_change=tick, key="tick"),
            ui.Text("ticked" if s.state.ticked else "not ticked", key="ticked"),
            ui.Button("more", key="more", on_click=more),
            ui.Button("both", key="both", on_click=both),
            ui.Button("leave", key="leave", on_click=leave),
            ui.Button("leave when sure", key="sure", on_click=leave_when_sure),
            ui.Button("try the door", key="door", on_click=try_the_door),
            ui.Text(f"{s.state.first} {s.state.second}", key="numbers"),
        )

    @app.page("/list")
    def listing(s: mw.Session[Draft]) -> Any:
        return ui.Page(ui.Text("the list", key="list"))

    @app.page("/closed")
    def closed(s: mw.Session[Draft]) -> Any:
        return ui.Page(ui.Text("closed", key="closed"))

    @closed.connect
    async def no_way_in(s: mw.Session[Draft]) -> None:
        raise RuntimeError("the door is shut")

    return app


async def turns() -> None:
    for _ in range(30):
        await asyncio.sleep(0)


async def test_a_press_right_behind_typing_is_answered_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[Session.__module__], "RENDER_COALESCE_SECONDS", 0.2)
    wire = Wire()
    session = await open_session(draft_app(tmp_path, []), wire)

    def told() -> list[str]:
        return [
            op["props"]["value"]
            for m in wire.messages
            if m["type"] == "patch"
            for op in m["ops"]
            if op.get("id") == "root/box" and "value" in op.get("props", {})
        ]

    # The tab sends what was typed right before the press. The typing does
    # not take the drawing the press is waiting for: the field is told what
    # was typed and then that it is empty, with no timer waited out.
    session.event(Event(node="root/box", name="change", payload="hello"))
    session.event(Event(node="root/post", name="click"))
    await turns()
    assert told() == ["hello", ""] and session.state.posted == ["hello"]
    await over(session)


async def test_of_presses_in_line_each_goes_by_what_the_one_before_it_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[Session.__module__], "RENDER_COALESCE_SECONDS", 0.2)
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    # What a press did may have taken away what the next one asks for, so the
    # page is drawn in between. The last drawing waits its time.
    for _ in range(3):
        session.event(Event(node="root/more", name="click"))
    await turns()
    assert [d[:2] for d in drawn] == [(0, 0), (1, 1), (2, 2)]
    await asyncio.sleep(0.3)
    assert [d[:2] for d in drawn] == [(0, 0), (1, 1), (2, 2), (3, 3)]
    await over(session)


class Desk(BaseModel):
    rows: list[str] = ["a", "b", "c"]
    done: list[str] = []
    busy: bool = False
    text: str = ""


def desk_app(tmp_path: Path) -> mw.App:
    """Buttons whose handlers take a moment and then take away what was
    pressed, each in its own way."""
    app = mw.App("desk", state=Desk, public=None, bundle_dir=tmp_path)

    async def work(s: mw.Session[Desk], what: str) -> None:
        await asyncio.sleep(0.01)
        s.state.done.append(what)

    async def once(s: mw.Session[Desk], _: Any) -> None:
        await work(s, "once")
        s.state.busy = True

    async def with_a_task(s: mw.Session[Desk], _: Any) -> None:
        s.state.busy = True
        await s.task(asyncio.sleep, 0.01)
        s.state.done.append("task")

    async def create(s: mw.Session[Desk], _: Any) -> None:
        await work(s, "created")
        s.navigate("/made")

    async def sure(s: mw.Session[Desk], _: Any) -> None:
        if await s.confirm("Sure?"):
            await work(s, "sure")

    async def act(s: mw.Session[Desk], action: ui.RowAction) -> None:
        await work(s, action.key)
        s.state.rows.remove(action.key)

    async def save(s: mw.Session[Desk], _: Any) -> None:
        await work(s, "saved")

    async def count(s: mw.Session[Desk], _: Any) -> None:
        await work(s, "+1")

    def drop(at: int) -> Any:
        async def dropped(s: mw.Session[Desk], _: Any) -> None:
            await work(s, s.state.rows[at])
            s.state.rows.pop(at)

        return dropped

    @app.page("/")
    def home(s: mw.Session[Desk]) -> Any:
        busy = s.state.busy
        return ui.Page(
            ui.Button("once", key="off", disabled=busy, on_click=once),
            ui.Button("once", key="gone", on_click=once) if not busy else None,
            ui.Button("once", key="hidden", hidden=busy, on_click=once),
            ui.Button("task", key="loading", loading=busy, on_click=with_a_task),
            ui.Button("create", key="create", on_click=create),
            ui.Button("sure", key="sure", on_click=sure),
            ui.Button("sure", key="confirm", confirm="Sure?", on_click=sure),
            ui.Button("+1", key="count", on_click=count),
            *(ui.Button(r, key=f"row-{r}", on_click=drop(i)) for i, r in enumerate(s.state.rows)),
            ui.Table(
                rows=[{"id": r, "name": r} for r in s.state.rows],
                key="table",
                row_actions=[ui.MenuItem(id="remove", label="Remove")],
                on_action=act,
            ),
            ui.Form(Draft, key="form", disabled=busy, on_submit=save),
            ui.Input(
                value=s.state.text, key="text", on_change=lambda s, v: setattr(s.state, "text", v)
            )
            if not busy
            else None,
        )

    @app.page("/made")
    def made(s: mw.Session[Desk]) -> Any:
        return ui.Page(ui.Text("made", key="made"))

    return app


def pressed(key: str, name: str = "click", payload: Any = None) -> Event:
    return Event(node=f"root/{key}", name=name, payload=payload)


async def until(session: Session[Any], came: Callable[[], bool]) -> None:
    """Wait for something the session's handlers do, then draw it."""
    async with asyncio.timeout(5):
        while not came():  # noqa: ASYNC110
            await asyncio.sleep(0.005)
    await flush(session)


async def idle(session: Session[Any]) -> None:
    """Wait for every handler that was started to be done."""
    await until(session, lambda: not session.inflight)


@pytest.mark.parametrize(
    ("first", "done"),
    [
        (pressed("off"), ["once"]),
        (pressed("gone"), ["once"]),
        (pressed("hidden"), ["once"]),
        (pressed("loading"), ["task"]),
        (pressed("create"), ["created"]),
        (pressed("row-a"), ["a"]),
        (pressed("table", "action", ["remove", "a"]), ["a"]),
        # Nothing took this one away, so both presses count.
        (pressed("count"), ["+1", "+1"]),
    ],
)
async def test_the_second_press_of_a_double_click_finds_what_the_first_one_left(
    tmp_path: Path, first: Event, done: list[str]
) -> None:
    session = await open_session(desk_app(tmp_path), Wire())
    deaf: list[str] = []
    session.on_unheard = lambda event, why: deaf.append(event.node)
    # Both came in before the handler of the first was done.
    session.event(first)
    session.event(first)
    await idle(session)
    assert session.state.done == done
    assert deaf == [first.node] * (2 - len(done))
    await over(session)


class Order(BaseModel):
    name: str = ""
    lines: list[str] = []
    paid: int = 0
    saved: list[str] = []


def order_app(tmp_path: Path) -> mw.App:
    """A page without a key on it. What stands under the lines, the notice
    and the warning has another id each time one of them comes or goes."""
    app = mw.App("order", state=Order, public=None, bundle_dir=tmp_path)

    def name(s: mw.Session[Order], text: str) -> None:
        s.state.name = text

    async def line(s: mw.Session[Order], text: str | None) -> None:
        await asyncio.sleep(0.01)
        s.state.lines.append(text or "a line")

    async def pay(s: mw.Session[Order], _: Any) -> None:
        await asyncio.sleep(0.01)
        s.state.paid += 1

    async def export(s: mw.Session[Order], _: Any) -> None:
        await asyncio.sleep(0.01)
        s.navigate("/export.csv")

    def save(s: mw.Session[Order], _: Any) -> None:
        s.state.saved.append(s.state.name)

    @app.page("/")
    def home(s: mw.Session[Order]) -> Any:
        return ui.Page(
            ui.Input(value=s.state.name, on_change=name),
            ui.Alert("Give it a name", tone="warning") if not s.state.name else None,
            *([ui.Alert("Paid")] if s.state.paid else []),
            *(ui.Text(text) for text in s.state.lines),
            ui.Button("Add a line", on_click=line),
            ui.Button("Pay", on_click=pay, disabled=s.state.paid > 0),
            ui.Button("Save", on_click=save),
            ui.Button("Export", on_click=export),
            ui.Input(placeholder="A line", clear_on_submit=True, on_submit=line),
        )

    @app.page("/next")
    def following(s: mw.Session[Order]) -> Any:
        return ui.Page(ui.Text("next"))

    async def exported(request: Any) -> PlainTextResponse:
        return PlainTextResponse("a,b")

    app.route("/export.csv", exported)
    return app


def at(session: Session[Any], **props: Any) -> str:
    """The id of the one component that has these props now."""
    [found] = [n.id for n in session.tree.nodes.values() if props.items() <= n.props.items()]
    return found


async def test_a_press_finds_its_button_where_it_has_moved_to(tmp_path: Path) -> None:
    session = await open_session(order_app(tmp_path), Wire())

    async def send(*events: Event) -> None:
        for event in events:
            session.event(event)
        await idle(session)

    # The button is a place further down for the second press.
    add = Event(node=at(session, label="Add a line"), name="click")
    await send(add, add)
    assert session.state.lines == ["a line", "a line"]
    # So is a field that takes one text after another.
    field = at(session, placeholder="A line")
    await send(
        Event(node=field, name="submit", payload="one"),
        Event(node=field, name="submit", payload="two"),
    )
    assert session.state.lines[2:] == ["one", "two"]
    # One that has moved and is disabled is no more to be pressed than one
    # that stayed where it was.
    pay = Event(node=at(session, label="Pay"), name="click")
    save = Event(node=at(session, label="Save"), name="click")
    await send(pay, pay, save)
    assert session.state.paid == 1 and len(session.state.saved) == 1
    await over(session)


async def test_a_press_is_heard_before_the_person_goes_on_by_a_link(tmp_path: Path) -> None:
    session = await open_session(order_app(tmp_path), Wire())
    # The page is left by the person, who had pressed Save before that.
    session.event(Event(node=at(session, label="Add a line"), name="click"))
    session.event(Event(node=at(session, label="Save"), name="click"))
    session.navigate("/next")
    await until(session, lambda: session.path == "/next")
    assert session.state.saved == [""]
    await over(session)


async def test_a_press_is_heard_behind_one_that_fetches_a_file(tmp_path: Path) -> None:
    session = await open_session(order_app(tmp_path), Wire())
    # A route of the app's is no page, so the session stays where it is.
    session.event(Event(node=at(session, label="Export"), name="click"))
    session.event(Event(node=at(session, label="Save"), name="click"))
    await idle(session)
    assert session.path == "/" and session.state.saved == [""]
    await over(session)


@pytest.mark.parametrize("key", ["sure", "confirm"])
async def test_a_double_click_asks_its_question_once(tmp_path: Path, key: str) -> None:
    session = await open_session(desk_app(tmp_path), Wire())
    session.event(pressed(key))
    session.event(pressed(key))
    await flush(session)
    assert len(session._asks) == 1
    # Another button is heard while the question is open, and this one is
    # heard again once it is answered.
    session.event(pressed("count"))
    await until(session, lambda: session.state.done == ["+1"])
    for ask in list(session._asks.values()):
        ask.future.set_result(None)
    await idle(session)
    session.event(pressed(key))
    await flush(session)
    assert len(session._asks) == 1
    await over(session)


async def test_a_submit_that_came_too_late_can_be_sent_again(tmp_path: Path) -> None:
    wire = Wire()
    session = await open_session(desk_app(tmp_path), wire)
    session.event(pressed("off"))
    late = pressed("form", "submit", {"text": "a"}).model_copy(update={"tag": "7"})
    session.event(late)
    await idle(session)
    # The form was disabled in front of it. It waits for no answer any more.
    assert session.state.done == ["once"]
    told = [m["args"] for m in wire.messages if m.get("name") == "heard"]
    assert told[0] == {
        "node": "root/form",
        "tag": "7",
        "through": True,
        "taken": False,
        "left": False,
    }
    await over(session)


async def test_a_value_that_waited_is_kept_whatever_the_page_has_become(tmp_path: Path) -> None:
    session = await open_session(desk_app(tmp_path), Wire())
    session.event(pressed("off"))
    session.event(pressed("text", "change", "typed"))
    await idle(session)
    # The field is gone by now. What was typed in it was typed.
    assert "root/text" not in session.tree.nodes and session.state.text == "typed"
    await over(session)


async def test_what_changed_beside_the_session_is_for_the_handler_to_find(
    tmp_path: Path,
) -> None:
    session = await open_session(desk_app(tmp_path), Wire())
    # Someone else did it a moment ago, and this page is not drawn yet. The
    # handler can say so, where a press that is dropped says nothing.
    session.state.busy = True
    session.refresh()
    session.event(pressed("off"))
    await idle(session)
    assert session.state.done == ["once"]
    await over(session)


async def test_a_choice_is_answered_at_once_like_a_press(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[Session.__module__], "RENDER_COALESCE_SECONDS", 0.2)
    wire = Wire()
    session = await open_session(draft_app(tmp_path, []), wire)
    # A box that is ticked reports a change as a text field does, and the
    # person is waiting for what it does to the page.
    session.event(Event(node="root/tick", name="change", payload=True))
    await turns()
    assert session.tree.nodes["root/ticked"].props["content"] == "ticked"
    await over(session)


async def test_a_drawing_that_was_waiting_does_not_follow_a_press_too_soon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[Session.__module__], "RENDER_COALESCE_SECONDS", 0.2)
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    # A drawing is asked for and waits its time. A press draws the page
    # meanwhile, and the next change waits its whole time from there: the
    # timer of the first is gone with the drawing that was made for it.
    session.state.second = 5
    session.refresh()
    await asyncio.sleep(0.04)
    session.event(Event(node="root/more", name="click"))
    await turns()
    session.state.second = 9
    session.refresh()
    await asyncio.sleep(0.35)
    assert [d[:2] for d in drawn] == [(0, 0), (1, 6), (1, 9)]
    assert drawn[2][2] - drawn[1][3] >= 0.19
    await over(session)


async def test_a_press_brings_forward_a_drawing_that_was_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[Session.__module__], "RENDER_COALESCE_SECONDS", 0.2)
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    # Something beside the person asked for a drawing, which waits its
    # time. A press does not wait with it.
    session.state.second = 5
    session.refresh()
    await turns()
    assert [d[:2] for d in drawn] == [(0, 0)]
    session.event(Event(node="root/more", name="click"))
    await turns()
    assert [d[:2] for d in drawn] == [(0, 0), (1, 6)]
    await over(session)


async def test_a_page_is_not_drawn_in_the_middle_of_a_handler(tmp_path: Path) -> None:
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    # The drawing the handler asks for comes due while it waits with its
    # turn held. It is made when the handler is done, from both numbers.
    session.event(Event(node="root/both", name="click"))
    await asyncio.sleep(0.3)
    assert [d[:2] for d in drawn] == [(0, 0), (1, 1)]
    assert session.tree.nodes["root/numbers"].props["content"] == "1 1"
    await over(session)


async def test_the_time_between_two_drawings_counts_from_the_end_of_the_first(
    tmp_path: Path,
) -> None:
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    # A page that takes long to draw leaves the loop to others for as long
    # as a quick one does.
    session.state.slow = 0.04
    session.event(Event(node="root/more", name="click"))
    await turns()
    session.event(Event(node="root/more", name="click"))
    await asyncio.sleep(0.2)
    assert [d[:2] for d in drawn] == [(0, 0), (1, 1), (2, 2)]
    # Well under the 50 ms, for a clock that goes in steps of 16 ms. A
    # distance counted from the start of the first would be 10 ms.
    ended, began = drawn[1][3], drawn[2][2]
    assert began - ended >= 0.03
    await over(session)


async def test_a_page_that_a_handler_leaves_is_not_drawn_again(tmp_path: Path) -> None:
    # The handler left state the page has no way to show, and asked for
    # another page. Straight away, and after a question and some work.
    for key in ("leave", "sure"):
        drawn: list[Any] = []
        wire = Wire()
        session = await open_session(draft_app(tmp_path, drawn), wire)
        session.event(Event(node=f"root/{key}", name="click"))
        if key == "sure":
            await turns()
            ok = next(n for n in session.tree.nodes if n.endswith("/ok"))
            session.event(Event(node=ok, name="click"))
        await asyncio.sleep(0.15)
        assert session.path == "/list" and "root/list" in session.tree.nodes
        assert all(first >= 0 for first, *_ in drawn)
        assert "error" not in wire.types()
        await over(session)


async def test_what_a_handler_changed_is_drawn_when_the_page_it_asked_for_does_not_come(
    tmp_path: Path,
) -> None:
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    session.event(Event(node="root/door", name="click"))
    await asyncio.sleep(0.2)
    assert session.path == "/" and "root/numbers" in session.tree.nodes
    assert session.tree.nodes["root/numbers"].props["content"] == "1 1"
    assert not session._render_due
    await over(session)


async def test_a_page_is_not_drawn_once_another_is_asked_for(tmp_path: Path) -> None:
    drawn: list[Any] = []
    wire = Wire()
    session = await open_session(draft_app(tmp_path, drawn), wire)
    # Before the session's life has taken a step towards the other page.
    session.state.first = -1
    session.navigate("/list")
    session.refresh()
    session.flush()
    assert [d[:2] for d in drawn] == [(0, 0)] and "error" not in wire.types()
    await asyncio.sleep(0.05)
    assert session.path == "/list"
    await over(session)


async def test_render_coalesces_and_failures_become_errors_not_crashes(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)

    # Many refreshes in one tick are one patch; a refresh with nothing changed is none.
    session.state.count = 5
    for _ in range(10):
        session.refresh()
    assert session._render_due
    await flush(session)
    assert wire.types().count("patch") == 1
    session.refresh()
    await flush(session)
    assert wire.types().count("patch") == 1

    # A handler that raises: a toast, and nothing else.
    await click(session, "fail")
    assert wire.messages[-1] == {
        "type": "command",
        "name": "toast",
        "args": {"message": "Something went wrong.", "tone": "destructive", "title": None},
    }

    # A page that raises keeps the last tree and tells the tab, without a fatal error.
    kept = session.tree
    session.state.boom = True
    session.refresh()
    await flush(session)
    assert wire.messages[-1] == {
        "type": "error",
        "message": "The page failed to render.",
        "fatal": False,
    }
    assert session.tree is kept
    # Events still reach that tree, and the page recovers once it renders again.
    session.state.boom = False
    await click(session, "inc")
    assert wire.messages[-1]["type"] == "patch"
    assert session.tree.nodes["root/count"].props["content"] == "6"  # type: ignore[union-attr]
    # A page that returns something other than a component is the same failure.
    session.state.not_a_component = True
    session.refresh()
    await flush(session)
    assert wire.messages[-1]["type"] == "error"
    await over(session)


async def test_a_failed_navigate_leaves_the_session_on_its_page(tmp_path: Path) -> None:
    from millwork.auth import NotFound

    app, _ = make_app(tmp_path)

    @app.page("/bad")
    def bad(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("never", key="t"))

    @bad.connect
    async def load(s: mw.Session[State]) -> None:
        raise RuntimeError("db down")

    @app.page("/gone")
    def gone(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("never", key="t"))

    @gone.connect
    async def missing(s: mw.Session[State]) -> None:
        raise NotFound("No such thing.")

    wire = Wire()
    session = await open_session(app, wire)
    await click(session, "inc")
    tree = session.tree
    await session.navigate_to("/bad")
    await flush(session)
    assert wire.messages[-1]["args"] == {"path": "/"}
    assert wire.messages[-2] == {
        "type": "error",
        "message": "The page failed to start.",
        "fatal": False,
    }
    # Page, path, state and tree are what they were; the next click still works.
    assert session.path == "/" and session.state.count == 1 and session.tree is tree
    await click(session, "inc")
    assert wire.messages[-1]["ops"] == [
        {"op": "set", "id": "root/count", "props": {"content": "2"}}
    ]
    # NotFound from connect is not a failure: the session moves to the not-found
    # page under the path it asked for, with the message.
    await session.navigate_to("/gone")
    await flush(session)
    assert session.path == "/gone" and session.page is app.error_pages["not_found"]
    assert session.params == {"path": "/gone", "message": "No such thing."}
    assert wire.messages[-2]["args"] == {"path": "/gone", "title": "Page not found"}
    assert "No such thing." in [
        n["props"].get("content") for n in wire.messages[-1]["nodes"].values()
    ]
    await over(session)


async def test_seqs_only_grow_and_what_is_for_one_tab_does_not_count(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)
    for _ in range(3):
        await click(session, "inc")
    session.toast("a")
    session.command("clipboard", text="b")
    await flush(session)
    numbered = [s for s, m in zip(wire.seqs, wire.messages, strict=True) if m["type"] != "session"]
    assert numbered == sorted(numbered) and len(set(numbered)) == len(numbered)
    assert numbered[-1] == session.outbox.seq
    # The session info on a new connection repeats the current seq rather
    # than consuming one, and a reply for one tab has no number at all.
    again = Wire()
    await attach(session, again, session.outbox.seq)
    assert again.seqs == [session.outbox.seq]
    assert again.conn is not None and again.conn.say(Reply(request="r", payload=1))
    await flush(session)
    assert again.seqs == [session.outbox.seq, 0]
    await over(session)


async def test_a_message_during_a_replay_is_delivered_once_and_in_order(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)
    for _ in range(3):
        await click(session, "inc")
    behind = wire.seqs[-3]  # the tab missed the last two patches
    again = SlowWire()
    asyncio.ensure_future(serve(session, again, behind))
    await asyncio.sleep(0)
    await asyncio.sleep(0)  # the session info is being written
    session.toast("mid")  # lands while the replay is in flight
    await flush(session)
    numbered = again.seqs[1:]
    assert numbered == sorted(numbered) and len(set(numbered)) == len(numbered)
    assert again.types() == ["session", "patch", "patch", "command"]
    assert session.connected
    # A socket that dies during the replay leaves the session with no
    # connection, as any socket that dies does.
    dead = SlowWire()
    dead.broken = True
    await attach(session, dead, behind)
    assert not session.connected and session._grace is not None
    good = Wire()
    await attach(session, good, behind)
    assert session.connected and good.types()[0] == "session"
    await over(session)


async def test_navigate_renders_nothing_before_the_new_page_is_connected(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)

    @app.page("/slow")
    def slow(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("ready" if s.state.count else "not connected", key="t"))

    @slow.connect
    async def load(s: mw.Session[State]) -> None:
        await asyncio.sleep(0.1)  # longer than the render coalesce window
        s.state.count = 1

    wire = Wire()
    session = await open_session(app, wire)
    before = len(wire.messages)
    session.refresh()  # a render falls due while the connect runs
    await session.navigate_to("/slow")
    await flush(session)
    new = wire.messages[before:]
    assert [m["type"] for m in new] == ["command", "mount"]
    assert new[0]["name"] == "navigate"
    assert new[1]["nodes"]["root/t"]["props"]["content"] == "ready"
    await over(session)


async def test_a_page_is_not_drawn_while_its_connect_waits_on_a_task(tmp_path: Path) -> None:
    app, _ = make_app(tmp_path)
    drawn: list[bool] = []

    @app.page("/loads")
    def loads(s: mw.Session[State]) -> ui.Component:
        drawn.append(bool(s.state.count))
        return ui.Page(ui.Text("loaded", key="t"))

    async def fetch() -> int:
        await asyncio.sleep(0.1)  # longer than the render coalesce window
        return 7

    @loads.connect
    async def load(s: mw.Session[State]) -> None:
        # Waiting on a task lends a handler's turn. A connect hook has none
        # to lend, so nothing is drawn until it has returned.
        s.state.count = await s.task(fetch, label="fetch")

    wire = Wire()
    session = await open_session(app, wire)
    await session.navigate_to("/loads")
    await flush(session)
    assert drawn == [True] and session.state.count == 7
    await over(session)


async def test_a_reply_does_not_wait_behind_a_backlog(tmp_path: Path) -> None:
    """A request answered while a new socket is still being caught up is not
    held back by what is being replayed, and is not lost."""
    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)
    for _ in range(3):
        await click(session, "inc")
    last = session.outbox.seq
    again = SlowWire()
    asyncio.ensure_future(serve(session, again, last - 2))
    await asyncio.sleep(0)
    assert again.conn is not None and again.conn.say(Reply(request="r", payload=1))
    await flush(session)
    assert again.types() == ["session", "reply", "patch", "patch"]
    assert again.seqs == [last, 0, last - 1, last]
    await over(session)


async def test_a_request_cancelled_as_it_arrives_is_forgotten(tmp_path: Path) -> None:
    from millwork.protocol import Request

    app, _ = make_app(tmp_path)
    wire = Wire()
    session = await open_session(app, wire)
    assert wire.conn is not None
    # Both in one read: the request is cancelled before it has run a line,
    # so nothing in it could have taken it off the session's books.
    session.request(wire.conn, Request(node="root/inc", name="search", request="r1"), None)
    session.cancel("r1")
    await flush(session)
    assert session._requests == {} and session._queries == {}
    assert wire.messages[-1] == {
        "type": "reply",
        "request": "r1",
        "payload": None,
        "error": "cancelled",
    }
    await over(session)


async def test_a_page_closes_before_the_next_connects_and_only_once(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    class Project(BaseModel):
        item: str = ""

    calls: list[str] = []
    app = mw.App("order", state=Project, public=None, bundle_dir=tmp_path)

    @app.page("/p/{n:int}")
    def project(s: mw.Session[Project]) -> ui.Component:
        return ui.Page(ui.Text(f"project {s.state.item}", key="t"))

    @project.connect
    def load(s: mw.Session[Project], n: int) -> None:
        s.state.item = f"#{n}"
        calls.append(f"load {n}")

    @project.close
    def release(s: mw.Session[Project]) -> None:
        calls.append(f"release {s.state.item}")

    @app.page("/bad")
    def bad(s: mw.Session[Project]) -> ui.Component:
        return ui.Page(ui.Text("never", key="t"))

    @bad.connect
    def broken(s: mw.Session[Project], **_: Any) -> None:
        raise RuntimeError("db down")

    # The same page with other parameters: closed with the old state, then connected.
    async with TestApp(app, strict=False).open("/p/1") as page:
        await page.navigate("/p/2")
        assert page.find("t").props["content"] == "project #2"
        assert calls == ["load 1", "release #1", "load 2"]
        # A page that fails to start: the one left has closed and is not closed again.
        await page.navigate("/bad")
        assert page.session.path == "/p/2" and page.failures[-1][0] == "the connect hook of /bad"
        assert calls == ["load 1", "release #1", "load 2", "release #2"]
        # A navigate after the end does nothing.
        page.session.dismiss()
        await page.session.gone
        await page.session.navigate_to("/p/3")
    assert calls == ["load 1", "release #1", "load 2", "release #2"]


async def test_a_tab_that_comes_back_to_a_failure_page_tries_the_page_again() -> None:
    class Flaky(BaseModel):
        pass

    wrong = {"now": "the first thing"}
    app = mw.App("flaky", state=Flaky, public=None, components=None, debug=True)

    @app.page("/")
    def flaky(s: mw.Session[Flaky]) -> ui.Component:
        if wrong["now"]:
            raise RuntimeError(wrong["now"])
        return ui.Page(ui.Text("fine", key="fine"))

    def said(wire: Wire) -> str:
        return json.dumps(wire.messages)

    first = Wire()
    session = await open_session(app, first)
    assert "Something went wrong" in said(first) and "the first thing" in said(first)

    # A reload while it still fails: the failure page as it stands, then the
    # page function again, and what it raised this time is what the page says.
    wrong["now"] = "the second thing"
    second = Wire()
    await attach(session, second)
    assert second.types().count("mount") == 1
    assert second.types()[-2:] == ["error", "patch"]
    assert "the second thing" in said(second) and not session.over

    # A reload once it works: the page.
    wrong["now"] = ""
    third = Wire()
    await attach(session, third)
    assert third.types().count("mount") == 2
    assert third.messages[-1]["type"] == "mount" and "fine" in json.dumps(third.messages[-1])
    session.dismiss()


async def test_a_session_without_a_tab_draws_nothing_until_the_tab_is_back() -> None:
    class Nothing(BaseModel):
        pass

    news = mw.Signal()
    said = {"n": 0}
    drawn: list[bool] = []
    app = mw.App("away", state=Nothing, public=None, components=None)

    @app.page("/")
    def home(s: mw.Session[Nothing]) -> ui.Component:
        drawn.append(s.connected)
        return ui.Page(ui.Text(f"said {said['n']}", key="said"))

    @home.connect
    def follow(s: mw.Session[Nothing]) -> None:
        s.follow(news)

    async def tell(session: Session[Any]) -> None:
        said["n"] += 1
        news.fire()
        await flush(session)

    first = Wire()
    session = await open_session(app, first)
    await tell(session)
    assert drawn == [True, True] and first.types()[-1] == "patch"

    # The tab goes. Whatever fires now is drawn for nobody, so it is not drawn.
    seen = first.seqs[-1]
    first.drop()
    await flush(session)
    assert not session.connected
    for _ in range(5):
        await tell(session)
    assert drawn == [True, True]

    # The tab is back where it left off: one drawing, one patch, the page as
    # it is now.
    second = Wire()
    await attach(session, second, seen)
    assert drawn == [True, True, True]
    assert second.types() == ["session", "patch"]
    assert "said 6" in json.dumps(second.messages[-1])

    # A tab that comes back with nothing, as after a reload, is given the
    # page as it was last drawn and then what changed.
    second.drop()
    await flush(session)
    await tell(session)
    third = Wire()
    await attach(session, third)
    assert third.types() == ["session", "mount", "patch"]
    assert "said 7" in json.dumps(third.messages[-1])
    assert all(drawn)
    session.dismiss()


async def test_what_was_typed_before_the_tab_went_is_cleared_when_it_is_back(
    tmp_path: Path,
) -> None:
    first = Wire()
    session = await open_session(draft_app(tmp_path, []), first)
    seen = first.seqs[-1]
    first.drop()
    await flush(session)
    assert not session.connected

    # What the tab sent right before it went: the typing, and the press
    # that posts it and empties the field. The field is told both values,
    # so the tab that still shows the text has it taken out.
    session.event(Event(node="root/box", name="change", payload="hello"))
    session.event(Event(node="root/post", name="click"))
    await turns()
    await flush(session)
    assert session.state.posted == ["hello"]
    second = Wire()
    await attach(session, second, seen)
    told = [
        op["props"]["value"]
        for m in second.messages
        if m["type"] == "patch"
        for op in m["ops"]
        if op.get("id") == "root/box" and "value" in op.get("props", {})
    ]
    assert told == ["hello", ""]
    await over(session)


async def test_a_page_that_sends_the_session_on_from_its_connect_is_not_drawn(
    tmp_path: Path,
) -> None:
    from millwork.testing import TestApp

    app = mw.App("l", state=State, public=None, bundle_dir=tmp_path)
    seen: list[str] = []

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Button("go", key="go", on_click=lambda s, _: s.navigate("/tab")))

    @app.page("/tab")
    def tab(s: mw.Session[State]) -> ui.Component:
        seen.append("drawn /tab")
        return ui.Page(ui.Text("the tab itself"))

    @tab.connect
    def to_its_first_part(s: mw.Session[State]) -> None:
        seen.append("connect /tab")
        s.navigate(["/tab/first", "/gone", "/file"][s.state.count])

    async def file(request: Any) -> Any:
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("a file")

    app.route("/file", file)

    @tab.close
    def left(s: mw.Session[State]) -> None:
        seen.append("close /tab")

    @app.page("/tab/first")
    def first(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("the first part"))

    @app.page("/gone")
    def gone(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("never"))

    @gone.connect
    def fails(s: mw.Session[State]) -> None:
        raise RuntimeError("no such part")

    def navigations(page: Any) -> list[tuple[str, bool]]:
        told = [c.args for c in page.commands if c.name == "navigate"]
        return [(a["path"], bool(a.get("replace"))) for a in told]

    # A tab opened at the page's own address lands on where the hook sent
    # it, which takes the address's place in the tab's history.
    async with TestApp(app).open("/tab") as page:
        await page.settle()
        assert page.session.path == "/tab/first" and "the first part" in page.text()
        assert seen == ["connect /tab", "close /tab"]
        assert navigations(page) == [("/tab/first", True)]

    # From a page of the session, the tab is told of the page it lands on
    # and not of the one in between.
    del seen[:]
    async with TestApp(app).open("/") as page:
        await page.click("go")
        assert page.session.path == "/tab/first"
        assert seen == ["connect /tab", "close /tab"]
        assert navigations(page) == [("/tab/first", False)]

    # Where it is sent does not come: the page that sent it is the page the
    # session has, and is drawn after all.
    del seen[:]
    async with TestApp(app, strict=False).open("/", state=State(count=1)) as page:
        await page.click("go")
        await page.settle()
        assert page.session.path == "/tab" and "the tab itself" in page.text()
        assert seen == ["connect /tab", "close /tab", "drawn /tab"]
        assert navigations(page) == [("/tab", False)]

    # Where it is sent is no page but a route of the app, which the tab
    # asks for itself: the session stays, and its page is drawn.
    del seen[:]
    async with TestApp(app).open("/", state=State(count=2)) as page:
        await page.click("go")
        await page.settle()
        assert page.session.path == "/tab" and "the tab itself" in page.text()
        assert [c.args["path"] for c in page.commands if c.name == "load"] == ["/file"]
        assert navigations(page) == [("/tab", False)]


async def test_pages_that_send_the_session_on_to_one_another_come_to_rest(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from millwork.testing import TestApp

    app = mw.App("l", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/a")
    def a(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("a"))

    @app.page("/b")
    def b(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("b"))

    @a.connect
    def to_b(s: mw.Session[State]) -> None:
        s.state.count += 1
        s.navigate("/b")

    @b.connect
    def to_a(s: mw.Session[State]) -> None:
        s.state.count += 1
        s.navigate("/a")

    async with TestApp(app).open("/a") as page:
        await page.settle()
        # It stops going round and is on one of the two, drawn.
        assert page.state.count == 21 and page.text() in ("a", "b")
        assert "pages in a row sent it on" in caplog.text


async def test_what_a_handler_set_is_drawn_when_it_waits_on_a_task_started_before(
    tmp_path: Path,
) -> None:
    from millwork.testing import TestApp

    app = mw.App("l", state=State, public=None, bundle_dir=tmp_path)
    gate = asyncio.Event()
    held: dict[str, Any] = {}

    async def slow() -> int:
        await gate.wait()
        return 7

    async def wait(s: mw.Session[State], _: Any) -> None:
        s.state.count = 1
        s.state.count = await held["task"]

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Text(f"count {s.state.count}", key="t"),
            ui.Button("wait", key="wait", on_click=wait),
        )

    @home.connect
    def start(s: mw.Session[State]) -> None:
        held["task"] = s.task(slow, quiet=True)

    async with TestApp(app).open("/") as page:
        pressed = asyncio.ensure_future(page.click("wait"))
        # The handler sets the state and begins to wait in one step. The
        # drawing that is due by then is made now, where a running app
        # makes it after a moment: no clock is waited on, which a coarse
        # one would let pass at once.
        for _ in range(1000):
            if page.state.count == 1:
                break
            await asyncio.sleep(0)
        await flush(page.session)
        assert "count 1" in page.text()
        gate.set()
        await pressed
        assert "count 7" in page.text()

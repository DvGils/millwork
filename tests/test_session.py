"""Slice 0 end to end, without a browser: hello, mount, event, patch, resume."""

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from pydantic import BaseModel, field_validator
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import millwork as mw
from millwork import ui
from millwork.chat import Thread
from millwork.protocol import Event
from millwork.testing import TestApp


class State(BaseModel):
    count: int = 0
    name: str = ""


def make_app(tmp_path: Path) -> mw.App:
    app = mw.App("t", state=State, public=None, bundle_dir=tmp_path, session_grace=60)

    @app.page("/", title="Counter")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("+", key="inc", on_click=inc),
            ui.Text(str(s.state.count), key="count"),
            ui.Input(default="", key="name", on_change=named),
            ui.Text(s.state.name, key="greeting") if s.state.name else None,
        )

    async def inc(s: mw.Session[State], _: Any) -> None:
        s.state.count += 1

    async def named(s: mw.Session[State], value: str) -> None:
        s.state.name = value
        s.toast("hi")

    return app


def send(ws: Any, msg: dict[str, Any], seq: int = 1) -> None:
    ws.send_text(json.dumps({"seq": seq, "msg": msg}))


def recv(ws: Any) -> dict[str, Any]:
    env = json.loads(ws.receive_text())
    return env["msg"]


def hello(ws: Any, path: str = "/", **extra: Any) -> dict[str, Any]:
    send(ws, {"type": "hello", "path": path, **extra})
    info = recv(ws)
    assert info["type"] == "session"
    return info


def test_mount_event_patch(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        mount = recv(ws)
        assert mount["type"] == "mount"
        assert mount["title"] == "Counter"
        assert mount["nodes"]["root/count"]["props"]["content"] == "0"
        assert mount["nodes"]["root/inc"]["props"]["on_click"] is True
        assert "root/greeting" not in mount["nodes"]

        send(ws, {"type": "event", "node": "root/inc", "name": "click"})
        patch = recv(ws)
        assert patch["type"] == "patch"
        assert patch["ops"] == [{"op": "set", "id": "root/count", "props": {"content": "1"}}]

        send(ws, {"type": "event", "node": "root/name", "name": "change", "payload": "Ada"})
        first, second = recv(ws), recv(ws)
        by_type = {m["type"]: m for m in (first, second)}
        assert by_type["command"]["name"] == "toast"
        ops = by_type["patch"]["ops"]
        assert ops[0]["op"] == "add" and ops[0]["node"]["id"] == "root/greeting"
        assert ops[-1] == {
            "op": "children",
            "id": "root",
            "children": ["root/inc", "root/count", "root/name", "root/greeting"],
        }


def test_resume_replays_missed_patches(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            info = hello(ws)
            mount_env = json.loads(ws.receive_text())
            assert mount_env["msg"]["type"] == "mount"
            send(ws, {"type": "event", "node": "root/inc", "name": "click"})
            patch_env = json.loads(ws.receive_text())
            last_seq = patch_env["seq"]
        # The tab dropped; the session is still there for the grace period.
        assert info["id"] in app.sessions
        with client.websocket_connect("/_mw/ws") as ws:
            hello(ws, session=info["id"], resume=info["resume"], seq=last_seq - 1)
            replayed = json.loads(ws.receive_text())
            assert replayed["seq"] == last_seq
            assert replayed["msg"]["ops"][0]["props"] == {"content": "1"}
        # A wrong resume token is a fresh session, not someone else's.
        with client.websocket_connect("/_mw/ws") as ws:
            info2 = hello(ws, session=info["id"], resume="nope")
            assert info2["id"] != info["id"]
            assert recv(ws)["type"] == "mount"


def test_unknown_page_and_protocol(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            # No page at the path: the session opens on the not-found page.
            hello(ws, "/nope")
            assert "There is nothing at /nope." in texts(recv(ws))
        with client.websocket_connect("/_mw/ws") as ws:
            send(ws, {"type": "hello", "path": "/", "protocol": 999})
            assert recv(ws) == {"type": "command", "name": "reload", "args": {"bundle": None}}
            assert closed_with(ws) == 4426
        assert client.get("/_mw/health").json()["ok"] is True
        assert client.get("/").status_code == 503  # no bundle in tmp_path
        missing = client.get("/nope")
        assert missing.status_code == 404 and "There is nothing at /nope." in missing.text


def test_a_tab_on_another_bundle_than_the_server_serves_is_told_to_reload(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    manifest = tmp_path / ".vite" / "manifest.json"
    manifest.parent.mkdir()

    def build(name: str, stamp: float) -> None:
        manifest.write_text(
            json.dumps({"src/main.tsx": {"file": f"assets/{name}", "isEntry": True}})
        )
        os.utime(manifest, (stamp, stamp))

    build("main-AAAAAAAA.js", 1000)
    with TestClient(app.asgi) as client:
        # The page says which bundle it loads.
        assert '"bundle": "main-AAAAAAAA.js"' in client.get("/").text
        with client.websocket_connect("/_mw/ws") as ws:
            hello(ws, bundle="main-AAAAAAAA.js")
            assert recv(ws)["type"] == "mount"
        # A new bundle is put in place, as a deploy does. A tab that still
        # runs the old one would draw the page with components it may not
        # have, so it is sent for the page again.
        build("main-BBBBBBBB.js", 2000)
        sessions = len(app.sessions)
        with client.websocket_connect("/_mw/ws") as ws:
            send(ws, {"type": "hello", "path": "/", "bundle": "main-AAAAAAAA.js"})
            # It is told which bundle there is, so that it loads the page
            # once for it and not over and over.
            sent_for = {"bundle": "main-BBBBBBBB.js"}
            assert recv(ws) == {"type": "command", "name": "reload", "args": sent_for}
            assert closed_with(ws) == 4426
        # It got no session.
        assert len(app.sessions) == sessions
        with client.websocket_connect("/_mw/ws") as ws:
            hello(ws, bundle="main-BBBBBBBB.js")
            assert recv(ws)["type"] == "mount"
        # A client that names no bundle is none of the bundle's tabs.
        with client.websocket_connect("/_mw/ws") as ws:
            hello(ws)
            assert recv(ws)["type"] == "mount"
        # A tab from before tabs named their bundle speaks an older protocol.
        with client.websocket_connect("/_mw/ws") as ws:
            send(ws, {"type": "hello", "path": "/", "protocol": 4})
            assert recv(ws)["name"] == "reload"
        # While there is no bundle to serve, as in the middle of a build, a
        # tab is left with the one it has: the page it would load is not there.
        manifest.write_text("{}")
        os.utime(manifest, (3000, 3000))
        with client.websocket_connect("/_mw/ws") as ws:
            hello(ws, bundle="main-BBBBBBBB.js")
        manifest.unlink()
        with client.websocket_connect("/_mw/ws") as ws:
            hello(ws, bundle="main-BBBBBBBB.js")


def test_superseded_socket_does_not_detach_the_live_one(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        first = client.websocket_connect("/_mw/ws")
        ws1 = first.__enter__()
        info = hello(ws1)
        recv(ws1)
        session = app.sessions[info["id"]]
        with client.websocket_connect("/_mw/ws") as ws2:
            hello(ws2, session=info["id"], resume=info["resume"], seq=0)
            assert recv(ws2)["type"] == "mount"
            # The first socket was told to go; its late disconnect must not detach the session.
            try:
                first.__exit__(None, None, None)
            except Exception:
                pass
            assert session.connected
            send(ws2, {"type": "event", "node": "root/inc", "name": "click"})
            assert recv(ws2)["ops"][0]["props"] == {"content": "1"}


def test_disabled_and_unknown_nodes_take_no_events(tmp_path: Path) -> None:
    app = mw.App("d", state=State, public=None, bundle_dir=tmp_path)
    hits: list[str] = []

    def hit(label: str) -> Any:
        async def handler(s: mw.Session[State], payload: Any) -> None:
            hits.append(label if payload is None else str(payload))
            s.toast(label)

        return handler

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("x", key="off", disabled=True, on_click=hit("off")),
            ui.Button("y", key="on", on_click=hit("on")),
            ui.Select(key="sel", options=["a"], value=None, on_change=hit("sel")),
        )

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        mount = recv(ws)
        # An explicit value=None is on the wire as null; an unset None prop is absent.
        assert mount["nodes"]["root/sel"]["props"]["value"] is None
        assert "default" not in mount["nodes"]["root/sel"]["props"]
        assert "tooltip" not in mount["nodes"]["root/on"]["props"]
        send(ws, {"type": "event", "node": "root/off", "name": "click"})
        send(ws, {"type": "event", "node": "root/ghost", "name": "click"})
        send(ws, {"type": "event", "node": "root/on", "name": "click"})
        send(ws, {"type": "event", "node": "root/sel", "name": "change", "payload": "a"})
        ws.send_bytes(b"\x00binary frame")
        send(ws, {"type": "event", "node": "root/on", "name": "click"})
        # Only the live, enabled nodes ran (each toasts); the binary frame did not end the loop.
        toasts = [recv(ws)["args"]["message"] for _ in range(3)]
        assert toasts == ["on", "sel", "on"] and hits == ["on", "a", "on"]


def test_navigate_keeps_the_session(tmp_path: Path) -> None:
    app = mw.App("n", public=None, bundle_dir=tmp_path)

    @app.page("/", title="Home")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Link(key="go", label="go", href="/other/7"))

    @app.page("/other/{n:int}", title="Other")
    def other(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text(f"n={s.params['n']}", key="t"))

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        info = hello(ws)
        assert recv(ws)["title"] == "Home"
        send(ws, {"type": "navigate", "path": "/other/7"})
        cmd = recv(ws)
        assert cmd == {
            "type": "command",
            "name": "navigate",
            "args": {"path": "/other/7", "title": "Other"},
        }
        mount = recv(ws)
        assert mount["title"] == "Other" and mount["nodes"]["root/t"]["props"]["content"] == "n=7"
        assert app.sessions[info["id"]].path == "/other/7"
        send(ws, {"type": "navigate", "path": "/nowhere"})
        assert recv(ws)["args"] == {"path": "/nowhere", "title": "Page not found"}
        assert "There is nothing at /nowhere." in texts(recv(ws))
        assert app.sessions[info["id"]].path == "/nowhere"


def test_origin_check_and_boot_escaping(tmp_path: Path) -> None:
    app = mw.App("o", public=None, bundle_dir=tmp_path)

    @app.page("/docs/{rest:path}")
    def docs(s: mw.Session) -> ui.Component:
        return ui.Page()

    with TestClient(app.asgi) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/_mw/ws", headers={"origin": "https://evil.example", "host": "app.local"}
            ):
                pass
        with client.websocket_connect(
            "/_mw/ws", headers={"origin": "http://app.local", "host": "app.local"}
        ) as ws:
            hello(ws, path="/docs/x")
    # The HTML shell needs a bundle; the escaping is a pure function.
    from millwork.shell import _script_safe

    assert "</script>" not in _script_safe(
        json.dumps({"path": "/docs/</script><script>alert(1)</script>"})
    )


def texts(mount: dict[str, Any]) -> list[str]:
    """Every Text node's content in a mount message."""
    return [n["props"]["content"] for n in mount["nodes"].values() if n["type"] == "Text"]


def closed_with(ws: Any) -> int:
    """The close code the server ended the socket with."""
    with pytest.raises(WebSocketDisconnect) as info:
        ws.receive_text()
    return info.value.code


def test_the_first_frame_must_be_a_hello(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            send(ws, {"type": "event", "node": "root/inc", "name": "click"})
            assert recv(ws) == {"type": "error", "message": "expected hello", "fatal": True}
            assert closed_with(ws) == 4400
        with client.websocket_connect("/_mw/ws") as ws:
            ws.send_text("{not json")
            assert closed_with(ws) == 4400
        with client.websocket_connect("/_mw/ws") as ws:
            send(ws, {"type": "hello"})  # no path
            assert closed_with(ws) == 4400
        assert app.sessions == {}


def test_bad_frames_after_hello_are_skipped(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        recv(ws)
        ws.send_text("{not json")
        ws.send_text(json.dumps({"seq": 1, "msg": {"type": "bogus"}}))
        ws.send_text(json.dumps({"seq": 1, "msg": {"type": "event", "name": "click"}}))
        ws.send_text(json.dumps({"msg": {"type": "event", "node": "root/inc", "name": "click"}}))
        send(ws, {"type": "answer", "request": "nope", "payload": 1})
        send(ws, {"type": "event", "node": "root/inc", "name": "click", "payload": {"x": [1]}})
        # Only the last one was a message the session could act on.
        assert recv(ws)["ops"] == [{"op": "set", "id": "root/count", "props": {"content": "1"}}]


def test_events_run_one_at_a_time_in_order_while_the_socket_keeps_reading(
    tmp_path: Path,
) -> None:

    app = mw.App("q", state=State, public=None, bundle_dir=tmp_path)
    order: list[str] = []

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("slow", key="slow", on_click=slow),
            ui.Button("fast", key="fast", on_click=fast),
        )

    async def slow(s: mw.Session[State], _: Any) -> None:
        order.append("slow in")
        # Waiting on the user releases the lock; the answer must arrive over the
        # same socket, which only works if the endpoint never waits on a handler.
        order.append(f"slow out {await s.confirm('Go?')}")
        s.toast("slow")

    async def fast(s: mw.Session[State], _: Any) -> None:
        order.append("fast")
        s.toast("fast")

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        recv(ws)
        send(ws, {"type": "event", "node": "root/slow", "name": "click"})
        dialog = recv(ws)
        ok = next(
            op["node"]["id"]
            for op in dialog["ops"]
            if op["op"] == "add" and op["node"]["id"].endswith("/ok")
        )
        send(ws, {"type": "event", "node": "root/fast", "name": "click"})
        assert recv(ws)["args"]["message"] == "fast"
        send(ws, {"type": "event", "node": ok, "name": "click"})
        seen = [recv(ws) for _ in range(2)]
        assert [m["type"] for m in seen] == ["command", "patch"]  # the toast, the dialog gone
        assert seen[0]["args"]["message"] == "slow"
        assert order == ["slow in", "fast", "slow out True"]


def test_connect_failures_land_on_the_error_page_or_end_the_socket(tmp_path: Path) -> None:
    from millwork.auth import NotFound

    app = mw.App("c", public=None, bundle_dir=tmp_path)

    @app.page("/item/{n}")
    def item(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text(s.params["n"], key="t"))

    @item.connect
    async def load(s: mw.Session, n: str) -> None:
        if n == "missing":
            raise NotFound("No such item.")
        if n == "broken":
            raise RuntimeError("db down")

    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            send(ws, {"type": "hello", "path": "/item/broken"})
            # The tab hears which session it has, and then that its page failed.
            assert recv(ws)["type"] == "session"
            assert recv(ws)["message"] == "The page failed to start."
            assert closed_with(ws) == 4500
        # A crashed connect left no session behind.
        assert app.sessions == {}
        with client.websocket_connect("/_mw/ws") as ws:
            # NotFound from connect: the session opens on the not-found page, with
            # the message, under the path that was asked for.
            info = hello(ws, "/item/missing")
            assert "No such item." in texts(recv(ws))
            session = app.sessions[info["id"]]
            assert session.path == "/item/missing" and session.page is app.error_pages["not_found"]
        # A good session navigates into a crash and keeps its page, and into a
        # NotFound and lands on the error page.
        with client.websocket_connect("/_mw/ws") as ws:
            info = hello(ws, "/item/ok")
            recv(ws)
            send(ws, {"type": "navigate", "path": "/item/broken"})
            assert recv(ws) == {
                "type": "error",
                "message": "The page failed to start.",
                "fatal": False,
            }
            # Its own buttons can have put another address in the tab.
            assert recv(ws)["args"] == {"path": "/item/ok"}
            assert app.sessions[info["id"]].path == "/item/ok"
            send(ws, {"type": "navigate", "path": "/item/missing"})
            assert recv(ws)["args"]["title"] == "Page not found"
            assert "No such item." in texts(recv(ws))
            assert app.sessions[info["id"]].path == "/item/missing"


def test_resume_of_a_closed_session_starts_a_fresh_one(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            info = hello(ws)
            recv(ws)
        session = app.sessions[info["id"]]
        client.portal.call(session.dismiss)
        with client.websocket_connect("/_mw/ws") as ws:
            info2 = hello(ws, session=info["id"], resume=info["resume"], seq=1)
            assert info2["id"] != info["id"] and recv(ws)["type"] == "mount"


async def test_a_toast_action_runs_its_handler_once(tmp_path: Path) -> None:
    from millwork.protocol import Event
    from millwork.testing import TestApp

    class S(BaseModel):
        undone: int = 0

    app = mw.App("t", state=S, public=None, bundle_dir=tmp_path)

    async def undo(s: mw.Session[S], _: Any) -> None:
        s.state.undone += 1

    async def delete(s: mw.Session[S], _: Any) -> None:
        s.toast("Deleted.", action=("Undo", undo))

    @app.page("/")
    def home(s: mw.Session[S]) -> ui.Component:
        return ui.Page(
            ui.Button("Delete", key="del", on_click=delete),
            ui.Text(str(s.state.undone), key="n"),
        )

    async with TestApp(app).open("/") as page:
        await page.click("del")
        cmd = page.commands[-1]
        assert cmd.name == "toast" and cmd.args["action"]["label"] == "Undo"
        token = cmd.args["action"]["id"]
        page.session.event(Event(node=f"toast:{token}", name="action"))
        await page.settle()
        assert page.state.undone == 1
        page.session.event(Event(node=f"toast:{token}", name="action"))
        await page.settle()
        assert page.state.undone == 1


def test_new_props_reach_the_wire() -> None:
    from millwork.nodes import build

    alert = ui.Alert(title="Gone", actions=[ui.Button("Undo", key="u"), ui.Button("Close")])
    nodes = build(alert).nodes
    assert nodes["root"].props["actions"] == [
        {"$node": "root/@actions.u"},
        {"$node": "root/@actions.1"},
    ]
    inp = build(ui.Input(prefix_icon="search", suffix="km")).nodes["root"].props
    assert inp["prefix_icon"] == "search" and inp["suffix"] == "km"
    marks = build(ui.Slider(marks=[0, 50])).nodes["root"].props["marks"]
    assert marks == [{"value": 0, "label": None}, {"value": 50, "label": None}]
    import datetime as dt

    picker = build(
        ui.DatePicker(value=[dt.date(2026, 1, 2), None], min=dt.date(2025, 1, 1), range=True)
    )
    assert picker.nodes["root"].props["value"] == ["2026-01-02", None]
    assert picker.nodes["root"].props["min"] == "2025-01-01"
    menu = build(
        ui.DropdownMenu(
            trigger=ui.Button("More", key="t"),
            items=[ui.MenuItem(id="a", label="A")],
            on_select=lambda s, v: None,
        )
    )
    assert menu.nodes["root"].props["trigger"] == {"$node": "root/@trigger"}
    assert menu.nodes["root/@trigger"].props["label"] == "More"
    assert menu.handlers[("root", "select")] is not None
    multi = build(ui.MultiSelect(options=["a", "b"], default=["a"], max=1)).nodes["root"].props
    assert multi["default"] == ["a"] and multi["max"] == 1 and "value" not in multi
    assert multi["sortable"] is False
    sortable = build(ui.MultiSelect(options=["a"], sortable=True)).nodes["root"].props
    assert sortable["sortable"] is True
    field = build(ui.Field(ui.Input(key="i"), label="Name", required=True, error="Needed"))
    assert field.nodes["root"].props["error"] == "Needed" and field.nodes["root"].children == [
        "root/i"
    ]


async def test_a_request_reaches_on_search_and_replies_without_a_render(tmp_path: Path) -> None:
    from millwork.protocol import Reply, Request
    from millwork.testing import TestApp

    class S(BaseModel):
        picked: str | None = None

    app = mw.App("t", state=S, public=None, bundle_dir=tmp_path)
    people = [("a1", "Ada"), ("b1", "Bob")]

    async def search(s: mw.Session[S], q: str) -> list[tuple[str, str]]:
        return [p for p in people if q.lower() in p[1].lower()]

    @app.page("/")
    def home(s: mw.Session[S]) -> ui.Component:
        return ui.Page(
            ui.Combobox(
                key="who",
                on_search=search,
                on_change=lambda s, v: setattr(s.state, "picked", v),
            ),
            ui.Combobox(key="off", options=["x"], disabled=True, on_search=search),
        )

    async with TestApp(app).open("/") as page:
        node = page.find("who").id
        before = len(page.messages)
        s, conn = page.session, page.session.conn
        s.request(conn, Request(node=node, name="search", request="r1", payload="ad"), None)
        await page.settle()
        reply = page.messages[-1]
        assert isinstance(reply, Reply) and reply.request == "r1"
        assert reply.payload == [{"value": "a1", "label": "Ada"}]
        assert len(page.messages) == before + 1  # no patch: a query does not render
        s.request(conn, Request(node="root/nope", name="search", request="r2"), None)
        await page.settle()
        assert page.messages[-1] == Reply(request="r2", error="unknown request")
        s.request(conn, Request(node=page.find("off").id, name="search", request="r3"), None)
        await page.settle()
        assert page.messages[-1] == Reply(request="r3", error="unknown request")
        await page.change("who", "a1")
        assert page.state.picked == "a1"


def test_health_assets_and_the_thread_pool_are_deployment_ready(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "main-abcd1234.js").write_text("// hashed")
    (dist / "icons.svg").write_text("<svg/>")
    app = mw.App("h", public=None, bundle_dir=dist, threads=3)
    seen: dict[str, Any] = {}

    @app.on_startup
    async def warm() -> None:
        loop = asyncio.get_running_loop()
        seen["workers"] = loop._default_executor._max_workers  # type: ignore[union-attr]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("hi"))

    client = TestClient(app.asgi)
    # Before the lifespan ran, the app is not ready.
    assert app.ready is False
    with client:
        assert client.get("/_mw/health").status_code == 200
        assert client.get("/_mw/health").json()["ok"] is True
        assert isinstance(seen["workers"], int) and seen["workers"] == 3
        hashed = client.get("/_mw/assets/main-abcd1234.js")
        assert hashed.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert client.get("/_mw/assets/icons.svg").headers["cache-control"] == "no-cache"
    assert app.ready is False


async def test_more_files_than_allowed_are_dropped_and_work_signals_activity(
    tmp_path: Path,
) -> None:
    from millwork.protocol import Event
    from millwork.testing import TestApp

    class S(BaseModel):
        got: int = 0
        run: Any = None

    app = mw.App("m", state=S, public=None, bundle_dir=tmp_path, files=mw.Files(tmp_path))

    async def uploaded(s: mw.Session[S], refs: list[mw.FileRef]) -> None:
        s.state.got = len(refs)

    gate = asyncio.Event()

    async def start(s: mw.Session[S], _: Any) -> None:
        s.state.run = s.task(gate.wait)

    @app.page("/")
    def home(s: mw.Session[S]) -> ui.Component:
        return ui.Page(
            ui.FileUpload(key="up", multiple=True, max_files=2, on_upload=uploaded),
            ui.FileUpload(key="one", on_upload=uploaded),
            ui.Chat(key="chat", attachments=ui.Accept(max_files=1), on_message=lambda s, t: None),
            ui.Button("go", key="go", on_click=start),
        )

    async with TestApp(app).open("/") as page:
        s = page.session
        refs = []
        for i, node in enumerate(("up", "up", "up", "one", "one", "chat", "chat")):
            ref = app.files.store(s, f"f{i}.txt", [b"x"], node=page.find(node).id)
            refs.append(ref.model_dump(mode="json"))
        await page.event("up", "upload", refs[:3])
        assert page.state.got == 2
        await page.event("one", "upload", refs[3:5])
        assert page.state.got == 1
        await page.event("chat", "message", {"text": "", "files": refs[5:7]})
        assert len(s.chat("chat").messages[0].parts) == 1
        # Starting a task tells the tab the session is busy; its end says so too.
        # The task is held open on a gate, so the first render is forced while it
        # runs rather than raced against the coalesced render timer.
        s.event(Event(node=page.find("go").id, name="click"))
        for _ in range(5):
            await asyncio.sleep(0)
        assert page.state.run.status == "running"
        s.flush()
        for _ in range(5):
            await asyncio.sleep(0)
        activity = [c.args["busy"] for c in page.commands if c.name == "activity"]
        assert activity == [True]
        gate.set()
        await page.settle()
        activity = [c.args["busy"] for c in page.commands if c.name == "activity"]
        assert activity == [True, False]


async def test_a_gated_page_needs_a_user_in_tests(tmp_path: Path) -> None:
    from millwork import auth
    from millwork.testing import TestApp

    app = mw.App(
        "g",
        public=None,
        bundle_dir=tmp_path,
        secret="x" * 32,
        auth=auth.Auth([auth.Password(lambda u, p: p == "b")]),
    )

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text(s.user.name if s.user else "nobody", key="t"))

    @app.page("/open", public=True)
    def landing(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("open"))

    with pytest.raises(mw.Forbidden):
        async with TestApp(app).open("/"):
            pass
    async with TestApp(app).open("/open") as page:
        assert "open" in page.text()
    async with TestApp(app).open("/", user=auth.User(id="a", name="Ada")) as page:
        assert "Ada" in page.text()


async def test_development_warnings_name_the_four_mistakes(tmp_path: Path) -> None:
    import time

    from millwork.testing import TestApp

    class S(BaseModel):
        n: int = 0
        rows: list[str] = ["a", "b", "c", "d"]

    app = mw.App("w", state=S, public=None, bundle_dir=tmp_path, debug=True)

    def from_thread() -> None:
        s = mw.session()
        s.state.n = 99  # the mistake: state changed from the worker thread

    async def nothing(s: mw.Session[S], _: Any) -> None:
        pass

    async def start(s: mw.Session[S], _: Any) -> None:
        s.task(from_thread, label="worker")

    async def add_row(s: mw.Session[S], _: Any) -> None:
        s.state.rows.append("e")

    @app.page("/")
    def home(s: mw.Session[S]) -> ui.Component:
        time.sleep(0.03)  # the mistake: a page function that waits
        return ui.Page(
            ui.Stack(*(ui.Text(r) for r in s.state.rows), key="list"),  # keyless rows
            ui.Button("noop", key="noop", on_click=nothing),
            ui.Button("start", key="start", on_click=start),
            ui.Button("add", key="add", on_click=add_row),
        )

    async with TestApp(app).open("/") as page:
        warnings = lambda: [  # noqa: E731
            c.args["message"]
            for c in page.commands
            if c.name == "toast" and c.args.get("title") == "millwork"
        ]
        # One slow build is a hiccup; the second in a row is the page's fault.
        assert not any("page function took" in w for w in warnings())
        assert not any("without keys" in w for w in warnings())  # a static list is fine
        await page.click("add")
        assert any("page function took" in w for w in warnings())
        assert any("without keys" in w for w in warnings())  # one that changed length is not
        await page.click("noop")
        assert any("changed nothing" in w for w in warnings())
        await page.click("start")
        await page.settle()
        assert any("from its thread" in w for w in warnings())
        # Each warning is said once per session.
        await page.click("noop")
        assert sum("changed nothing" in w for w in warnings()) == 1


@pytest.mark.parametrize("starts", ["the handler", "the close hook"])
async def test_a_change_of_page_is_not_taken_for_a_threads_doing(
    tmp_path: Path, starts: str
) -> None:
    import time

    from millwork.testing import TestApp

    class Where(BaseModel):
        left: str = ""
        at: str = ""

    app = mw.App("w", state=Where, public=None, bundle_dir=tmp_path, debug=True)

    def read(s: mw.Session[Where]) -> None:
        s.task(lambda: time.sleep(0.2), label="reading")

    def go(s: mw.Session[Where], _: Any) -> None:
        if starts == "the handler":
            read(s)
        s.navigate("/b")

    @app.page("/")
    def home(s: mw.Session[Where]) -> ui.Component:
        return ui.Page(ui.Button("go", key="go", on_click=go))

    @home.close
    def leave(s: mw.Session[Where]) -> None:
        if starts == "the close hook":
            read(s)
        s.state.left = "home"

    @app.page("/b")
    def b(s: mw.Session[Where]) -> ui.Component:
        return ui.Page(ui.Text(s.state.at))

    @b.connect
    def arrive(s: mw.Session[Where]) -> None:
        s.state.at = "b"

    async with TestApp(app).open("/") as page:
        await page.click("go")
        await page.settle()
        assert (page.state.left, page.state.at) == ("home", "b")
        assert all(t.done for t in page.session.tasks)
        said = [c.args["message"] for c in page.commands if c.name == "toast"]
        assert not any("from its thread" in w for w in said)


async def test_only_a_press_that_shows_nothing_is_warned_about(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    class Draft(BaseModel):
        text: str = ""
        sent: list[str] = []
        zone: str = ""

    app = mw.App("w", state=Draft, public=None, bundle_dir=tmp_path, debug=True)

    def keep(s: mw.Session[Draft], text: str) -> None:
        s.state.text = text

    def send(s: mw.Session[Draft], text: str) -> None:
        s.state.sent.append(text)
        s.state.text = ""

    def zone(s: mw.Session[Draft], name: str) -> None:
        s.state.zone = name

    def nothing(s: mw.Session[Draft], _: Any) -> None:
        pass

    @app.page("/")
    def home(s: mw.Session[Draft]) -> ui.Component:
        return ui.Page(
            ui.Input(key="line", clear_on_submit=True, on_change=keep, on_submit=send),
            ui.Select(key="pick", options=["a", "b"], on_change=nothing),
            ui.Table(rows=[{"id": 1}], key="rows", selection="rows", on_select=nothing),
            ui.Collapsible(ui.Text("more"), key="fold", title="More", on_toggle=nothing),
            ui.Custom("Clock", key="clock", events={"zone": zone, "click": nothing}),
            ui.Button("dead", key="dead", on_click=nothing),
            ui.DropdownMenu(
                key="menu",
                trigger=ui.Button("Menu"),
                items=[ui.MenuItem(id="go", label="Go")],
                on_select=nothing,
            ),
            ui.Text(f"{len(s.state.sent)} sent"),
        )

    async with TestApp(app).open("/") as page:
        noops = lambda: sorted(k for k in page.session._warned if k.startswith("noop:"))  # noqa: E731
        # A draft that is kept and drawn nowhere.
        await page.change("line", "hel")
        # The field's own emptying finds the draft emptied by the handler.
        await page.submit("line", "hello")
        assert page.state.sent == ["hello"]
        # What a custom component tells of, and when, is its own.
        await page.event("clock", "zone", "Europe/Amsterdam")
        await page.event("clock", "click")
        # What the tab shows by itself: a choice, rows ticked, a panel folded.
        await page.change("pick", "b")
        await page.select("rows", [1])
        await page.event("fold", "toggle", False)
        assert noops() == []
        await page.click("dead")
        await page.choose("menu", "go")
        assert noops() == [
            "noop:the click handler on root/dead",
            "noop:the select handler on root/menu",
        ]


async def test_a_changed_custom_component_is_pushed_to_open_tabs(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    comps = tmp_path / "components"
    comps.mkdir()
    (comps / "Hello.jsx").write_text("export default () => null;")
    app = mw.App("c", public=None, bundle_dir=tmp_path, components=comps, debug=True)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Custom("Hello"))

    async with TestApp(app).open("/") as page:
        assert await app.check_components() == ["Hello"]  # the first look sees every file
        assert await app.check_components() == []
        (comps / "Hello.jsx").write_text("export default () => 'changed';")
        import os

        os.utime(comps / "Hello.jsx", (1, 1))  # a distinct mtime whatever the clock does
        assert await app.check_components() == ["Hello"]
        await page.settle()
        reloads = [c for c in page.commands if c.name == "reload_component"]
        assert reloads and reloads[-1].args["name"] == "Hello"
        # The new source has a new version, so the tab fetches it under a new URL.
        version = reloads[-1].args["version"]
        assert version == app.component_versions["Hello"] and len(version) == 16


async def test_the_replay_window_is_bounded_in_bytes(tmp_path: Path) -> None:
    from millwork.outbox import GAP, OUTBOX_KEEP_BYTES
    from millwork.testing import TestApp

    app = mw.App("outbox", public=None, bundle_dir=tmp_path)

    class S(BaseModel):
        n: int = 0

    @app.page("/")
    def home(s: mw.Session[S]) -> ui.Component:
        return ui.Page(
            ui.Text("x" * 300_000 + str(s.state.n), key="big"),
            ui.Button(
                "More", key="more", on_click=lambda s, _: setattr(s.state, "n", s.state.n + 1)
            ),
        )

    async with TestApp(app).open("/", state=S()) as page:
        for _ in range(30):
            await page.click("more")
        outbox = page.session.outbox
        held = sum(len(t) for _, t in outbox._items)
        assert held <= OUTBOX_KEEP_BYTES and len(outbox._items) < 30
        assert outbox._bytes == held
        # The newest message is always kept, so a tab one step behind still replays.
        assert outbox.after(outbox.seq - 1) is not GAP
        assert outbox.after(1) is GAP


def test_the_tree_page_title_names_the_tab(tmp_path: Path) -> None:
    app = mw.App("t", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/", title="App")
    def home(s: mw.Session[State]) -> ui.Component:
        title = f"Count {s.state.count}" if s.state.count else None
        return ui.Page(ui.Button("+", key="inc", on_click=inc), title=title)

    async def inc(s: mw.Session[State], _: Any) -> None:
        s.state.count += 1

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        assert recv(ws)["title"] == "App"
        send(ws, {"type": "event", "node": "root/inc", "name": "click"})
        msgs = [recv(ws) for _ in range(2)]
        assert {"type": "command", "name": "title", "args": {"title": "Count 1"}} in msgs


def test_state_stays_across_pages_and_a_page_closes_on_leaving(tmp_path: Path) -> None:
    app = mw.App("keep", state=State, public=None, bundle_dir=tmp_path)
    left: list[str] = []

    @app.page("/", title="Home")
    def home(s: mw.Session[State]) -> ui.Component:
        s.state.count += 1
        return ui.Page(ui.Text(f"count={s.state.count}", key="t"))

    @home.close
    def leave_home(s: mw.Session[State]) -> None:
        left.append(f"home at {s.state.count}")

    @app.page("/other", title="Other")
    def other(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text(f"still {s.state.count}", key="t"))

    @other.close
    def leave_other(s: mw.Session[State]) -> None:
        left.append("other")

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        assert recv(ws)["nodes"]["root/t"]["props"]["content"] == "count=1"
        send(ws, {"type": "navigate", "path": "/other"})
        recv(ws)  # the navigate command
        assert recv(ws)["nodes"]["root/t"]["props"]["content"] == "still 1"
        assert left == ["home at 1"]
    assert left == ["home at 1", "other"]


def test_pages_close_before_the_shutdown_hooks_run(tmp_path: Path) -> None:
    """A close hook releases what the page took, and may need what a shutdown
    hook takes away, so the sessions end first."""
    app = make_app(tmp_path)
    order: list[str] = []
    app.pages[0].close(lambda s: order.append("page closed"))
    app.on_shutdown(lambda: order.append("shutdown hook"))
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        recv(ws)
    assert order == ["page closed", "shutdown hook"]


async def test_a_literal_path_wins_over_a_parameter_in_either_order(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    # Parameters first and the exact pages after them, the order a file is
    # often written in and the one where the first match is the wrong page.
    paths = {
        "/orders/{order_id}": "one order",
        "/orders/new": "a new order",
        "/orders/{order_id}/lines/{line}": "a line",
        "/orders/{order_id}/lines/all": "all lines",
        "/files/{rest:path}": "any file",
        "/files/{name}": "one file",
        "/files/{name}/versions": "its versions",
        "/files/{rest:path}/edit": "edit any file",
        "/items/{slug}": "an item by name",
        "/items/{item_id:int}": "an item by number",
        "/v{n}/about": "about a version",
        "/{tenant}/about": "about a tenant",
    }
    expected = (
        ("/orders/new", "a new order", {}),
        ("/orders/7", "one order", {"order_id": "7"}),
        ("/orders/7/lines/all", "all lines", {"order_id": "7"}),
        ("/orders/7/lines/3", "a line", {"order_id": "7", "line": "3"}),
        ("/files/a", "one file", {"name": "a"}),
        ("/files/a/versions", "its versions", {"name": "a"}),
        ("/files/a/b/c", "any file", {"rest": "a/b/c"}),
        # A page that goes on after the rest of the path is more exact than
        # the one that stops there.
        ("/files/a/b/edit", "edit any file", {"rest": "a/b"}),
        # A converter narrows a parameter, and so does text around it.
        ("/items/12", "an item by number", {"item_id": 12}),
        ("/items/twelve", "an item by name", {"slug": "twelve"}),
        ("/v2/about", "about a version", {"n": "2"}),
        ("/acme/about", "about a tenant", {"tenant": "acme"}),
    )
    for order in (list(paths), list(reversed(paths))):
        app = mw.App("r", public=None, bundle_dir=tmp_path)
        for path in order:
            name = paths[path]
            app.page(path)(lambda s, name=name: ui.Page(ui.Text(name, key="t")))
        for path, page_name, params in expected:
            async with TestApp(app).open(path) as page:
                assert page.find("t").props["content"] == page_name, (path, order[0])
                assert page.session.params == params, path
        assert app.resolve("/nothing/here/at/all") is None

    # Equally exact: the first one added stays the page.
    app = mw.App("t", public=None, bundle_dir=tmp_path)
    app.page("/tie/{a}")(lambda s: ui.Page(ui.Text("first", key="t")))
    app.page("/tie/{b}")(lambda s: ui.Page(ui.Text("second", key="t")))
    async with TestApp(app).open("/tie/x") as page:
        assert page.find("t").props["content"] == "first"


def zoned_app(tmp_path: Path, seen: list[Any]) -> mw.App:
    """A page that shows its viewer's time zone, and tells what its connect
    hook found."""
    app = mw.App("z", public=None, bundle_dir=tmp_path, session_grace=60)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text(str(s.timezone), key="zone"))

    @home.connect
    def connect(s: mw.Session) -> None:
        seen.append(s.timezone)

    return app


def shown(mount: dict[str, Any]) -> str:
    assert mount["type"] == "mount", mount
    return mount["nodes"]["root/zone"]["props"]["content"]


def test_a_session_has_the_time_zone_its_tab_named(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo

    tokyo, lima = ZoneInfo("Asia/Tokyo"), ZoneInfo("America/Lima")
    seen: list[Any] = []
    app = zoned_app(tmp_path, seen)
    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            info = hello(ws, timezone="Asia/Tokyo")
            assert shown(recv(ws)) == "Asia/Tokyo"
            # There from the connect hook on.
            assert seen == [tokyo]
            assert app.sessions[info["id"]].timezone is tokyo
        # The tab comes back from somewhere else, and the session goes along.
        with client.websocket_connect("/_mw/ws") as ws:
            again = hello(ws, session=info["id"], resume=info["resume"], timezone="America/Lima")
            assert again["id"] == info["id"]
            # The page as it stood, and then as it is over there.
            assert shown(recv(ws)) == "Asia/Tokyo"
            patch = recv(ws)
            assert patch["type"] == "patch" and patch["ops"][0]["props"] == {
                "content": "America/Lima"
            }
            assert app.sessions[info["id"]].timezone is lima
        # The connect hook ran once, for the session and not for the tab.
        assert seen == [tokyo]


@pytest.mark.parametrize(
    "named",
    [None, "", "Mars/Olympus", "../../etc/passwd", "/etc/localtime", "Europe", "a\x00b", "x" * 64],
)
def test_a_zone_that_is_none_leaves_the_session_without_one(tmp_path: Path, named: Any) -> None:
    seen: list[Any] = []
    app = zoned_app(tmp_path, seen)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws, **({} if named is None else {"timezone": named}))
        assert shown(recv(ws)) == "None"
    assert seen == [None]


def test_a_zone_longer_than_a_name_is_no_hello(tmp_path: Path) -> None:
    app = zoned_app(tmp_path, [])
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        send(ws, {"type": "hello", "path": "/", "timezone": "x" * 65})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 4400


async def test_a_test_gives_its_page_a_time_zone(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo

    from millwork.testing import TestApp

    tokyo = ZoneInfo("Asia/Tokyo")
    seen: list[Any] = []
    app = zoned_app(tmp_path, seen)
    async with TestApp(app).open("/", timezone="Asia/Tokyo") as page:
        assert page.session.timezone is tokyo and seen == [tokyo]
    async with TestApp(app).open("/") as page:
        assert page.session.timezone is None


async def test_one_function_is_the_page_of_two_paths() -> None:
    from millwork.testing import TestApp

    app = mw.App("notes", public=None)
    came: list[str] = []

    def edit(s: mw.Session[Any]) -> ui.Component:
        return ui.Page(ui.Text(f"note {s.params.get('note_id', 'new')}", key="which"))

    new = app.page("/new")(edit)
    old = app.page("/notes/{note_id}/edit")(edit)

    @new.connect
    def blank(s: mw.Session[Any]) -> None:
        came.append("new")

    @old.connect
    def read(s: mw.Session[Any], note_id: str) -> None:
        came.append(note_id)

    async with TestApp(app).open("/new") as page:
        assert page.tree["root/which"].props["content"] == "note new"
        await page.navigate("/notes/7/edit")
        assert page.tree["root/which"].props["content"] == "note 7"
    assert came == ["new", "7"]
    # What app.page gives back is the page, and not a function for another.
    with pytest.raises(TypeError, match="not its function"):
        app.page("/again")(new)  # type: ignore[arg-type]


def test_the_bundles_text_is_sent_gzipped_to_a_browser_that_takes_it(tmp_path: Path) -> None:
    import gzip

    from millwork.app import _takes_gzip

    app = mw.App("zipped", public=None, bundle_dir=tmp_path)
    script = b"export const words = [" + b", ".join(b'"word %d"' % i for i in range(2000)) + b"];\n"
    (tmp_path / "main-abcd1234.js").write_bytes(script)
    (tmp_path / "icons.svg").write_bytes(b"<svg>" + b"<path d='M0 0h1v1z'/>" * 200 + b"</svg>")
    (tmp_path / "font-abcd1234.woff2").write_bytes(bytes(range(256)) * 16)
    (tmp_path / "tiny-abcd1234.js").write_bytes(b"export default 1;\n")
    url = "/_mw/assets/main-abcd1234.js"

    with TestClient(app.asgi) as client:
        plain = client.get(url, headers={"accept-encoding": "identity"})
        assert "content-encoding" not in plain.headers and plain.content == script
        assert plain.headers["vary"] == "Accept-Encoding"

        with client.stream("GET", url, headers={"accept-encoding": "br, gzip"}) as sent:
            raw = b"".join(sent.iter_raw())
            headers = sent.headers
        assert headers["content-encoding"] == "gzip"
        assert int(headers["content-length"]) == len(raw) < len(script) // 3
        assert gzip.decompress(raw) == script
        assert headers["vary"] == "Accept-Encoding"
        assert headers["cache-control"] == plain.headers["cache-control"]
        assert headers["content-type"] == plain.headers["content-type"]
        assert "accept-ranges" not in headers
        # The two forms are told apart by a browser that asks whether its copy still holds.
        assert headers["etag"] != plain.headers["etag"] and headers["etag"].endswith('-gzip"')
        for held, encoding in ((headers["etag"], "gzip"), (plain.headers["etag"], "identity")):
            again = client.get(url, headers={"accept-encoding": encoding, "if-none-match": held})
            assert again.status_code == 304 and again.content == b""
            assert again.headers["etag"] == held
        stale = client.get(url, headers={"accept-encoding": "gzip", "if-none-match": '"other"'})
        assert stale.status_code == 200 and stale.content == script

        # A part of the file is a part of the file as it is on disk.
        part = client.get(url, headers={"accept-encoding": "gzip", "range": "bytes=0-9"})
        assert part.status_code == 206 and part.content == script[:10]
        assert "content-encoding" not in part.headers

        head = client.head(url, headers={"accept-encoding": "gzip"})
        assert head.headers["content-encoding"] == "gzip" and head.content == b""
        assert head.headers["content-length"] == headers["content-length"]

        # A browser that refuses gzip by name gets none, whatever else it takes.
        refused = client.get(url, headers={"accept-encoding": "gzip;q=0, *"})
        assert "content-encoding" not in refused.headers and refused.content == script
        # What does not shrink, and what is too small to gain, goes as it is.
        for name in ("font-abcd1234.woff2", "tiny-abcd1234.js"):
            as_is = client.get(f"/_mw/assets/{name}", headers={"accept-encoding": "gzip"})
            assert as_is.status_code == 200 and "content-encoding" not in as_is.headers
        assert client.get("/_mw/assets/nope.js").status_code == 404

        # A file that changed on disk is gzipped anew.
        icons = client.get("/_mw/assets/icons.svg", headers={"accept-encoding": "gzip"})
        assert icons.headers["content-encoding"] == "gzip" and icons.text.startswith("<svg><path")
        (tmp_path / "icons.svg").write_bytes(b"<svg>" + b"<circle r='2'/>" * 300 + b"</svg>")
        icons = client.get("/_mw/assets/icons.svg", headers={"accept-encoding": "gzip"})
        assert icons.headers["content-encoding"] == "gzip" and icons.text.startswith("<svg><circle")

    assert _takes_gzip("gzip") and _takes_gzip("br, GZIP;q=0.5") and _takes_gzip("*")
    assert _takes_gzip("deflate, *;q=0.1") and _takes_gzip("x-gzip")
    for header in ("", "identity", "br", "gzip;q=0", "gzip; q=0.0, *", "*;q=0", "gzip;q=nope"):
        assert not _takes_gzip(header), header


def test_a_gzipped_file_is_held_once_whatever_it_is_called_and_few_are_held(
    tmp_path: Path,
) -> None:
    from millwork.app import _GZIPPED_KEPT, _Assets

    assets = _Assets(directory=tmp_path, check_dir=False)
    one = tmp_path / "main-abcd1234.js"
    one.write_bytes(b"export const n = 1;\n" * 200)
    first = assets._gzip(str(one), one.stat())
    assert first is not None and len(assets._gzipped) == 1
    try:
        other = tmp_path / "MAIN-ABCD1234.js"
        os.link(one, other)
    except OSError:
        other = one
    # A second name for the same file, as a file system that ignores case gives it.
    assert assets._gzip(str(other), other.stat()) is first
    assert len(assets._gzipped) == 1
    # A file that is gone gives nothing, and takes no place.
    gone = tmp_path / "gone-abcd1234.js"
    gone.write_bytes(b"x" * 2000)
    stat = gone.stat()
    gone.unlink()
    assert assets._gzip(str(gone), stat) is None and len(assets._gzipped) == 1
    for i in range(_GZIPPED_KEPT + 6):
        file = tmp_path / f"chunk{i}-abcd1234.js"
        file.write_bytes(b"export const n = %d;\n" % i * 100)
        assert assets._gzip(str(file), file.stat()) is not None
    assert len(assets._gzipped) == _GZIPPED_KEPT


def test_what_was_on_its_way_as_a_connection_went_is_heard_once(tmp_path: Path) -> None:
    app = mw.App("line", public=None, bundle_dir=tmp_path)
    heard: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Input(key="in", on_change=lambda s, text: heard.append(text)))

    def say(ws: Any, seq: int, text: str) -> None:
        event = {"type": "event", "node": "root/in", "name": "change", "payload": text}
        ws.send_json({"seq": seq, "msg": event})

    def hello(ws: Any, line: str, **more: Any) -> dict[str, Any]:
        first = {"type": "hello", "path": "/", "protocol": 5, "line": line, **more}
        ws.send_json({"seq": more.pop("n", 1), "msg": first})
        told: dict[str, Any] = ws.receive_json()["msg"]
        assert told["type"] == "session"
        return told

    def until(count: int) -> None:
        for _ in range(200):
            if len(heard) >= count:
                break
            time.sleep(0.01)

    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            told = hello(ws, "one")
            assert told["heard"] == 0
            say(ws, 2, "a")
            say(ws, 3, "b")
            until(2)
        again = {"session": told["id"], "resume": told["resume"], "seq": 1}
        with client.websocket_connect("/_mw/ws") as ws:
            # The tab said 2 to 5, and 4 and 5 were lost. It says 3 once more
            # for a tab that did not wait to be told.
            assert hello(ws, "one", **again)["heard"] == 3
            for seq, text in ((3, "b"), (4, "c"), (5, "d")):
                say(ws, seq, text)
            until(4)
        # A page that is loaded again starts its numbers over.
        with client.websocket_connect("/_mw/ws") as ws:
            assert hello(ws, "two", **{**again, "seq": 0})["heard"] == 0
            say(ws, 2, "e")
            until(5)
        # And the first can take the session back, when the other was a copy.
        with client.websocket_connect("/_mw/ws") as ws:
            assert hello(ws, "one", **again)["heard"] == 5
            say(ws, 5, "d")
            say(ws, 6, "f")
            until(6)
        # One that so many others came after is not asked for anything again.
        for n in range(9):
            with client.websocket_connect("/_mw/ws") as ws:
                hello(ws, f"copy {n}", **{**again, "seq": 0})
        with client.websocket_connect("/_mw/ws") as ws:
            assert hello(ws, "one", **again)["heard"] is None
    time.sleep(0.05)
    assert heard == ["a", "b", "c", "d", "e", "f"]


def test_a_page_with_another_query_is_the_page_that_was_come_to_before(tmp_path: Path) -> None:
    app = mw.App("numbers", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text(s.query.get("q", "")))

    @app.page("/other")
    def other(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("other"))

    @app.page("/on")
    def on(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("never drawn"))

    on.connect(lambda s: s.navigate("/?q=on"))

    def mounted(ws: Any) -> tuple[bool, bool]:
        """Whether this is a new visit, and whether it is another page."""
        nonlocal at
        while (msg := ws.receive_json()["msg"])["type"] != "mount":
            pass
        before, at = at, msg["visit"]
        return at > before, msg["since"] > before

    at = 0
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        ws.send_json({"seq": 1, "msg": {"type": "hello", "path": "/", "protocol": 5}})
        assert mounted(ws) == (True, True)
        another = []
        for n, path in enumerate(["/?q=a", "/on", "/other", "/", "/missing"]):
            ws.send_json({"seq": n + 2, "msg": {"type": "navigate", "path": path}})
            new, other_page = mounted(ws)
            assert new
            another.append(other_page)
    # Another query, and a page that sent it back before it was drawn, leave
    # it on the page it was. The same page come back to is another one.
    assert another == [False, False, True, True, True]


def test_what_comes_in_is_for_the_page_it_was_done_on(tmp_path: Path) -> None:
    app = mw.App("done on", public=None, bundle_dir=tmp_path)
    done: list[str] = []

    class Search(BaseModel):
        q: str = ""

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        view = s.query.get("view", "all")

        def note(what: str) -> Any:
            return lambda s, value: done.append(f"{what} {value} in {view}")

        async def search(s: mw.Session, search: Search) -> None:
            done.append(f"search {search.q} in {view}")

        return ui.Page(
            ui.Button("Clear", key="clear", on_click=note("clear")),
            ui.Input(key="note", on_change=note("note")),
            ui.Form(Search, key="form", on_submit=search),
        )

    @home.connect
    async def look_up(s: mw.Session) -> None:
        await asyncio.sleep(0.1 if s.query else 0)

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        seq = 0
        heard: list[str] = []

        def say(**msg: Any) -> None:
            nonlocal seq
            seq += 1
            ws.send_json({"seq": seq, "msg": msg})

        def until(kind: str) -> dict[str, Any]:
            while True:
                msg: dict[str, Any] = ws.receive_json()["msg"]
                if msg["type"] == "command":
                    taken = msg["args"].get("taken", True)
                    heard.append(msg["name"] if taken else "not taken")
                if msg["type"] == kind:
                    return msg

        def do(node: str, name: str, payload: Any = None, visit: int = 1) -> None:
            what = {"node": f"root/{node}", "name": name, "payload": payload}
            say(type="event", **what, tag=str(seq), visit=visit)

        say(type="hello", path="/", protocol=5)
        assert until("mount")["visit"] == 1
        do("form", "submit", {"q": "red"})
        while "form_issues" not in heard:
            until("command")
        assert done == ["search red in all"]
        done.clear()
        heard.clear()

        # While the page is on its way, and all of it said on the page as it
        # was: what was entered goes along, what was pressed does not.
        say(type="navigate", path="/?view=open")
        do("clear", "click")
        do("note", "change", "a")
        do("form", "submit", {"q": "red"})
        do("form", "submit", {"q": "redder"})
        assert until("mount")["visit"] == 2
        while "form_issues" not in heard:
            until("command")
        assert done == ["note a in open", "search redder in open"]
        # The form is told that the one before it came to nothing.
        assert "not taken" in heard
        done.clear()

        # The same once the page is there, from a tab that has not drawn it.
        do("clear", "click")
        do("note", "change", "b")
        do("clear", "click", visit=2)
        for _ in range(200):
            if len(done) == 2:
                break
            time.sleep(0.01)
        assert done == ["note b in open", "clear None in open"]


def test_the_button_of_a_toast_works_while_the_next_page_is_on_its_way(tmp_path: Path) -> None:
    app = mw.App("undo", public=None, bundle_dir=tmp_path)
    done: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def delete(s: mw.Session, _: None) -> None:
            s.toast("Deleted", action=("Undo", lambda s, _: done.append("undone")))
            s.navigate("/list")

        return ui.Page(ui.Button("Delete", key="delete", on_click=delete))

    @app.page("/list")
    def listed(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("list"))

    @listed.connect
    async def look_up(s: mw.Session) -> None:
        await asyncio.sleep(0.2)

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        ws.send_json({"seq": 1, "msg": {"type": "hello", "path": "/", "protocol": 5}})
        while ws.receive_json()["msg"]["type"] != "mount":
            pass
        press = {"type": "event", "node": "root/delete", "name": "click", "visit": 1}
        ws.send_json({"seq": 2, "msg": press})
        while (msg := ws.receive_json()["msg"]).get("name") != "toast":
            pass
        undo = {"type": "event", "node": f"toast:{msg['args']['action']['id']}", "name": "action"}
        for seq in (3, 4):
            ws.send_json({"seq": seq, "msg": {**undo, "visit": 1}})
        for _ in range(200):
            if done:
                break
            time.sleep(0.01)
        time.sleep(0.05)
    assert done == ["undone"]


def test_a_press_on_the_header_waits_for_the_page_that_is_on_its_way(tmp_path: Path) -> None:
    app = mw.App("header", public=None, bundle_dir=tmp_path)
    done: list[str] = []

    def page(name: str) -> ui.Component:
        def new(s: mw.Session, _: None) -> None:
            done.append(f"new on {name}")
            s.navigate("/list")

        header = ui.Header(
            ui.Button("Help", key="help", on_click=lambda s, _: done.append(f"help on {name}")),
            ui.Button("New", key="new", on_click=new),
            ui.Input(key="find", on_change=lambda s, v: done.append(f"{v} on {name}")),
            key="top",
        )
        return ui.Page(ui.Text(name), header=header)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return page("home")

    @app.page("/list")
    def listed(s: mw.Session) -> ui.Component:
        return page("list")

    @listed.connect
    async def look_up(s: mw.Session) -> None:
        await asyncio.sleep(0.15)

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        seq = 0

        def say(**msg: Any) -> None:
            nonlocal seq
            seq += 1
            ws.send_json({"seq": seq, "msg": msg})

        def mounted() -> dict[str, Any]:
            while (msg := ws.receive_json()["msg"])["type"] != "mount":
                pass
            return dict(msg)

        say(type="hello", path="/", protocol=5)
        nodes = mounted()["nodes"]
        at = {n["props"].get("label"): i for i, n in nodes.items() if n["type"] == "Button"}
        [at_field] = [i for i, n in nodes.items() if n["type"] == "Input"]

        # A link was followed, which takes nothing back of a press on the header.
        say(type="navigate", path="/list")
        time.sleep(0.05)
        say(type="event", node=at["Help"], name="click", payload=None, visit=1)
        mounted()
        for _ in range(200):
            if done:
                break
            time.sleep(0.01)
        assert done == ["help on list"]

        # A double click on a button that goes to another page is one press.
        say(type="navigate", path="/")
        visit = mounted()["visit"]
        done.clear()
        say(type="event", node=at["New"], name="click", payload=None, visit=visit)
        time.sleep(0.05)
        say(type="event", node=at["New"], name="click", payload=None, visit=visit)
        mounted()
        time.sleep(0.1)
        assert done == ["new on home"]
        # Also when it comes in once the page is there, on a line that takes
        # its time. Another press, made on that page, is a new one.
        say(type="event", node=at["New"], name="click", payload=None, visit=visit)
        time.sleep(0.1)
        assert done == ["new on home"]
        # A first press on another button is no part of it.
        say(type="event", node=at["Help"], name="click", payload=None, visit=visit)
        for _ in range(200):
            if len(done) == 2:
                break
            time.sleep(0.01)
        assert done.pop() == "help on list"
        # What was typed in the header meanwhile is no second press.
        say(type="event", node=at_field, name="change", payload="abc", visit=visit)
        say(type="event", node=at["Help"], name="click", payload=None, visit=visit + 1)
        for _ in range(200):
            if len(done) == 3:
                break
            time.sleep(0.01)
        assert done == ["new on home", "abc on list", "help on list"]


async def test_a_handler_that_took_its_time_says_nothing_to_the_next_page() -> None:
    class Note(BaseModel):
        text: str = ""

    app = mw.App("late", public=None, components=None)

    @app.page("/orders/{n}")
    def order(s: mw.Session) -> ui.Component:
        async def store(s: mw.Session, note: Note) -> None:
            await s.task(asyncio.sleep, 0.05)
            s.reset("note")
            s.focus("note")
            if note.text == "wrong":
                raise ui.FormIssues([("/text", "Not that.")])

        return ui.Page(ui.Form(Note, key="note", on_submit=store))

    for text, stays in (("fine", True), ("fine", False), ("wrong", True), ("wrong", False)):
        async with TestApp(app).open("/orders/1") as page:
            page.session.event(
                Event(node="root/note", name="submit", payload={"text": text}, visit=1)
            )
            await asyncio.sleep(0.01)
            path = "/orders/1?view=all" if stays else "/orders/2"
            page.session.want(path)
            await asyncio.sleep(0.15)
            await page.settle()
            said = {m.name for m in page.messages if m.type == "command"}
            here = {"reset", "focus"} | ({"form_issues"} if text == "wrong" else set())
            assert here & said == (here if stays else set()), (text, stays)


def test_what_a_thread_says_is_heard_as_it_is_said() -> None:
    app = mw.App("thread", public=None, components=None)
    done: list[str] = []
    hold = threading.Event()

    async def work(s: mw.Session) -> str:
        done.append("worked")
        return "made"

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def slowly() -> None:
            mw.session().toast("Halfway")
            mw.session().highlight("go")
            mw.session().refresh()
            hold.wait(0.4)

        def go(s: mw.Session, _: None) -> None:
            s.task(slowly)

        def later(s: mw.Session, _: None) -> None:
            s.task(lambda: work(s), on_done=lambda s, task: done.append(task.result))

        return ui.Page(
            ui.Button("Go", key="go", on_click=go), ui.Button("Later", key="later", on_click=later)
        )

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        ws.send_json({"seq": 1, "msg": {"type": "hello", "path": "/", "protocol": 5}})
        while ws.receive_json()["msg"]["type"] != "mount":
            pass
        press = {"type": "event", "node": "root/go", "name": "click", "visit": 1}
        ws.send_json({"seq": 2, "msg": press})
        began = time.monotonic()
        while ws.receive_json()["msg"].get("name") != "toast":
            pass
        assert time.monotonic() - began < 0.3
        # The work of a function that hands over an async one's is that work.
        ws.send_json({"seq": 3, "msg": {**press, "node": "root/later"}})
        for _ in range(200):
            if len(done) == 2:
                break
            time.sleep(0.01)
        assert done == ["worked", "made"]


def test_a_tab_that_is_loaded_again_hears_that_work_is_under_way(tmp_path: Path) -> None:
    app = mw.App("busy", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("home"))

    home.connect(lambda s: s.task(asyncio.sleep, 5))

    def busy(ws: Any) -> bool:
        for _ in range(4):
            msg = ws.receive_json()["msg"]
            if msg.get("name") == "activity":
                return bool(msg["args"]["busy"])
        return False

    hello = {"type": "hello", "path": "/", "protocol": 5}
    with TestClient(app.asgi) as client:
        with client.websocket_connect("/_mw/ws") as ws:
            ws.send_json({"seq": 1, "msg": hello})
            told = ws.receive_json()["msg"]
            assert busy(ws)
        again = {"session": told["id"], "resume": told["resume"], "seq": 0}
        with client.websocket_connect("/_mw/ws") as ws:
            ws.send_json({"seq": 1, "msg": {**hello, **again}})
            assert busy(ws)


async def test_one_page_object_for_everyone_keeps_nobodys_question() -> None:
    app = mw.App("shared", public=None, components=None)

    async def ask(s: mw.Session, _: None) -> None:
        await s.confirm("Really?")

    kept = ui.Page(ui.Button("Ask", key="ask", on_click=ask))
    app.page("/")(lambda s: kept)
    async with TestApp(app).open("/") as page:
        await page.click("ask")
        assert "Really?" in str(page.tree)
        async with TestApp(app).open("/") as other:
            assert "Really?" not in str(other.tree)


def test_a_loaded_thread_is_each_sessions_own_and_as_long_as_it_may_be() -> None:
    kept = [mw.UIMessage(id=str(n), role="user", parts=[]) for n in range(600)]
    one, two = Thread(), Thread()
    one.load(kept)
    two.load(kept)
    one.messages[0].parts.append({"type": "text", "text": "mine"})
    assert two.messages[0].parts == kept[0].parts == []
    # How many are kept is for the Chat to say, which is drawn after this.
    assert len(one.messages) == 600
    one.suggestions.append("More")
    one.load([])
    assert one.suggestions == []


async def test_what_a_reply_or_a_thread_says_of_a_component_is_of_its_page() -> None:
    app = mw.App("said", public=None, components=None)
    go = asyncio.Event()

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await go.wait()
            s.reset("note")
            s.focus("note")
            s.highlight("note")
            await reply.text("Done")

    def work() -> None:
        s = mw.session()
        s.navigate("/result")
        s.focus("note")
        s.highlight("note")

    @app.page("/{name}")
    def page_of(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Input(key="note"),
            ui.Chat(key="chat", on_message=answer),
            ui.Button("Work", key="work", on_click=lambda s, _: s.task(work)),
        )

    def said(page: Any) -> set[str]:
        return {m.name for m in page.messages if m.type == "command"} & {"reset", "focus", "marks"}

    async with TestApp(app).open("/one") as page:
        page.session.event(Event(node="root/chat", name="message", payload={"text": "Hi"}))
        await asyncio.sleep(0.02)
        await asyncio.wait_for(page.session.want("/two"), 5)
        go.set()
        await asyncio.sleep(0.1)
        await page.settle()
        assert said(page) == set()
    for _ in range(10):
        async with TestApp(app).open("/one") as page:
            await page.click("work")
            for _ in range(200):
                if page.session.path == "/result" and "focus" in said(page):
                    break
                await asyncio.sleep(0.01)
            assert "focus" in said(page) and page.session.path == "/result"


async def test_filters_that_are_ticked_in_a_row_each_add_their_own() -> None:
    app = mw.App("filters", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def add(name: str) -> Any:
            def handler(s: mw.Session, on: bool) -> None:
                s.navigate(f"/?{urlencode({**dict(s.query), name: '1'})}")

            return handler

        return ui.Page(*(ui.Checkbox(key=k, label=k, on_change=add(k)) for k in "abc"))

    @home.connect
    async def load(s: mw.Session) -> None:
        await asyncio.sleep(0.05)

    async with TestApp(app).open("/") as page:
        for key in "abc":
            page.session.event(Event(node=f"root/{key}", name="change", payload=True, visit=1))
        for _ in range(200):
            if page.session.path == "/?a=1&b=1&c=1" and page.session.ready:
                break
            await asyncio.sleep(0.01)
        assert page.session.path == "/?a=1&b=1&c=1"


async def test_a_session_goes_to_pages_of_its_own_app() -> None:
    app = mw.App("own", public=None, components=None)
    app.page("/")(lambda s: ui.Page(ui.Button("Go", key="go", on_click=go)))

    def go(s: mw.Session, _: None) -> None:
        for path in ("https://example.org/a", "//example.org"):
            with pytest.raises(ValueError, match=r"is not a page of this app.*ui\.Link"):
                s.navigate(path)
        s.navigate("/?back=https://example.org")

    async with TestApp(app).open("/") as page:
        await page.click("go")
        assert page.session.path == "/?back=https://example.org"


def test_every_event_is_answered_once_whatever_becomes_of_it() -> None:
    class Card(BaseModel):
        name: str = ""

        @field_validator("name")
        @classmethod
        def known(cls, name: str) -> str:
            return {"a": name}[name]  # A mistake of the app's.

    app = mw.App("answers", public=None, components=None)

    async def slowly() -> bytes:
        return b"x"

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def undo(s: mw.Session, _: None) -> None: ...

        return ui.Page(
            ui.Button(
                "Toast", key="b", on_click=lambda s, _: s.toast("Done", action=("Undo", undo))
            ),
            ui.Button("Raises", key="raises", on_click=lambda s, _: 1 / 0),
            ui.Button("Asks", key="asks", on_click=undo, confirm="Sure?"),
            ui.Download("Slow", key="slow", filename="a.txt", content=slowly),
            ui.Download("Fast", key="fast", filename="a.txt", content=lambda: b"x"),
            ui.Form(Card, key="form", on_submit=undo),
            ui.Chat(key="chat", on_message=undo, on_stop=undo),
        )

    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        while recv(ws)["type"] != "mount":
            pass
        seq = 1
        answers: list[str] = []
        toast = ""

        def do(node: str, name: str, payload: Any = None) -> str:
            nonlocal seq
            seq += 1
            what = {"type": "event", "node": node, "name": name, "payload": payload}
            send(ws, {**what, "tag": str(seq)}, seq)
            return str(seq)

        def until(tag: str) -> None:
            nonlocal toast
            while tag not in answers:
                msg = recv(ws)
                if msg.get("name") == "heard":
                    answers.append(msg["args"]["tag"])
                elif msg.get("name") == "toast" and msg["args"].get("action"):
                    toast = msg["args"]["action"]["id"]

        until(do("root/b", "click"))
        for node, name, payload in (
            (f"toast:{toast}", "action", None),
            (f"toast:{toast}", "action", None),
            ("root/raises", "click", None),
            ("root/slow", "download", None),
            ("root/fast", "download", None),
            ("root/form", "submit", {"name": "b"}),
            ("root/chat", "stop", None),
            ("root/chat", "edit", {"id": "none", "text": "a"}),
            ("root/gone", "click", None),
        ):
            until(do(node, name, payload))
        until(do("root/b", "click"))
        assert len(answers) == len(set(answers)) == 11


async def test_a_press_is_looked_at_again_once_its_question_is_answered() -> None:
    held = {"paid": False, "gone": False}
    app = mw.App("bill", public=None, components=None)
    changed = mw.Signal()
    done: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def pay(s: mw.Session, _: None) -> None:
            done.append("paid")

        button = ui.Button("Pay", key="pay", on_click=pay, confirm="Pay it?", disabled=held["paid"])
        return ui.Page(ui.Text("The bill"), *([] if held["gone"] else [button]))

    @home.connect
    def follow(s: mw.Session) -> None:
        s.follow(changed)

    for what in (None, "paid", "gone"):
        held.update(paid=False, gone=False)
        done.clear()
        async with TestApp(app).open("/") as page:
            await page.click("pay")
            if what:
                held[what] = True
                changed.fire()
            await page.answer(True)
        # Of one that is gone the handler can say so.
        assert done == ([] if what == "paid" else ["paid"]), what


async def test_a_row_and_an_item_that_go_during_their_question_are_for_the_handler() -> None:
    held = {"rows": ["a", "b"], "item": "on"}
    app = mw.App("rows", public=None, components=None)
    changed = mw.Signal()
    done: list[object] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def hear(s: mw.Session, value: object) -> None:
            done.append(value)

        item = ui.MenuItem(
            id="drop", label="Drop", confirm="Sure?", disabled=held["item"] == "disabled"
        )
        keep = ui.MenuItem(id="keep", label="Keep")
        items = [keep] if held["item"] == "gone" else [item, keep]
        return ui.Page(
            ui.Table(
                rows=[{"id": key} for key in held["rows"]],
                row_key="id",
                key="table",
                row_actions=items,
                on_action=hear,
            ),
            ui.DropdownMenu(trigger=ui.Button("More"), key="menu", items=items, on_select=hear),
        )

    @home.connect
    def follow(s: mw.Session) -> None:
        s.follow(changed)

    action = ui.RowAction("drop", "a")
    for change, heard in (
        ({}, [action, "drop"]),
        ({"rows": ["b"]}, [action, "drop"]),
        ({"item": "gone"}, [action, "drop"]),
        ({"item": "disabled"}, []),
    ):
        done.clear()
        for node, name, value in (("table", "action", ["drop", "a"]), ("menu", "select", "drop")):
            held.update(rows=["a", "b"], item="on")
            async with TestApp(app).open("/") as page:
                await page.event(node, name, value)
                held.update(change)
                changed.fire()
                await page.answer(True)
        assert done == heard, change


async def test_a_field_that_is_read_only_takes_nothing_from_a_tab() -> None:
    app = mw.App("reads", public=None, components=None)
    heard: list[object] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def hear(s: mw.Session, value: object) -> None:
            heard.append(value)

        return ui.Page(
            ui.Input(value="a", key="line", read_only=True, on_change=hear, on_submit=hear),
            ui.Textarea(value="b", key="text", read_only=True, on_change=hear, on_submit=hear),
        )

    async with TestApp(app).open("/") as page:
        for node in ("line", "text"):
            for name in ("change", "submit"):
                with pytest.raises(LookupError, match="is read-only"):
                    await page.event(node, name, "theirs")
    assert heard == []


@pytest.mark.parametrize("off", ["read_only", "disabled"])
async def test_a_field_that_is_emptied_as_it_is_sent_says_so_once_it_is_off(off: str) -> None:
    class Asked(BaseModel):
        text: str = ""
        busy: bool = False

    app = mw.App("asks", state=Asked, public=None, components=None)
    asked: list[str] = []

    @app.page("/")
    def home(s: mw.Session[Asked]) -> ui.Component:
        def keep(s: mw.Session[Asked], text: str) -> None:
            s.state.text = text

        def ask(s: mw.Session[Asked], text: str) -> None:
            asked.append(text)
            s.state.busy = True

        return ui.Page(
            ui.Input(
                key="q",
                value=s.state.text,
                clear_on_submit=True,
                on_change=keep,
                on_submit=ask,
                **{off: s.state.busy},
            )
        )

    async with TestApp(app).open("/") as page:
        await page.event("q", "change", "Why?")
        await page.event("q", "submit", "Why?")
        assert page.state.busy
        # Right behind it comes the new value of the field, which is empty.
        await page.event("q", "change", "")
        assert (asked, page.state.text) == (["Why?"], "")
        # A text is still refused.
        with pytest.raises(LookupError, match=f"is {off.replace('_', '-')}"):
            await page.event("q", "change", "theirs")
        with pytest.raises(LookupError, match=f"is {off.replace('_', '-')}"):
            await page.event("q", "submit", "")

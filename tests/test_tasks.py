"""Tasks: sync and async work, progress into patches, cancellation, failure, ask."""

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from starlette.testclient import TestClient

import millwork as mw
from millwork import progress, ui


class State(BaseModel):
    run: Any = None
    partial: list[int] = []
    result: str | None = None
    asked: str | None = None
    confirmed: bool | None = None


def send(ws: Any, msg: dict[str, Any]) -> None:
    ws.send_text(json.dumps({"seq": 1, "msg": msg}))


def recv(ws: Any) -> dict[str, Any]:
    return json.loads(ws.receive_text())["msg"]


def hello(ws: Any) -> None:
    send(ws, {"type": "hello", "path": "/"})
    assert recv(ws)["type"] == "session"
    assert recv(ws)["type"] == "mount"


def drain_until(ws: Any, pred: Any, limit: int = 40) -> list[dict[str, Any]]:
    seen = []
    for _ in range(limit):
        m = recv(ws)
        seen.append(m)
        if pred(m):
            return seen
    raise AssertionError(f"not found in {seen}")


def slow_sync(n: int, pause: float = 0.01) -> str:
    p = progress()
    p.plan(["Lezen", "Rekenen"])
    with p.step("Lezen") as st:
        st.note(f"{n} items")
    with p.step("Rekenen"):
        for i in range(n):
            p.check()
            p.set((i + 1) / n, f"item {i + 1}")
            time.sleep(pause)
    return f"done {n}"


async def wipe(s: mw.Session[State], _: Any) -> None:
    s.state.result = "wiped"


def make_app(tmp_path: Path) -> mw.App:
    app = mw.App("t", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Button("sync", key="sync", on_click=start_sync),
            ui.Button("async", key="async", on_click=start_async),
            ui.Button("fail", key="fail", on_click=start_failing),
            ui.Button("cancel", key="cancel", on_click=lambda s, _: s.state.run.cancel()),
            ui.Button("wipe", key="wipe", confirm="Wipe it?", on_click=wipe),
            ui.Table(
                rows=[{"id": 1, "n": "a"}],
                key="t",
                row_actions=[
                    ui.MenuItem(id="rm", label="Remove", destructive=True, confirm="Remove?")
                ],
                on_action=lambda s, p: s.state.__setattr__("result", f"rm {p[1]}"),
            ),
            ui.Button("ask", key="ask", on_click=do_ask),
            ui.Button("confirm", key="confirm", on_click=do_confirm),
            ui.Progress(key="p", task=st.run) if st.run else None,
            ui.Steps(key="steps", task=st.run) if st.run else None,
            ui.Text(st.result or "", key="result"),
            ui.Text(str(st.partial), key="partial"),
            ui.Text(st.asked or "", key="asked"),
            ui.Text(str(st.confirmed), key="confirmed"),
        )

    async def start_sync(s: mw.Session[State], _: Any) -> None:
        s.state.run = s.task(slow_sync, 5, 0.04, label="Sync work")
        s.state.result = await s.state.run

    async def start_async(s: mw.Session[State], _: Any) -> None:
        async def work() -> str:
            p = progress()
            for i in range(50):
                s.state.partial.append(i)
                p.set(i / 50)
                await __import__("asyncio").sleep(0.01)
            return "never"

        s.state.run = s.task(work(), label="Async work", key="async", replace=True)

    async def start_failing(s: mw.Session[State], _: Any) -> None:
        def boom() -> None:
            raise ValueError("kaput")

        s.state.run = s.task(boom, label="Breaking")

    async def do_ask(s: mw.Session[State], _: Any) -> None:
        class Answer(BaseModel):
            name: str

        answer = await s.ask(ui.Dialog(ui.Form(Answer, key="f"), title="Who?"))
        s.state.asked = answer.name if answer else "closed"

    async def do_confirm(s: mw.Session[State], _: Any) -> None:
        s.state.confirmed = await s.confirm("Sure?", description="Really.")

    return app


def node_props(msgs: list[dict[str, Any]], node: str) -> list[dict[str, Any]]:
    out = []
    for m in msgs:
        if m.get("type") == "patch":
            for op in m["ops"]:
                if op["op"] == "set" and op["id"] == node:
                    out.append(op["props"])
                if op["op"] == "add" and op["node"]["id"] == node:
                    out.append(op["node"]["props"])
    return out


def test_sync_task_reports_progress_and_result(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        send(ws, {"type": "event", "node": "root/sync", "name": "click"})
        msgs = drain_until(
            ws,
            lambda m: any(
                op.get("id") == "root/result" and op.get("props", {}).get("content") == "done 5"
                for op in m.get("ops", [])
                if op["op"] == "set"
            ),
        )
        snapshots = [p["task"] for p in node_props(msgs, "root/p") if "task" in p]
        assert snapshots[0]["status"] == "running" and snapshots[0]["label"] == "Sync work"
        last = snapshots[-1]
        assert last["status"] == "done" and last["progress"] == 1.0 and last["message"] == "item 5"
        assert [s["label"] for s in last["steps"]] == ["Lezen", "Rekenen"]
        assert last["steps"][0]["status"] == "done" and last["steps"][0]["note"] == "5 items"
        assert last["steps"][1]["status"] == "done"


def test_cancel_keeps_partial_state_and_replace_dedupes(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        send(ws, {"type": "event", "node": "root/async", "name": "click"})
        drain_until(ws, lambda m: "root/p" in json.dumps(m))
        time.sleep(0.08)
        send(ws, {"type": "event", "node": "root/cancel", "name": "click"})
        msgs = drain_until(
            ws,
            lambda m: any(
                op.get("props", {}).get("task", {}).get("status") == "cancelled"
                for op in m.get("ops", [])
                if op["op"] == "set"
            ),
        )
        partial = [p["content"] for p in node_props(msgs, "root/partial") if "content" in p]
        assert partial and partial[-1] != "[]"
        session = next(iter(app.sessions.values()))
        assert session.state.run.status == "cancelled" and len(session.state.partial) > 0
        assert session.state.partial == list(range(len(session.state.partial)))
        # Starting again with the same key replaces the old task.
        send(ws, {"type": "event", "node": "root/async", "name": "click"})
        drain_until(ws, lambda m: "root/p" in json.dumps(m))
        send(ws, {"type": "event", "node": "root/async", "name": "click"})
        time.sleep(0.05)
        running = [t for t in session.tasks if t.status == "running"]
        assert len(running) == 1


def test_unobserved_failure_toasts(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        send(ws, {"type": "event", "node": "root/fail", "name": "click"})
        msgs = drain_until(ws, lambda m: m.get("type") == "command" and m.get("name") == "toast")
        toast = msgs[-1]["args"]
        assert toast["tone"] == "destructive"
        assert toast["message"] == "Breaking failed: Something went wrong."
        session = next(iter(app.sessions.values()))
        assert session.state.run.status == "failed" and session.state.run.error.type == "ValueError"


def test_ask_and_confirm(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)
        send(ws, {"type": "event", "node": "root/ask", "name": "click"})
        msgs = drain_until(
            ws,
            lambda m: any(
                op["op"] == "add" and "@ask" in op["node"]["id"] for op in m.get("ops", [])
            ),
        )
        dialog = next(
            op["node"]
            for op in msgs[-1]["ops"]
            if op["op"] == "add" and op["node"]["type"] == "Dialog"
        )
        form = next(
            op["node"]
            for op in msgs[-1]["ops"]
            if op["op"] == "add" and op["node"]["type"] == "Form"
        )
        assert dialog["props"]["open"] is True and dialog["props"]["on_close"] is True
        # While the ask is open, other handlers still run (the lock is released).
        send(ws, {"type": "event", "node": "root/confirm", "name": "click"})
        msgs = drain_until(
            ws,
            lambda m: any(
                op["op"] == "add" and op["node"]["props"].get("title") == "Sure?"
                for op in m.get("ops", [])
            ),
        )
        confirm_dialog = next(
            op["node"]
            for op in msgs[-1]["ops"]
            if op["op"] == "add" and op["node"]["props"].get("title") == "Sure?"
        )
        ok_button = next(
            op["node"]["id"]
            for op in msgs[-1]["ops"]
            if op["op"] == "add" and op["node"]["props"].get("label") == "OK"
        )
        send(ws, {"type": "event", "node": ok_button, "name": "click"})
        drain_until(
            ws,
            lambda m: any(
                op.get("id") == "root/confirmed" and op.get("props", {}).get("content") == "True"
                for op in m.get("ops", [])
                if op["op"] == "set"
            ),
        )
        assert confirm_dialog["id"] != dialog["id"]
        # A form submit inside the ask answers it with a validated model.
        send(
            ws, {"type": "event", "node": form["id"], "name": "submit", "payload": {"name": "Ada"}}
        )
        msgs = drain_until(
            ws,
            lambda m: any(
                op.get("id") == "root/asked" and op.get("props", {}).get("content") == "Ada"
                for op in m.get("ops", [])
                if op["op"] == "set"
            ),
        )
        assert any(
            op["op"] == "remove" and op["id"] == dialog["id"]
            for m in msgs
            for op in m.get("ops", [])
        )
        # Closing answers None.
        send(ws, {"type": "event", "node": "root/ask", "name": "click"})
        msgs = drain_until(
            ws,
            lambda m: any(
                op["op"] == "add" and op["node"]["type"] == "Dialog" for op in m.get("ops", [])
            ),
        )
        dialog2 = next(
            op["node"]
            for op in msgs[-1]["ops"]
            if op["op"] == "add" and op["node"]["type"] == "Dialog"
        )
        send(ws, {"type": "event", "node": dialog2["id"], "name": "close"})
        drain_until(
            ws,
            lambda m: any(
                op.get("id") == "root/asked" and op.get("props", {}).get("content") == "closed"
                for op in m.get("ops", [])
                if op["op"] == "set"
            ),
        )


def test_button_confirm_and_destructive_action_ask_first(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        hello(ws)

        def dialog_with(title: str) -> tuple[str, str]:
            msgs = drain_until(
                ws,
                lambda m: any(
                    op["op"] == "add" and op["node"]["props"].get("title") == title
                    for op in m.get("ops", [])
                ),
            )
            labels = {
                op["node"]["props"].get("label"): op["node"]["id"]
                for op in msgs[-1]["ops"]
                if op["op"] == "add" and op["node"]["type"] == "Button"
            }
            return labels["OK"], labels["Cancel"]

        # Cancel: the handler never runs; the dialog goes away.
        send(ws, {"type": "event", "node": "root/wipe", "name": "click"})
        ok, cancel = dialog_with("Wipe it?")
        send(ws, {"type": "event", "node": cancel, "name": "click"})
        drain_until(
            ws,
            lambda m: any(op["op"] == "remove" and "@ask" in op["id"] for op in m.get("ops", [])),
        )
        assert app.sessions and next(iter(app.sessions.values())).state.result is None
        # OK: the handler runs after the answer.
        send(ws, {"type": "event", "node": "root/wipe", "name": "click"})
        ok, cancel = dialog_with("Wipe it?")
        send(ws, {"type": "event", "node": ok, "name": "click"})
        drain_until(ws, lambda m: next(iter(app.sessions.values())).state.result == "wiped")
        # A row action with a confirm asks it, as a destructive dialog for a destructive item.
        send(ws, {"type": "event", "node": "root/t", "name": "action", "payload": ["rm", 1]})
        ok, cancel = dialog_with("Remove?")
        send(ws, {"type": "event", "node": ok, "name": "click"})
        drain_until(ws, lambda m: next(iter(app.sessions.values())).state.result == "rm 1")


async def test_parallel_steps_stay_siblings_and_a_timeout_stops_the_worker(tmp_path: Path) -> None:
    import asyncio

    from millwork.testing import TestApp

    app = mw.App("ps", state=State, public=None, bundle_dir=tmp_path)
    ticks: list[int] = []

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("go", key="go", on_click=go), ui.Button("slow", key="slow", on_click=slow)
        )

    async def council() -> None:
        p = progress()

        async def model(name: str) -> None:
            with p.step(name):
                await asyncio.sleep(0.01)
                with p.step(f"{name} child"):
                    p.log("line")

        with p.step("council"):
            await asyncio.gather(model("a"), model("b"))

    async def go(s: mw.Session[State], _: Any) -> None:
        s.state.run = s.task(council(), label="Council")

    def grind() -> None:
        p = progress()
        for i in range(100):
            p.check()
            ticks.append(i)
            time.sleep(0.01)

    async def slow(s: mw.Session[State], _: Any) -> None:
        s.state.run = s.task(grind, label="Grind", timeout=0.05)

    # The timeout is a failure nobody awaits, which a strict harness would raise.
    async with TestApp(app, strict=False).open("/") as page:
        await page.click("go")
        task = page.state.run
        assert task.ok
        [root] = task.steps
        assert root.label == "council" and sorted(c.label for c in root.children) == ["a", "b"]
        for child in root.children:
            assert [g.label for g in child.children] == [f"{child.label} child"]
            assert child.children[0].lines == ["line"] and child.status == "done"

        await page.click("slow")
        task = page.state.run
        assert task.status == "failed" and task.cancelled and task.error.type == "TimeoutError"
        # That it ran out of time is the task's to say, and the person is told.
        assert page.toasts == ["Grind failed: task 'Grind' exceeded 0.05 s"]
        await asyncio.sleep(0.03)
        n = len(ticks)
        await asyncio.sleep(0.1)  # the thread is the thing under test: it stopped at its check
        assert len(ticks) == n and n < 100


async def test_the_words_of_an_exception_the_work_did_not_mean_stay_with_the_app() -> None:
    from millwork.testing import TestApp

    class Run(BaseModel):
        job: mw.Task | None = None

    def make(debug: bool) -> mw.App:
        app = mw.App("read", state=Run, public=None, debug=debug)

        async def read() -> None:
            raise OSError("no route to db-7.internal")

        def start(s: mw.Session[Run], _: Any) -> None:
            s.state.job = s.task(read, label="Read")

        @app.page("/")
        def home(s: mw.Session[Run]) -> ui.Component:
            job = s.state.job
            return ui.Page(
                ui.Button("go", key="go", on_click=start),
                ui.Progress(task=job, key="bar") if job else None,
            )

        return app

    async with TestApp(make(debug=False), strict=False).open("/") as page:
        await page.click("go")
        # The page and the toast have the theme's line.
        assert page.tree["root/bar"].props["task"]["error"] == {
            "type": "Error",
            "message": "Something went wrong.",
        }
        assert page.toasts == ["Read failed: Something went wrong."]
        # The app reads what was raised.
        error = page.state.job.error
        assert (error.type, error.message) == ("OSError", "no route to db-7.internal")
    # In debug mode the person at the page is the developer.
    async with TestApp(make(debug=True), strict=False).open("/") as page:
        await page.click("go")
        assert page.tree["root/bar"].props["task"]["error"] == {
            "type": "OSError",
            "message": "no route to db-7.internal",
        }
        assert page.toasts == ["Read failed: no route to db-7.internal"]


async def test_a_wait_that_ran_out_inside_the_work_is_the_works_own_failure() -> None:
    from millwork.testing import TestApp

    class Run(BaseModel):
        job: mw.Task | None = None

    app = mw.App("wait", state=Run, public=None)

    async def fetch() -> None:
        raise TimeoutError("no answer from the archive")

    async def wait() -> None:
        await asyncio.wait_for(asyncio.Event().wait(), 0.01)

    @app.page("/")
    def home(s: mw.Session[Run]) -> ui.Component:
        return ui.Page(
            ui.Button("go", key="go", on_click=start),
            ui.Button("timed", key="timed", on_click=timed),
            ui.Button("wait", key="wait", on_click=waits),
        )

    def start(s: mw.Session[Run], _: Any) -> None:
        s.state.job = s.task(fetch, label="Fetch")

    def timed(s: mw.Session[Run], _: Any) -> None:
        s.state.job = s.task(fetch, label="Fetch", timeout=60)

    def waits(s: mw.Session[Run], _: Any) -> None:
        s.state.job = s.task(wait, label="Wait", timeout=60)

    async with TestApp(app, strict=False).open("/") as page:
        # With no time of its own to run out of, and with time left.
        for button in ("go", "timed"):
            await page.click(button)
            assert page.state.job.error.message == "no answer from the archive"
            assert not page.state.job.cancelled
        assert page.toasts == ["Fetch failed: Something went wrong."] * 2
        # A wait of the work's own that ran out is not the task's either.
        await page.click("wait")
        assert page.state.job.error.type == "TimeoutError" and not page.state.job.cancelled
        assert "exceeded" not in page.state.job.error.message
        assert page.toasts[-1] == "Wait failed: Something went wrong."


async def test_a_task_may_live_in_a_state_model(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    class Holder(BaseModel):
        job: mw.Task | None = None

    app = mw.App("th", state=Holder, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[Holder]) -> ui.Component:
        return ui.Page(ui.Button("go", key="go", on_click=start))

    def start(s: mw.Session[Holder], _: Any) -> None:
        s.state.job = s.task(lambda: 1, label="One")

    async with TestApp(app).open("/") as page:
        await page.click("go")
        assert page.state.job is not None and page.state.job.ok
        dumped = json.loads(page.state.model_dump_json())
        assert dumped["job"]["label"] == "One" and dumped["job"]["status"] == "done"
    with pytest.raises(ValueError):
        Holder(job="not a task")  # type: ignore[arg-type]


async def test_a_task_cancelled_as_it_starts_still_ends(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    app = mw.App("c", public=None, bundle_dir=tmp_path)
    ran: list[str] = []
    told: list[str] = []

    async def work() -> None:
        ran.append("work")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("home", key="t"))

    async with TestApp(app).open("/") as page:
        s = page.session
        # Started and cancelled in one breath, before it ran a line: it is
        # cancelled all the same, and whoever waits on it hears so at once
        # instead of waiting for good.
        task = s.task(work, label="work", on_done=lambda s, t: told.append(t.status))
        given = s.task(work(), label="given")
        task.cancel()
        given.cancel()
        await asyncio.sleep(0.01)
        assert (task.status, given.status) == ("cancelled", "cancelled") and task.done
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(task.future), 1)
        await page.settle()
        assert ran == [] and told == ["cancelled"]


async def test_a_failure_the_handler_awaits_is_no_error_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from millwork.testing import TestApp

    class Outcome(BaseModel):
        said: str = ""

    app = mw.App("quiet", state=Outcome, public=None, bundle_dir=tmp_path)

    def broken() -> None:
        raise ValueError("this file has a password")

    async def handled(s: mw.Session[Outcome], _: Any) -> None:
        try:
            await s.task(broken, label="Parse")
        except ValueError as exc:
            s.state.said = f"handled: {exc}"

    def left(s: mw.Session[Outcome], _: Any) -> None:
        s.task(broken, label="Parse")

    def watched(s: mw.Session[Outcome], _: Any) -> None:
        s.task(broken, label="Parse", on_done=lambda s, task: None)

    @app.page("/")
    def home(s: mw.Session[Outcome]) -> ui.Component:
        return ui.Page(
            ui.Button("handled", key="handled", on_click=handled),
            ui.Button("left", key="left", on_click=left),
            ui.Button("watched", key="watched", on_click=watched),
        )

    async with TestApp(app, strict=False).open("/") as page:
        with caplog.at_level("INFO", logger="millwork.tasks"):
            await page.click("handled")
        assert page.state.said == "handled: this file has a password"
        told = [r for r in caplog.records if r.name == "millwork.tasks"]
        # One line that says what happened, with no traceback: the app dealt with it.
        assert [(r.levelname, r.exc_info) for r in told] == [("INFO", None)]
        assert "ValueError: this file has a password" in told[0].getMessage()
        caplog.clear()
        with caplog.at_level("INFO", logger="millwork.tasks"):
            await page.click("left")
        told = [r for r in caplog.records if r.name == "millwork.tasks"]
        # A failure nobody awaits is an error, with where it came from.
        assert [r.levelname for r in told] == ["ERROR"] and told[0].exc_info
        caplog.clear()
        with caplog.at_level("INFO", logger="millwork.tasks"):
            await page.click("watched")
        told = [r for r in caplog.records if r.name == "millwork.tasks"]
        # So is one that only has an on_done: that handler gets the task and
        # what it says went wrong, and nothing of where.
        assert [r.levelname for r in told] == ["ERROR"] and told[0].exc_info


async def test_work_that_raises_failed_ends_its_task_as_failed_in_one_line_of_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from millwork.testing import TestApp

    class Outcome(BaseModel):
        said: list[str] = []

    app = mw.App("expected", state=Outcome, public=None, bundle_dir=tmp_path)

    def in_a_thread() -> None:
        raise mw.Failed("line 3 is not JSON")

    async def on_the_loop() -> None:
        try:
            int("three")
        except ValueError as exc:
            raise mw.Failed("three is no number") from exc

    def ended(s: mw.Session[Outcome], task: mw.Task[None]) -> None:
        assert task.error is not None
        s.state.said.append(f"{task.status}: {task.error.type}: {task.error.message}")

    def watched(s: mw.Session[Outcome], _: Any) -> None:
        s.task(in_a_thread, label="Read", on_done=ended)

    def left(s: mw.Session[Outcome], _: Any) -> None:
        s.task(on_the_loop, label="Count")

    async def awaited(s: mw.Session[Outcome], _: Any) -> None:
        try:
            await s.task(in_a_thread, label="Read")
        except mw.Failed as exc:
            s.state.said.append(f"caught: {exc}")

    @app.page("/")
    def home(s: mw.Session[Outcome]) -> ui.Component:
        return ui.Page(
            ui.Button("watched", key="watched", on_click=watched),
            ui.Button("left", key="left", on_click=left),
            ui.Button("awaited", key="awaited", on_click=awaited),
        )

    def told() -> list[tuple[str, Any, str]]:
        return [
            (r.levelname, r.exc_info, r.getMessage())
            for r in caplog.records
            if r.name == "millwork.tasks"
        ]

    # A strict harness raises for a failure nobody dealt with, and these are none.
    async with TestApp(app).open("/") as page:
        with caplog.at_level("INFO", logger="millwork.tasks"):
            await page.click("watched")
        assert page.state.said == ["failed: Failed: line 3 is not JSON"]
        assert page.toasts == []
        [(level, where, line)] = told()
        assert (level, where) == ("INFO", None) and line.endswith("failed: line 3 is not JSON")
        caplog.clear()
        # Nobody watches this one: the person is told, and the log is the same.
        with caplog.at_level("INFO", logger="millwork.tasks"):
            await page.click("left")
        assert page.toasts == ["Count failed: three is no number"]
        [(level, where, line)] = told()
        assert (level, where) == ("INFO", None) and line.endswith("failed: three is no number")
        caplog.clear()
        with caplog.at_level("INFO", logger="millwork.tasks"):
            await page.click("awaited")
        assert page.state.said[-1] == "caught: line 3 is not JSON"
        assert [(level, where) for level, where, _ in told()] == [("INFO", None)]


async def test_what_work_in_a_thread_reported_before_it_raised_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from millwork.tasks import Reporter
    from millwork.testing import TestApp

    class Held(BaseModel):
        run: mw.Task | None = None

    app = mw.App("reports", state=Held, public=None, bundle_dir=tmp_path)

    def read() -> None:
        p = mw.progress()
        p.set(0.5, "reading line 3")
        with p.step("Parse"):
            raise mw.Failed("line 3 is not JSON")

    def start(s: mw.Session[Held], _: Any) -> None:
        s.state.run = s.task(read, label="Read", on_done=lambda s, task: None)

    @app.page("/")
    def home(s: mw.Session[Held]) -> ui.Component:
        return ui.Page(ui.Button("start", key="start", on_click=start))

    # The loop may hear that the thread is done before it runs what the
    # thread handed over. Here it always does: a report is held back a moment.
    loop = asyncio.get_running_loop()
    at_once = loop.call_soon_threadsafe

    def late(callback: Any, *args: Any, **kwargs: Any) -> Any:
        if getattr(callback, "__func__", None) is Reporter._handed_over:
            return at_once(lambda: loop.call_later(0.05, callback, *args))
        return at_once(callback, *args, **kwargs)

    monkeypatch.setattr(loop, "call_soon_threadsafe", late)
    async with TestApp(app).open("/") as page:
        await page.click("start")
        task = page.state.run
        assert task.status == "failed" and task.error.message == "line 3 is not JSON"
        assert (task.progress, task.message) == (0.5, "reading line 3")
        assert [(step.label, step.status) for step in task.steps] == [("Parse", "failed")]


async def test_what_a_handler_did_shows_while_it_waits_for_its_task(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    class Upload(BaseModel):
        said: str = "idle"

    app = mw.App("waits", state=Upload, public=None, bundle_dir=tmp_path)
    release = asyncio.Event()
    drawn = asyncio.Event()

    async def read() -> str:
        await release.wait()
        return "read"

    async def start(s: mw.Session[Upload], _: Any) -> None:
        s.state.said = "reading"
        s.state.said = await s.task(read, label="Read")

    @app.page("/")
    def home(s: mw.Session[Upload]) -> ui.Component:
        if s.state.said == "reading":
            drawn.set()
        return ui.Page(ui.Text(s.state.said, key="said"), ui.Button("Go", key="go", on_click=start))

    async with TestApp(app).open("/") as page:
        pressed = asyncio.ensure_future(page.click("go"))
        # The task has not ended, and the page is drawn with what the
        # handler set before it began to wait. That drawing is waited for
        # and not a number of short sleeps: where the clock is coarse, as on
        # Windows before Python 3.13, a sleep shorter than one tick of it
        # is over at once while the loop has other work.
        await asyncio.wait_for(drawn.wait(), 5)
        assert "reading" in page.text()
        release.set()
        await pressed
        assert "read" in page.text() and "reading" not in page.text()


async def test_a_handler_that_keeps_its_turn_for_long_is_warned_about(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import sys

    from millwork.testing import TestApp

    # The module, which the package's name for the function ``mw.session`` hides.
    monkeypatch.setattr(sys.modules["millwork.session"], "SLOW_HANDLER_MS", 45)
    app = mw.App("slow", public=None, bundle_dir=tmp_path)

    async def nap() -> None:
        await asyncio.sleep(0.15)

    def blocks(s: mw.Session, _: Any) -> None:
        time.sleep(0.15)
        s.toast("done")

    async def holds(s: mw.Session, _: Any) -> None:
        await asyncio.to_thread(time.sleep, 0.15)
        s.toast("done")

    async def lends(s: mw.Session, _: Any) -> None:
        await s.task(nap, label="Nap")
        s.toast("done")

    async def asks(s: mw.Session, _: Any) -> None:
        await s.confirm("Sure?")
        s.toast("done")

    def quick(s: mw.Session, _: Any) -> None:
        s.toast("done")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            *[
                ui.Button(f.__name__, key=f.__name__, on_click=f)
                for f in (blocks, holds, lends, asks, quick)
            ]
        )

    async with TestApp(app).open("/") as page:
        with caplog.at_level("WARNING", logger="millwork.session"):
            for name in ("blocks", "holds", "lends", "quick"):
                await page.click(name)
            await page.click("asks")
            await asyncio.sleep(0.15)
            await page.answer(True)
        slow = sorted(key for key in page.session._warned if key.startswith("slow-handler:"))
        # A wait on a task or on the person is no time the handler held the page.
        assert slow == [
            "slow-handler:the click handler on root/blocks",
            "slow-handler:the click handler on root/holds",
        ]
        told = [r.getMessage() for r in caplog.records if "ran for" in r.getMessage()]
        assert len(told) == 2 and "result = await s.task(work)" in told[0]

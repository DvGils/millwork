"""millwork.testing: a session driven without a socket, observed on its wire."""

import asyncio
import datetime as dt
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field, model_validator

import millwork as mw
from millwork import progress, ui
from millwork.protocol import Event
from millwork.testing import TestApp


class Settings(BaseModel):
    project_name: str = Field(min_length=2)
    trap: bool = True
    attachment: mw.FileRef | None = None


class State(BaseModel):
    count: int = 0
    settings: Settings | None = None
    selected: list[int] = []
    uploaded: list[str] = []
    run: Any = None
    confirmed: bool | None = None
    asked: str | None = None
    connected: bool = False


def work(n: int) -> str:
    p = progress()
    for i in range(n):
        p.set((i + 1) / n, f"step {i + 1}")
    return f"done {n}"


def make_app(tmp_path: Path) -> mw.App:
    app = mw.App("t", state=State, public=None, bundle_dir=tmp_path, files=mw.Files(tmp_path))

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Text(f"count {st.count}", key="count"),
            ui.Button("more", key="more", on_click=more),
            ui.Button("wipe", key="wipe", confirm="Wipe?", on_click=wipe),
            ui.Button("ask", key="ask", on_click=ask_name),
            ui.Button("run", key="run", on_click=lambda s, _: s.task(work, 3, label="Work")),
            ui.Form(Settings, key="settings", on_submit=save, disabled=not st.connected),
            ui.Table(
                rows=[{"id": 1, "n": "a"}, {"id": 2, "n": "b"}],
                key="rows",
                selection="rows",
                selected=st.selected,
                on_select=lambda s, keys: s.state.__setattr__("selected", keys),
                row_actions=[ui.MenuItem(id="rm", label="Remove")],
                on_action=lambda s, p: s.toast(f"removed {p[1]}"),
            ),
            ui.FileUpload(key="up", accept=[".txt"], on_upload=uploaded),
            ui.Chat(key="chat", on_message=reply),
            ui.Text(f"answer {st.asked}", key="answer"),
            ui.Text("saved" if st.settings else "unsaved", key="saved"),
        )

    @home.connect
    async def connect(s: mw.Session[State]) -> None:
        s.state.connected = True

    @app.page("/other", public=True)
    def other(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("elsewhere", key="where"))

    return app


async def more(s: mw.Session[State], _: Any) -> None:
    s.state.count += 1


async def wipe(s: mw.Session[State], _: Any) -> None:
    s.state.count = -1


async def ask_name(s: mw.Session[State], _: Any) -> None:
    class Name(BaseModel):
        name: str = Field(min_length=2)

    answer = await s.ask(ui.Dialog(ui.Form(Name, key="q"), title="Name?"))
    s.state.asked = answer.name if answer else "none"


async def save(s: mw.Session[State], value: Settings) -> None:
    if value.project_name == "taken":
        raise ui.FormIssues([("/project_name", "already used")])
    s.state.settings = value


async def uploaded(s: mw.Session[State], refs: list[mw.FileRef]) -> None:
    s.state.uploaded = [r.name for r in refs]


async def reply(s: mw.Session[State], turn: mw.ChatTurn) -> None:
    async with turn.reply() as r:
        await r.text(f"you said {turn.text}")


async def test_open_click_and_patch(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with TestApp(app).open("/") as page:
        assert page.state.connected is True
        assert page.find("count").props["content"] == "count 0"
        assert page.messages[0].type == "session" and page.messages[1].type == "mount"
        await page.click(page.find("more"))
        assert page.find("count").props["content"] == "count 1"
        patch = page.last_patch
        assert patch is not None and any(
            op.op == "set" and op.id.endswith("/count") for op in patch.ops
        )
        assert page.find(ui.Button).type == "Button" and len(page.find_all(ui.Button)) == 4
        with pytest.raises(LookupError):
            page.find("nope")
    assert app.sessions == {}


async def test_a_test_sees_one_drawing_for_what_happened_before_it_settles(
    tmp_path: Path,
) -> None:
    # A served session draws as a handler ends. A test's waits for the test
    # to settle, so what a test sees is the same on a fast machine and a
    # slow one.
    async with TestApp(make_app(tmp_path)).open("/") as page:
        assert page.session.answers_at_once is False
        before = len(page.patches)
        for keys in ([1], [1, 2], [2]):
            page.session.event(Event(node="root/rows", name="select", payload=keys))
        await page.settle()
        assert page.state.selected == [2]
        assert len(page.patches) == before + 1


async def test_state_skips_connect_and_navigate(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with TestApp(app).open("/", state=State(count=7)) as page:
        assert page.state.connected is False and "count 7" in page.text()
        await page.navigate("/other")
        assert page.find("where").props["content"] == "elsewhere"
        assert page.commands[-1].name == "navigate" and page.commands[-1].args["path"] == "/other"


async def test_form_table_upload_and_download(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / "b.bin").write_bytes(b"\x00\x01")
    async with TestApp(app).open("/") as page:
        form = page.find(ui.Form)
        await page.submit(form, {"project_name": "x"})
        assert page.commands[-1].name == "form_issues"
        assert page.commands[-1].args["issues"][0]["pointer"] == "/project_name"
        assert page.state.settings is None
        ref = await page.upload(form, tmp_path / "a.txt", field="/attachment")
        await page.submit(form, Settings(project_name="fine", attachment=ref))
        assert page.state.settings is not None
        assert page.state.settings.attachment is not None
        assert page.state.settings.attachment.path.read_text() == "hello"
        assert page.find("saved").props["content"] == "saved"

        table = page.find(ui.Table)
        assert table.rows[1]["n"] == "b"
        await page.select(table, [2])
        assert page.state.selected == [2]
        await page.action(table, "rm", 2)
        assert page.toasts[-1] == "removed 2"

        await page.upload("up", tmp_path / "a.txt")
        assert page.state.uploaded == ["a.txt"]
        with pytest.raises(mw.files.Reject):
            await page.upload("up", tmp_path / "b.bin")


async def test_task_ask_confirm_and_chat(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    async with TestApp(app).open("/") as page:
        await page.click("run")
        task = page.session.tasks[-1]
        assert task.ok and task.result == "done 3"
        assert task.progress == 1.0

        # A confirm leaves the handler waiting; the test answers it.
        await page.click("wipe")
        assert page.state.count == 0 and page.find(ui.Dialog).props["title"] == "Wipe?"
        await page.answer(False)
        assert page.state.count == 0 and not page.find_all(ui.Dialog)
        await page.click("wipe")
        await page.answer(True)
        assert page.state.count == -1

        await page.click("ask")
        assert page.find(ui.Dialog).props["title"] == "Name?"
        await page.answer({"name": "A"})  # too short: the ask stays open
        assert page.commands[-1].name == "form_issues" and page.find_all(ui.Dialog)
        await page.answer({"name": "Ada"})
        assert page.state.asked == "Ada" and page.find("answer").props["content"] == "answer Ada"
        await page.click("ask")
        await page.answer(None)
        assert page.state.asked == "none"

        await page.send("chat", "hi")
        kinds = [c["type"] for c in page.stream]
        assert kinds[0] == "start" and "text-delta" in kinds and kinds[-1] == "finish"
        assert "".join(c.get("delta", "") for c in page.stream) == "you said hi"
        messages = page.find("chat").props["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]


async def test_settle_leaves_delayed_tasks_and_tasks_waiting_on_the_user(tmp_path: Path) -> None:
    app = mw.App("st", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("later", key="later", on_click=later),
            ui.Button("ask", key="ask", on_click=asker),
        )

    async def later(s: mw.Session[State], _: Any) -> None:
        s.state.run = s.later(600, lambda: None)

    async def asker(s: mw.Session[State], _: Any) -> None:
        async def work() -> None:
            s.state.confirmed = await s.confirm("Go?")

        s.state.run = s.task(work(), label="asking")

    async with TestApp(app).open("/") as page:
        await page.click("later")
        assert page.state.run.status == "pending"
        await page.click("ask")
        assert page.find(ui.Dialog).props["title"] == "Go?"
        await page.answer(True)
        assert page.state.confirmed is True and page.state.run.ok


async def test_menu_items_confirm_everywhere(tmp_path: Path) -> None:
    app = mw.App("m", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.DropdownMenu(
                key="menu",
                trigger=ui.Button("More"),
                items=[
                    ui.MenuItem(id="rm", label="Remove", destructive=True),
                    ui.MenuItem(id="archive", label="Archive", confirm="Archive the file?"),
                    ui.MenuItem(id="open", label="Open"),
                ],
                on_select=lambda s, item: s.state.__setattr__("asked", item),
            ),
            ui.Table(
                rows=[{"id": 1}],
                key="rows",
                row_actions=[
                    ui.MenuItem(id="rm", label="Remove", destructive=True, confirm="Drop row?")
                ],
                on_action=lambda s, p: s.state.__setattr__("asked", f"row {p[1]}"),
            ),
        )

    async with TestApp(app).open("/") as page:
        # A destructive look asks nothing by itself; a confirm does.
        await page.event("menu", "select", "rm")
        assert not page.find_all(ui.Dialog) and page.state.asked == "rm"
        await page.event("menu", "select", "archive")
        assert page.find(ui.Dialog).props["title"] == "Archive the file?"
        await page.answer(False)
        assert page.state.asked == "rm"
        await page.event("menu", "select", "archive")
        assert page.find(ui.Dialog).props["title"] == "Archive the file?"
        await page.answer(True)
        assert page.state.asked == "archive"
        await page.event("menu", "select", "open")
        assert not page.find_all(ui.Dialog) and page.state.asked == "open"
        await page.event("rows", "action", ["rm", 1])
        assert page.find(ui.Dialog).props["title"] == "Drop row?"
        await page.answer(True)
        assert page.state.asked == "row 1"


async def test_find_sees_a_keyed_component_in_a_slot(tmp_path: Path) -> None:
    app = mw.App("slot", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Card("body", footer=ui.Button("Import", key="import", on_click=more)))

    def more(s: mw.Session[State], _: Any) -> None:
        s.state.count += 1

    async with TestApp(app).open("/") as page:
        assert page.find("import").id == "root/0:Card/@footer"
        await page.click("import")
        assert page.state.count == 1


async def test_strict_harness_raises_what_the_app_raised(tmp_path: Path) -> None:
    app = mw.App("strict", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        if s.state.count > 1:
            raise RuntimeError("no page for that")
        return ui.Page(ui.Button("more", key="more", on_click=more))

    def more(s: mw.Session[State], _: Any) -> None:
        s.state.count += 1
        if s.state.count == 1:
            raise ValueError("the handler broke")

    with pytest.raises(ValueError, match="the handler broke") as caught:
        async with TestApp(app).open("/") as page:
            await page.click("more")
    assert any("click handler" in note for note in caught.value.__notes__)

    # Not strict: the failure stays in the log and on the page, as a running app has it.
    async with TestApp(app, strict=False).open("/") as page:
        await page.click("more")
        assert page.state.count == 1 and page.toasts == ["Something went wrong."]
        await page.click("more")
        assert [where for where, _ in page.failures] == [
            "the click handler on root/more",
            "the page function of /",
        ]
        assert isinstance(page.failures[1][1], RuntimeError)


async def test_a_page_that_fails_to_render_raises_in_the_test(tmp_path: Path) -> None:
    app = mw.App("strict2", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Button("x", on_click=lambda s: None))  # type: ignore[arg-type]

    with pytest.raises(TypeError, match=r"on_click takes a handler of \(session, payload\)"):
        async with TestApp(app).open("/"):
            pass


async def test_settle_skips_a_quiet_task_and_names_what_still_runs(tmp_path: Path) -> None:
    import asyncio

    app = mw.App("quiet", state=State, public=None, bundle_dir=tmp_path)
    changed = asyncio.Event()

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Text(f"count {s.state.count}", key="count"),
            ui.Button("loud", key="loud", on_click=loud),
        )

    def loud(s: mw.Session[State], _: Any) -> None:
        s.task(asyncio.sleep(30), label="sleep")

    @home.connect
    def follow(s: mw.Session[State]) -> None:
        s.task(watch(s), label="Following", quiet=True)

    async def watch(s: mw.Session[State]) -> None:
        while True:
            await changed.wait()
            changed.clear()
            s.state.count += 1
            s.refresh()

    async with TestApp(app).open("/") as page:
        assert page.find("count").props["content"] == "count 0"
        changed.set()
        await page.settle()
        assert page.find("count").props["content"] == "count 1"
        # A loud task is waited for, so the click is dispatched without settling.
        from millwork.protocol import Event

        session = page.session
        session.event(Event(node=page.find("loud").id, name="click"))
        with pytest.raises(RuntimeError, match="did not settle in 0.2 s; still running: task "):
            await page.settle(timeout=0.2)
        page.session.tasks[-1].cancel()
        await page.settle()


async def test_a_toast_action_can_be_pressed(tmp_path: Path) -> None:
    app = mw.App("toast", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Button("delete", key="delete", on_click=delete))

    def delete(s: mw.Session[State], _: Any) -> None:
        s.state.count -= 1
        s.toast(
            "Deleted.", action=("Undo", lambda s, _: setattr(s.state, "count", s.state.count + 1))
        )

    async with TestApp(app).open("/") as page:
        await page.click("delete")
        assert page.state.count == -1
        await page.toast_action("Undo")
        assert page.state.count == 0
        with pytest.raises(LookupError, match="no toast with a 'Redo' button"):
            await page.toast_action("Redo")


async def test_a_failed_task_is_reported_and_a_toast_button_presses_once(tmp_path: Path) -> None:
    app = mw.App("fail", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("boom", key="boom", on_click=boom),
            ui.Button("delete", key="delete", on_click=delete),
        )

    def boom(s: mw.Session[State], _: Any) -> None:
        s.task(explode, label="Explode")  # not awaited: the failure is nobody's but the task's

    def explode() -> None:
        raise ValueError("the task broke")

    def delete(s: mw.Session[State], _: Any) -> None:
        s.toast("Deleted.", action=("Undo", lambda s, _: setattr(s.state, "count", 1)))

    with pytest.raises(ValueError, match="the task broke") as caught:
        async with TestApp(app).open("/") as page:
            await page.click("boom")
    assert any("the task 'Explode'" in note for note in caught.value.__notes__)

    async with TestApp(app, strict=False).open("/") as page:
        await page.click("boom")
        assert page.toasts == ["Explode failed: Something went wrong."]
        assert [where for where, _ in page.failures] == ["the task 'Explode'"]
        await page.click("delete")
        await page.toast_action("Undo")
        assert page.state.count == 1
        with pytest.raises(LookupError, match="already pressed"):
            await page.toast_action("Undo")


async def test_a_click_on_a_download_downloads_and_text_skips_choices(tmp_path: Path) -> None:
    app = mw.App("dl", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Download(label="Report", filename="report.csv", content="a,b\n", key="dl"),
            ui.Text("Quarterly numbers", variant="heading", align="center", tone="muted"),
            ui.Button("Go", variant="outline", size="sm", key="go", on_click=lambda s, _: None),
        )

    async with TestApp(app).open("/") as page:
        await page.click("dl")
        assert [c.name for c in page.commands] == ["download"]
        assert page.commands[0].args["filename"] == "report.csv"
        text = page.text()
        assert "Quarterly numbers" in text and "Report" in text and "Go" in text
        for choice in ("heading", "center", "muted", "outline", "sm"):
            assert choice not in text.split("\n"), choice


async def test_a_download_waits_for_content_that_an_async_function_makes(tmp_path: Path) -> None:
    app = mw.App("dl", state=State, public=None, bundle_dir=tmp_path)

    async def export() -> bytes:
        await asyncio.sleep(0)
        return b"a,b\n"

    async def broken() -> bytes:
        raise RuntimeError("no rows")

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Download(label="Report", filename="report.csv", content=export, key="dl"),
            ui.Download(label="Broken", filename="broken.csv", content=broken, key="bad"),
        )

    async with TestApp(app).open("/") as page:
        await page.click("dl")
        (sent,) = page.commands
        assert sent.name == "download" and sent.args["filename"] == "report.csv"
        assert page.session.files.get(sent.args["id"]).path.read_bytes() == b"a,b\n"
        # One that fails says what a download that fails says.
        with pytest.raises(RuntimeError, match="no rows"):
            await page.click("bad")
        page.failures.clear()
        assert [c.name for c in page.commands] == ["download", "toast"]
        assert [n.message for n in page.notices] == ["The download failed."]
        # A handler awaits what it downloads, and is told so when it did not.
        with pytest.raises(TypeError, match="A handler awaits it first"):
            page.session.download("late.csv", export)


async def test_a_path_that_a_route_of_the_app_serves_is_the_browsers_to_ask_for(
    tmp_path: Path,
) -> None:
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.testclient import TestClient

    app = mw.App("routes", state=State, public=None, bundle_dir=tmp_path)

    async def answer(request: Any) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app.route("/raw/{name}", answer)
    app.route("/hooks/mail", answer, methods=["POST"])
    app.route("/both", answer, methods=["POST"])
    app.mount("/api", Starlette())

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Link(label="File", href="/raw/a.txt?v=2#top", key="file"),
            ui.Button("Docs", href="/api/docs", key="docs"),
            ui.Button("Later", on_click=lambda s, _: s.navigate("/raw/b.txt"), key="later"),
        )

    @app.page("/both")
    def both(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("A page next to a route that takes what is posted"))

    def asked(page: Any) -> list[dict[str, Any]]:
        return [c.args for c in page.commands if c.name == "load"]

    async with TestApp(app).open("/") as page:
        s = page.session
        # The session stays on its page, and the tab is told to ask for
        # the address itself, as it would for one that was typed.
        await page.click("file")
        await page.click("docs")
        await page.click("later")
        assert asked(page) == [
            {"path": "/raw/a.txt?v=2", "hash": "top"},
            {"path": "/api/docs"},
            {"path": "/raw/b.txt"},
        ]
        assert s.path == "/" and s.ready and "File" in page.text()
        # A route that takes no GET gives a browser that asks for its path
        # a page, the one that has the path or the one for a page that is
        # not there, and so it gives the session.
        await page.navigate("/both")
        assert s.path == "/both" and len(asked(page)) == 3
        # A path a browser would not ask for as it is written is no route's.
        unasked = ("/raw/../x", "/api/../../x", "/raw\\x", "//raw/x", "/api/%2e%2e/x")
        for path in ("/hooks/mail", *unasked):
            await page.navigate(path)
            assert "Page not found" in page.text() and len(asked(page)) == 3, path
        for path, served in {
            "/raw/a.txt": True,
            "/raw/a%20b.txt?x=1#y": True,
            "/api": False,
            "/api/": True,
            "/raw": False,
            "/raw/a/b": False,
            "/hooks/mail": False,
            "/_mw/health": False,
            "/public/x.svg": False,
            "https://example.com/raw/a": False,
        }.items():
            assert app.serves(path) is served, path
    # What a browser gets when it asks is what the session went by.
    with TestClient(app.asgi) as client:
        assert client.get("/raw/a.txt").text == "ok"
        assert client.get("/api/").status_code == 404 and "<html" not in client.get("/api/").text
        for path in ("/hooks/mail", "/api", "/raw"):
            answer = client.get(path, follow_redirects=False)
            assert answer.status_code in (404, 503), path


def test_a_route_behind_one_of_the_frameworks_own_is_not_the_browsers(tmp_path: Path) -> None:
    from starlette.responses import PlainTextResponse

    public = tmp_path / "public"
    public.mkdir()
    (public / "a.txt").write_text("a file")
    app = mw.App("shadow", public=public, bundle_dir=tmp_path)

    async def answer(request: Any) -> PlainTextResponse:
        return PlainTextResponse("never asked")

    app.route("/public/{name}", answer)
    app.route("/favicon.ico", answer)
    app.route("/files/{name}", answer)
    # The folder and the favicon are asked first, so these two routes are
    # never reached, and a session does not send a tab to them.
    assert not app.serves("/public/a.txt") and not app.serves("/favicon.ico")
    assert app.serves("/files/a.txt")


async def test_a_handler_that_ends_its_session_lets_the_close_hook_finish(tmp_path: Path) -> None:
    app = mw.App("end", state=State, public=None, bundle_dir=tmp_path)
    seen: list[str] = []

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Button("leave", key="leave", on_click=leave))

    @home.close
    async def closed(s: mw.Session[State]) -> None:
        seen.append("close started")
        await asyncio.sleep(0)
        seen.append("close finished")

    async def leave(s: mw.Session[State], _: Any) -> None:
        await s.end("Done here.")
        seen.append("handler went on")

    async def work(s: mw.Session[State]) -> None:
        await asyncio.sleep(0)
        await s.end("The work is done.")
        seen.append("work went on")

    # Nothing after the line that ends the session runs in the handler, and
    # the page's close hook runs to its end all the same.
    async with TestApp(app).open("/") as page:
        await page.click("leave")
        assert seen == ["close started", "close finished"]
        assert page.session.closed and page.session.gone.done()
        assert page.messages[-1].message == "Done here." and page.messages[-1].fatal

    # The same goes for a task that ends its session.
    seen.clear()
    async with TestApp(app).open("/") as page:
        task = page.session.task(work(page.session), label="Work")
        await page.settle()
        assert seen == ["close started", "close finished"]
        assert task.status == "cancelled"


async def test_a_close_hook_that_raises_fails_a_strict_test(tmp_path: Path) -> None:
    app = mw.App("hook", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("home"))

    @home.close
    def closed(s: mw.Session[State]) -> None:
        raise RuntimeError("close hook broke")

    with pytest.raises(RuntimeError, match="close hook broke") as caught:
        async with TestApp(app).open("/"):
            pass
    assert any("the close hook of /" in note for note in caught.value.__notes__)

    async with TestApp(app, strict=False).open("/") as page:
        pass
    assert [where for where, _ in page.failures] == ["the close hook of /"]


async def test_finding_inside_a_node_custom_components_and_menu_choices(tmp_path: Path) -> None:
    app = mw.App("f", state=State, public=None, bundle_dir=tmp_path, components=None)

    def card(name: str) -> ui.Component:
        return ui.Card(
            ui.Text(name, key="title"),
            key=name,
            footer=ui.Button(
                "Save", key="save", on_click=lambda s, _: setattr(s.state, "asked", name)
            ),
        )

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            card("first"),
            card("second"),
            ui.Custom("Gauge", key="gauge", props={"value": 3}),
            ui.Custom("Dial", ui.Text("inside", key="title")),
            ui.DropdownMenu(
                key="menu",
                trigger=ui.Button("More"),
                items=[
                    ui.MenuItem(id="open", label="Open"),
                    ui.MenuItem(id="archive", label="Archive it", confirm="Archive?"),
                    ui.MenuItem(id="locked", label="Locked", disabled=True),
                ],
                on_select=lambda s, item: setattr(s.state, "asked", item),
            ),
        )

    async with TestApp(app).open("/") as page:
        # Both cards have a "save" and a "title": the card to look in tells them apart.
        assert len(page.find_all("save")) == 2
        await page.click(page.find("save", within="second"))
        assert page.state.asked == "second"
        first = page.find("first")
        assert page.find("title", within=first).props["content"] == "first"
        assert [b.id for b in page.find_all(ui.Button, within=first)] == [
            page.find("save", within="first").id
        ]
        with pytest.raises(LookupError, match="no nope in 'first'"):
            page.find("nope", within="first")
        # A custom component is found by the class it is written with, and
        # its type is the name it goes by.
        assert [c.type for c in page.find_all(ui.Custom)] == ["Gauge", "Dial"]
        assert page.find(ui.Custom).props["value"] == 3
        dial = page.find_all(ui.Custom)[1]
        assert page.find("title", within=dial).props["content"] == "inside"
        # A menu choice, by id or by label, with the question an item asks first.
        await page.choose("menu", "open")
        assert page.state.asked == "open"
        await page.choose("menu", "Archive it")
        assert page.find(ui.Dialog).props["title"] == "Archive?"
        await page.answer(True)
        assert page.state.asked == "archive"
        with pytest.raises(LookupError, match="has no item 'nope'"):
            await page.choose("menu", "nope")
        with pytest.raises(LookupError, match="is disabled"):
            await page.choose("menu", "locked")
        assert page.state.asked == "archive"


async def test_confirm_buttons_speak_the_themes_language(tmp_path: Path) -> None:
    from millwork.theme import Theme

    app = mw.App(
        "c",
        state=State,
        public=None,
        bundle_dir=tmp_path,
        theme=Theme(strings={"ok": "Doe het", "cancel": "Laat maar"}),
    )

    async def own_words(s: mw.Session[State], _: Any) -> None:
        await s.confirm("Sure?", ok="Yes", cancel="No")

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Button("Wipe", key="wipe", confirm="Wipe it?", on_click=lambda s, _: None),
            ui.Button("Ask", key="ask", on_click=own_words),
        )

    async with TestApp(app).open("/") as page:
        await page.click("wipe")
        labels = [b.props["label"] for b in page.find_all(ui.Button, within=page.find(ui.Dialog))]
        assert labels == ["Laat maar", "Doe het"]
        # The question and its buttons are all the dialog adds to the text.
        assert set(page.text().split("\n")) == {"Ask", "Wipe", "Wipe it?", *labels}
        await page.answer(False)
        # Words given to the call win over the theme's.
        await page.click("ask")
        labels = [b.props["label"] for b in page.find_all(ui.Button, within=page.find(ui.Dialog))]
        assert labels == ["No", "Yes"]
        await page.answer(True)


async def test_finding_by_a_prop_and_asking_for_the_print_dialog(tmp_path: Path) -> None:
    app = mw.App("p", state=State, public=None, bundle_dir=tmp_path)

    def print_expanded(s: mw.Session[State], _: Any) -> None:
        s.state.count = 1
        s.print()

    @app.page("/other")
    def other(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Text("the other page", key="t"))

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Card(ui.Button("Delete", key="a", on_click=lambda s, _: None), title="First"),
            ui.Button("Go", href="/other", key="go"),
            ui.Button("Out", href="https://example.com", key="out"),
            ui.Link(label="Elsewhere", href="/other", key="link"),
            ui.Card(
                ui.Button("Delete", key="b", variant="destructive", on_click=lambda s, _: None),
                ui.Button("Print", on_click=print_expanded),
                ui.Text("expanded", key="x") if s.state.count else None,
                title="Second",
            ),
            ui.Select(options=["1", "2"], placeholder="Score", key="score"),
        )

    async with TestApp(app).open("/") as page:
        assert page.find(ui.Button, label="Print").props["label"] == "Print"
        assert len(page.find_all(ui.Button, label="Delete")) == 2
        assert page.find(ui.Button, label="Delete", variant="destructive").id.endswith("/b")
        assert page.find(ui.Select, placeholder="Score").id.endswith("/score")
        second = page.find(ui.Card, title="Second")
        assert page.find(ui.Button, label="Delete", within=second).id.endswith("/b")
        with pytest.raises(LookupError, match="no Button with label='Nope' on the page"):
            page.find(ui.Button, label="Nope")
        assert page.find_all(ui.Button, label="Delete", size="lg") == []
        # The dialog is asked for after the page was drawn again, so what
        # the handler changed first is on the page that prints.
        await page.click(page.find(ui.Button, label="Print"))
        assert [m.type for m in page.messages[-2:]] == ["patch", "command"]
        assert page.commands[-1].name == "print" and page.find_all("x")
        # A button that leaves the app does nothing to the session, and one
        # that goes to a page of the app takes the session there, like a link.
        await page.click("out")
        assert page.session.path == "/" and not page.failures
        await page.click("go")
        assert page.session.path == "/other"
        await page.navigate("/")
        await page.click("link")
        assert page.find("t").props["content"] == "the other page"


class Acts(BaseModel):
    box: bool = False
    held: list[bool] = []
    switch: bool = False
    refused: list[ui.RejectedFile] = []
    uploaded: list[str] = []
    clicks: int = 0
    hidden: bool = False
    tab: str = "a"
    heard: list[str] = []


class Note(BaseModel):
    text: str = ""
    file: mw.FileRef | None = None


def acting_app(tmp_path: Path) -> mw.App:
    app = mw.App("acts", state=Acts, public=None, bundle_dir=tmp_path, files=mw.Files(tmp_path))

    def uploaded(s: mw.Session[Acts], refs: list[mw.FileRef]) -> None:
        s.state.uploaded += [r.name for r in refs]

    def hear(what: str) -> Any:
        return lambda s, _: s.state.heard.append(what)

    @app.page("/")
    def home(s: mw.Session[Acts]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Checkbox(
                checked=st.box, on_change=lambda s, v: setattr(s.state, "box", v), key="box"
            ),
            # It keeps its own value, in the tab, for as long as it is on the page.
            None
            if st.hidden
            else ui.Checkbox(
                default_checked=True, on_change=lambda s, v: s.state.held.append(v), key="held"
            ),
            ui.Button(
                "hide", key="hide", on_click=lambda s, _: setattr(s.state, "hidden", not st.hidden)
            ),
            ui.Switch(
                checked=st.switch, on_change=lambda s, v: setattr(s.state, "switch", v), key="sw"
            ),
            ui.Checkbox(key="deaf"),
            ui.Text("words", key="words"),
            ui.Button("off", key="off", disabled=True, on_click=count_click),
            ui.Button("gone", key="gone", disabled=True, href="/other"),
            ui.Button("on", key="on", on_click=count_click),
            ui.Button("spins", key="spins", loading=True, on_click=count_click),
            ui.Button("unseen", key="unseen", hidden=True, on_click=count_click),
            ui.Custom("Ping", events={"ping": hear("pinged")}, hidden=True, key="ping"),
            ui.FileUpload(key="veiled", hidden=True, on_upload=uploaded),
            ui.Chat(key="unheard", hidden=True, attachments=ui.Accept(), on_message=hear("told")),
            ui.Chat(key="mute"),
            ui.Button("save", key="save", form="note"),
            ui.Form(Note, key="note", on_submit=hear("note saved")),
            ui.Tabs(
                ui.Tab("a", id="a", label="A"),
                ui.Tab("b", id="b", label="B"),
                value=st.tab,
                key="stuck",
            ),
            ui.FileUpload(
                accept=[".txt"],
                max_size_mb=1,
                on_upload=uploaded,
                on_reject=lambda s, r: s.state.refused.append(r),
                key="told",
            ),
            ui.FileUpload(accept=[".txt"], on_upload=uploaded, key="untold"),
            ui.FileUpload(accept=[".txt"], key="kept"),
            ui.FileUpload(
                disabled=True, on_reject=lambda s, r: s.state.refused.append(r), key="shut"
            ),
            ui.Chat(key="plain", on_message=hear("message")),
            ui.Chat(key="busy", disabled=True, on_message=hear("message"), on_stop=hear("stop")),
            ui.Form(
                Note, key="shown", read_only=True, cancel="Close", on_cancel=hear("shown closed")
            ),
            ui.Form(
                Note, key="frozen", disabled=True, cancel="Close", on_cancel=hear("frozen closed")
            ),
        )

    def count_click(s: mw.Session[Acts], _: Any) -> None:
        s.state.clicks += 1

    @app.page("/other")
    def other(s: mw.Session[Acts]) -> ui.Component:
        return ui.Page(ui.Text("other"))

    return app


async def test_a_click_toggles_a_checkbox_and_a_switch(tmp_path: Path) -> None:
    async with TestApp(acting_app(tmp_path)).open("/") as page:
        await page.click("box")
        assert page.state.box is True
        await page.click("box")
        assert page.state.box is False
        await page.click("sw")
        assert page.state.switch is True
        # One that keeps its own value holds it in the tab, where a test
        # cannot read it. The test says what it turns to.
        with pytest.raises(LookupError, match=r"keeps its own value.*page\.change"):
            await page.click("held")
        await page.change("held", False)
        await page.change("held", True)
        assert page.state.held == [False, True]


async def test_an_action_the_page_does_not_take_fails_the_test(tmp_path: Path) -> None:
    async with TestApp(acting_app(tmp_path)).open("/") as page:
        with pytest.raises(LookupError, match=r"<Text root/words> has no handler for click"):
            await page.click("words")
        with pytest.raises(LookupError, match="has no handler for change"):
            await page.change("deaf", True)
        with pytest.raises(LookupError, match="has no handler for wave"):
            await page.event("on", "wave")
        with pytest.raises(LookupError, match=r"<Button root/off> is disabled"):
            await page.click("off")
        # A disabled button that is a link goes nowhere.
        with pytest.raises(LookupError, match=r"<Button root/gone> is disabled"):
            await page.click("gone")
        assert page.session.path == "/"
        # Nor can a button that shows a spinner be pressed, or one that is hidden.
        with pytest.raises(LookupError, match="is loading"):
            await page.click("spins")
        with pytest.raises(LookupError, match="is hidden"):
            await page.click("unseen")
        # A chat that hears no message has its field switched off in a tab.
        with pytest.raises(LookupError, match="has no handler for message"):
            await page.send("mute", "hello")
        assert page.state.clicks == 0
        # Tabs whose choice the page holds, with nothing to hear a change.
        with pytest.raises(LookupError, match="has no handler for change"):
            await page.change("stuck", "b")
        # A button that submits a form: the draft is the test's to give.
        with pytest.raises(LookupError, match=r"submits the form note.*page\.submit"):
            await page.click("save")
        await page.click("on")
        assert page.state.clicks == 1
    # Not a matter of strictness, which is about what the app's code raises.
    async with TestApp(acting_app(tmp_path), strict=False).open("/") as page:
        with pytest.raises(LookupError):
            await page.click("words")


async def test_what_a_disabled_chat_and_a_form_that_takes_no_submit_still_take(
    tmp_path: Path,
) -> None:
    async with TestApp(acting_app(tmp_path)).open("/") as page:
        # A disabled chat starts no reply, and its reply can still be stopped:
        # the tab shows the button, and an app disables a chat while it replies.
        with pytest.raises(LookupError, match="is disabled"):
            await page.send("busy", "hello")
        with pytest.raises(LookupError, match="is disabled"):
            await page.event("busy", "regenerate", {"id": "m1"})
        await page.stop("busy")
        # A form that takes no submit can still be left.
        with pytest.raises(LookupError, match="is read-only"):
            await page.submit("shown", {"text": "x"})
        await page.event("shown", "cancel")
        with pytest.raises(LookupError, match="is disabled"):
            await page.submit("frozen", {"text": "x"})
        await page.event("frozen", "cancel")
        assert page.state.heard == ["stop", "shown closed", "frozen closed"]


async def test_a_custom_component_that_is_hidden_can_still_emit(tmp_path: Path) -> None:
    async with TestApp(acting_app(tmp_path)).open("/") as page:
        # A tab keeps a hidden component running, so what it emits arrives.
        await page.event("ping", "ping", "hello")
        assert page.state.heard == ["pinged"]
        # An event it has no handler for is still one the page does not take.
        with pytest.raises(LookupError, match="has no handler for wave"):
            await page.event("ping", "wave")


async def test_a_hidden_node_takes_no_file(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello")
    async with TestApp(acting_app(tmp_path)).open("/") as page:
        with pytest.raises(LookupError, match="is hidden"):
            await page.upload("veiled", tmp_path / "a.txt")
        with pytest.raises(LookupError, match="is hidden"):
            await page.send("unheard", "see this", files=[tmp_path / "a.txt"])
        # Nothing was kept of a file that could not have been sent.
        assert page.state.uploaded == [] and page.state.heard == []
        assert not list(page.session.files.all())


async def test_a_refused_upload_is_told_to_on_reject_and_to_the_test(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / "b.bin").write_bytes(b"\x00\x01")
    (tmp_path / "big.txt").write_text("x" * (1024 * 1024 + 1))
    async with TestApp(acting_app(tmp_path)).open("/") as page:
        # The app is told as a tab tells it, and the test is told as well.
        with pytest.raises(mw.files.Reject, match="not accepted"):
            await page.upload("told", tmp_path / "b.bin")
        assert page.state.refused == [
            ui.RejectedFile(name="b.bin", reason="this type of file is not accepted; expected .txt")
        ]
        # The size the component allows counts, as it does for a tab.
        with pytest.raises(mw.files.Reject, match="larger than 1 MB"):
            await page.upload("told", tmp_path / "big.txt")
        assert page.state.refused[-1] == ui.RejectedFile(
            name="big.txt", reason="the file is larger than 1 MB"
        )
        ref = await page.upload("told", tmp_path / "a.txt")
        assert ref.name == "a.txt" and page.state.uploaded == ["a.txt"]
        with pytest.raises(mw.files.Reject, match="not accepted"):
            await page.upload("untold", tmp_path / "b.bin")
        assert len(page.state.refused) == 2
        # A disabled one takes no file, and nothing is told to anyone.
        with pytest.raises(LookupError, match="is disabled"):
            await page.upload("shut", tmp_path / "a.txt")
        assert len(page.state.refused) == 2
        # Without on_upload a tab stores the file and says nothing of it.
        kept = await page.upload("kept", tmp_path / "a.txt")
        assert kept.name == "a.txt" and page.state.uploaded == ["a.txt"]
        # What a tab could not send is refused here too: a file to a form's
        # field that takes none, and one to a chat without attachments.
        with pytest.raises(mw.files.Reject, match="no file field"):
            await page.upload("note", tmp_path / "a.txt", field="/text")
        assert (await page.upload("note", tmp_path / "a.txt", field="/file")).name == "a.txt"
        with pytest.raises(mw.files.Reject, match="no upload component"):
            await page.send("plain", "see this", files=[tmp_path / "a.txt"])


class Asked(BaseModel):
    got: list[str] = []


class Who(BaseModel):
    name: str


def asking_app(tmp_path: Path) -> mw.App:
    app = mw.App("asks", state=Asked, public=None, bundle_dir=tmp_path)
    questions: dict[str, Any] = {
        "form": lambda: ui.Form(Who, key="who"),
        "words": lambda: ui.Stack(ui.Text("Sure?"), ui.Button("Yes", key="ok")),
        "sheet": lambda: ui.Sheet(ui.Form(Who, key="who"), title="Who?"),
        "dialog": lambda: ui.Dialog(ui.Form(Who, key="who"), title="Who?", size="lg"),
        "inside": lambda: ui.Stack(ui.Dialog(ui.Form(Who, key="who"), title="Who?")),
        "shown": lambda: ui.Form(Who, key="who", read_only=True, cancel="Close"),
    }

    async def ask(s: mw.Session[Asked], _: Any, which: str) -> None:
        answer = await s.ask(questions[which]())
        s.state.got.append(getattr(answer, "name", str(answer)))

    @app.page("/")
    def home(s: mw.Session[Asked]) -> ui.Component:
        return ui.Page(
            *(
                ui.Button(which, key=which, on_click=lambda s, p, which=which: ask(s, p, which))
                for which in questions
            )
        )

    return app


async def test_a_question_that_is_no_dialog_is_asked_in_one(tmp_path: Path) -> None:
    async with TestApp(asking_app(tmp_path)).open("/") as page:

        def asked() -> Any:
            ask = next(iter(page.session._asks.values()))
            return page.find(page.session._ask_root(ask.request))

        # A bare form would sit at the foot of the page, out of sight under
        # whatever the page is long with. It is asked in a dialog.
        await page.click("form")
        assert asked().type == "Dialog" and asked().props["open"] is True
        (form,) = page.find_all(ui.Form, within=asked())
        # Its Cancel is wired like its submit, or the button would be dead in a tab.
        assert form.props["on_submit"] is True and form.props["on_cancel"] is True
        await page.answer({"name": "Ada"})
        await page.click("form")
        await page.answer(None)
        await page.click("words")
        assert asked().type == "Dialog"
        await page.answer(True)
        assert page.state.got == ["Ada", "None", "True"]

        # A dialog or a sheet is the app's own choice of one, and is shown as given.
        await page.click("dialog")
        assert asked().type == "Dialog" and asked().props["size"] == "lg"
        assert len(page.find_all(ui.Dialog)) == 1
        await page.answer({"name": "Bo"})
        await page.click("sheet")
        assert asked().type == "Sheet" and asked().props["open"] is True
        assert not page.find_all(ui.Dialog)
        await page.answer({"name": "Cy"})
        await page.click("inside")
        assert asked().type == "Stack" and len(page.find_all(ui.Dialog)) == 1
        await page.answer({"name": "Di"})
        # A form that takes no submit takes none as a question either, and
        # can be left.
        await page.click("shown")
        with pytest.raises(LookupError, match="is read-only"):
            await page.answer({"name": "Ed"})
        (form,) = page.find_all(ui.Form, within=asked())
        await page.event(form, "cancel")
        assert page.state.got[3:] == ["Bo", "Cy", "Di", "None"]


class Hit(BaseModel):
    id: int
    on: dt.date


def answering_app() -> mw.App:
    """A custom component with handlers to ask, and three boxes to search in."""
    app = mw.App("t", state=State, public=None)

    def count(s: mw.Session[State], _: Any) -> int:
        s.state.count += 1
        return s.state.count

    def fail(s: mw.Session[State], _: Any) -> None:
        raise ValueError("no such table")

    def heard(s: mw.Session[State], _: Any) -> None:
        s.state.count += 100

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Text(f"count {s.state.count}", key="count"),
            ui.Custom(
                "Grid",
                key="grid",
                events={
                    "numbers": lambda s, _: [1, 2, 3],
                    "rows": lambda s, _: [{"id": 7, "name": "Ada", "score": 9.5}],
                    "names": lambda s, _: ["a", "b"],
                    "pair": lambda s, asked: (asked, 2),
                    "found": lambda s, _: [Hit(id=1, on=dt.date(2026, 1, 2))],
                    "nothing": lambda s, _: None,
                    "count": count,
                    "fail": fail,
                },
            ),
            ui.Custom("Grid", key="unseen", hidden=True, events={"numbers": lambda s, _: [4]}),
            ui.Combobox(key="who", on_search=lambda s, q: [("a1", "Ada"), "bob", {"value": q}]),
            ui.Combobox(key="nobody", on_search=lambda s, q: None),
            ui.Combobox(key="off", disabled=True, on_search=lambda s, q: []),
            ui.Combobox(key="away", hidden=True, on_search=lambda s, q: []),
            ui.Form(Settings, key="settings", on_submit=heard),
            ui.Button("more", key="more", on_click=heard),
            ui.Select(key="pick", options=["a", "b"], on_change=heard),
        )

    return app


async def test_what_a_custom_component_asks_for_comes_as_the_handler_gave_it() -> None:
    async with TestApp(answering_app()).open("/") as page:
        assert await page.request("grid", "numbers") == [1, 2, 3]
        assert await page.request("grid", "rows") == [{"id": 7, "name": "Ada", "score": 9.5}]
        assert await page.request("grid", "names") == ["a", "b"]
        assert await page.request("grid", "pair", "x") == ["x", 2]
        assert await page.request("grid", "found") == [{"id": 1, "on": "2026-01-02"}]
        assert await page.request("grid", "nothing") is None
        # One that does not show goes on running in a tab, and asks.
        assert await page.request("unseen", "numbers") == [4]


async def test_what_a_search_finds_comes_as_options() -> None:
    async with TestApp(answering_app()).open("/") as page:
        assert await page.request("who", "search", "cy") == [
            {"value": "a1", "label": "Ada"},
            {"value": "bob", "label": "bob"},
            {"value": "cy"},
        ]
        assert await page.request("nobody", "search", "cy") == []


async def test_a_request_draws_nothing() -> None:
    async with TestApp(answering_app()).open("/") as page:
        before = len(page.messages)
        assert await page.request("grid", "count") == 1
        # The answer is all the tab is sent, also when the handler changed state.
        assert len(page.messages) == before + 1
        assert page.find("count").props["content"] == "count 0"


async def test_a_request_the_page_does_not_take_fails_the_test() -> None:
    async with TestApp(answering_app()).open("/") as page:
        with pytest.raises(LookupError, match="takes no 'sums' request"):
            await page.request("grid", "sums")
        with pytest.raises(LookupError, match="is disabled"):
            await page.request("off", "search", "a")
        with pytest.raises(LookupError, match="is hidden"):
            await page.request("away", "search", "a")
        with pytest.raises(LookupError, match="takes no 'search' request"):
            await page.request("count", "search", "a")


async def test_a_handler_for_an_event_is_not_one_to_ask() -> None:
    # Asked, a handler runs outside the turn and its payload is not checked:
    # a form's would get a draft that nothing validated.
    async with TestApp(answering_app()).open("/") as page:
        for node, name, payload in (
            ("settings", "submit", {"project_name": 5}),
            ("more", "click", None),
            ("pick", "change", "c"),
            ("grid", "event", ["numbers", None]),
        ):
            with pytest.raises(LookupError, match=f"takes no '{name}' request"):
                await page.request(node, name, payload)
        assert page.state.count == 0
        # The event itself is taken as it always was.
        await page.click("more")
        assert page.state.count == 100


async def test_a_handler_that_raises_when_asked_fails_the_test_or_the_request() -> None:
    with pytest.raises(ValueError, match="no such table"):
        async with TestApp(answering_app()).open("/") as page:
            await page.request("grid", "fail")
    async with TestApp(answering_app(), strict=False).open("/") as page:
        with pytest.raises(RuntimeError, match="The request failed"):
            await page.request("grid", "fail")
        assert [type(exc) for _, exc in page.failures] == [ValueError]


class Desk(BaseModel):
    heard: list[tuple[str, str]] = []


def entering_app() -> mw.App:
    """Fields to enter a line in, each telling what its handlers got."""
    app = mw.App("t", state=Desk, public=None)

    def hears(what: str) -> Any:
        def handler(s: mw.Session[Desk], text: str) -> None:
            s.state.heard.append((what, text))

        return handler

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        change, submit = hears("change"), hears("submit")
        return ui.Page(
            ui.Text(f"{len(s.state.heard)} heard"),
            ui.Input(key="line", clear_on_submit=True, on_change=change, on_submit=submit),
            ui.Input(key="kept", on_change=change, on_submit=submit),
            ui.Input(key="plain", clear_on_submit=True, on_submit=submit),
            ui.Textarea(key="note", clear_on_submit=True, on_change=change, on_submit=submit),
            ui.Input(key="typing", on_change=change),
            ui.Input(key="off", disabled=True, on_change=change, on_submit=submit),
        )

    return app


async def test_a_line_entered_in_a_field_sends_what_a_tab_sends() -> None:
    async with TestApp(entering_app()).open("/") as page:
        # The typing, the Enter, and the field's own emptying.
        await page.submit("line", "hello")
        assert page.state.heard == [("change", "hello"), ("submit", "hello"), ("change", "")]
        page.state.heard.clear()
        # A field that keeps its text has nothing to say after the Enter.
        await page.submit("kept", "hello")
        assert page.state.heard == [("change", "hello"), ("submit", "hello")]
        page.state.heard.clear()
        # One without a change handler tells of the Enter alone.
        await page.submit("plain", "hello")
        assert page.state.heard == [("submit", "hello")]
        page.state.heard.clear()
        await page.submit(page.find("note"), "two\nlines")
        assert page.state.heard == [
            ("change", "two\nlines"),
            ("submit", "two\nlines"),
            ("change", ""),
        ]


async def test_a_field_that_takes_no_enter_fails_the_test() -> None:
    async with TestApp(entering_app()).open("/") as page:
        with pytest.raises(LookupError, match=r"<Input root/typing> has no handler for submit"):
            await page.submit("typing", "hello")
        with pytest.raises(LookupError, match=r"<Input root/off> is disabled"):
            await page.submit("off", "hello")
        # Nor was the typing sent on its own.
        assert page.state.heard == []
        with pytest.raises(TypeError, match="the text typed into it"):
            await page.submit("line", {"text": "hello"})


async def test_the_text_of_a_page_is_what_a_person_reads_on_it(tmp_path: Path) -> None:
    app = mw.App("text", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Button("Add", icon="plus", on_click=lambda s, _: None),
            ui.Icon("trash-2"),
            ui.Link(label="Orders", href="/orders"),
            ui.Table(rows=[{"id": 1, "what": "Bread"}]),
            ui.Text("An order", cls="font-bold"),
            ui.ScrollArea(ui.Text("inside"), height="72rem"),
            max_width="64rem",
        )

    async with TestApp(app).open("/") as page:
        text = page.text().split("\n")
        assert {"Add", "An order", "inside", "Orders"} <= set(text)
        # Which icon, how it is styled, how big it is and where a link goes
        # are not read there, nor the name of the field that keys a table.
        assert not {"plus", "trash-2", "font-bold", "72rem", "64rem", "/orders", "id"} & set(text)


async def test_the_text_of_a_form_is_what_stands_at_its_fields(tmp_path: Path) -> None:
    from typing import Annotated, Literal

    from pydantic import Field

    class Card(BaseModel):
        kind: Literal["card"] = "card"
        number: str = Field("", title="Card number", description="Sixteen digits")

    class Transfer(BaseModel):
        kind: Literal["transfer"] = "transfer"
        account: str = Field("", examples=["An account"])

    class Line(BaseModel):
        what: str = Field("", title="Item")

    class Order(BaseModel):
        size: Literal["small", "large"] = Field("small", json_schema_extra={"group": "The box"})
        token: str = Field("", json_schema_extra={"widget": "hidden"})
        lines: list[Line] = []
        payment: Annotated[Card | Transfer, Field(discriminator="kind")] = Card()

    app = mw.App("form-text", state=State, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(ui.Form(Order, key="order-form", submit="Place the order"))

    async with TestApp(app).open("/") as page:
        text = page.text().split("\n")
        read = {"Place the order", "The box", "Size", "small", "large", "Lines", "Item", "Payment"}
        read |= {"Card", "Card number", "Sixteen digits", "Transfer", "Account", "An account"}
        assert read <= set(text)
        # The key a button elsewhere submits the form by is not read, nor a
        # field the form does not show.
        assert not {"order-form", "Token", "kind", "Kind"} & set(text)


async def test_what_a_form_was_told_and_its_cancel_button(tmp_path: Path) -> None:
    class Name(BaseModel):
        name: str = Field(min_length=2)

    app = mw.App("t", public=None, bundle_dir=tmp_path)
    seen: list[str] = []

    def keep(s: mw.Session, doc: Name) -> None:
        if doc.name == "taken":
            raise ui.FormIssues([("/name", "That name is taken.")])
        seen.append(doc.name)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                Name,
                on_submit=keep,
                cancel="Cancel",
                key="first",
                on_cancel=lambda s, _: seen.append("canceled"),
            ),
            ui.Form(Name, on_submit=keep, key="second"),
        )

    async with TestApp(app, strict=False).open("/") as page:
        assert page.issues() == []
        # What the model refuses and what the handler raises are both told.
        await page.submit("first", {"name": "x"})
        assert [pointer for pointer, _ in page.issues()] == ["/name"]
        await page.submit("second", {"name": "taken"})
        assert page.issues() == [("/name", "That name is taken.")]
        # By form, each has what it was told last.
        assert page.issues("second") == page.issues()
        assert page.issues("first") != page.issues("second")
        # A draft that is taken leaves nothing.
        await page.submit("second", {"name": "free"})
        assert page.issues() == [] and page.issues("second") == [] and seen == ["free"]
        assert page.issues("first")
        await page.cancel("first")
        assert seen == ["free", "canceled"]
        # A form without the button takes no press of it.
        with pytest.raises(LookupError, match="no handler for cancel"):
            await page.cancel("second")


async def test_a_wait_inside_work_of_the_session_does_not_wait_for_that_work() -> None:
    """A click run as work of the session, so that a test can answer the
    question it opens, waited for itself. It was let go as long as it saw
    the question open, and never when the question was answered first."""

    class Asked(BaseModel):
        went: bool | None = None

    app = mw.App("asks", state=Asked, public=None, components=None)

    async def go(s: mw.Session[Asked], _: object) -> None:
        s.state.went = await s.confirm("Go?")

    @app.page("/")
    def home(s: mw.Session[Asked]) -> ui.Component:
        return ui.Page(ui.Button("Go", key="go", on_click=go))

    async with TestApp(app).open("/") as page:
        # With nothing else under way, the wait is over at once.
        looked = page.session.spawn(page.settle(timeout=1.0), "a look")
        assert looked is not None
        await looked
        # The question is answered the moment it is open, before the click
        # that opened it has looked again.
        pressed = page.session.spawn(page.click("go"), "the press")
        assert pressed is not None
        for _ in range(10_000):
            if page.session._asks:
                break
            await asyncio.sleep(0)
        asked = next(iter(page.session._asks.values()))
        asked.future.set_result(True)
        await asyncio.wait_for(pressed, 5)
        assert page.state.went is True


async def test_a_key_with_a_slash_does_not_answer_to_what_stands_behind_it(tmp_path: Path) -> None:
    app = mw.App("f", state=State, public=None, bundle_dir=tmp_path, components=None)

    def point(s: mw.Session[State], _: Any) -> None:
        s.focus("audit")

    @app.page("/")
    def home(s: mw.Session[State]) -> ui.Component:
        return ui.Page(
            ui.Link(label="Audit", href="/", key="nav/audit"),
            ui.Link(label="Mine", href="/", key="/mine"),
            # Beside one whose key is the part before the slash.
            ui.Link(label="Settings", href="/", key="/settings"),
            ui.Link(label="Users", href="/", key="/settings/users"),
            ui.Card(key="/settings/users/all", footer=ui.Text("All", key="every/one")),
            ui.Stack(ui.Input(default="", key="audit"), key="filters"),
            ui.Button("Go", on_click=point, key="go"),
        )

    async with TestApp(app).open("/") as page:
        assert page.find("audit").type == "Input"
        assert page.session.named("audit") == ["root/filters/audit"]
        assert page.session.named("mine") == []
        assert page.session.named("users") == []
        assert page.session.named("all") == page.session.named("one") == []
        assert page.find("/settings/users/all/@footer").type == "Text"
        # Its own key names it, and so does the end of its id from a component on.
        assert page.find("nav/audit").type == "Link"
        assert page.find("/mine").type == "Link"
        assert page.find("filters/audit").type == "Input"
        assert page.find("root/nav/audit").type == "Link"
        await page.click("go")
        focused = [c.args for c in page.commands if c.name == "focus"]
        assert focused == [{"id": "root/filters/audit"}]


async def test_a_client_of_the_apps_routes_leaves_the_pages_of_a_test_open() -> None:
    from starlette.responses import PlainTextResponse
    from starlette.testclient import TestClient

    hits: list[str] = []
    ran: list[str] = []
    changed = mw.Signal()
    app = mw.App("hooked", public=None)
    app.on_startup(lambda: ran.append("start"))
    app.on_shutdown(lambda: ran.append("stop"))

    async def hook(request: Any) -> PlainTextResponse:
        hits.append(request.method)
        changed.fire()
        return PlainTextResponse("ok")

    app.route("/hook", hook, methods=["POST"])

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text(f"{len(hits)} hits", key="hits"))

    @home.connect
    def follow(s: mw.Session) -> None:
        s.follow(changed)

    async with TestApp(app).open("/") as page:
        with TestClient(app.asgi) as client:
            assert client.post("/hook").status_code == 200
            assert client.get("/_mw/health").json()["ok"] is True
        assert not page.session.over and ran == ["start"]
        await page.settle()
        assert page.find("hits").props["content"] == "1 hits"
    # With no page of a test open the client starts and stops the app.
    with TestClient(app.asgi):
        assert ran == ["start", "start"]
    assert ran[-1] == "stop"


async def test_a_page_that_is_slow_to_draw_settles(monkeypatch) -> None:
    class Slow(BaseModel):
        slow: bool = False

    app = mw.App("slow", state=Slow, public=None)

    @app.page("/")
    def home(s: mw.Session[Slow]) -> ui.Component:
        if s.state.slow:
            time.sleep(0.3)
        return ui.Page(ui.Button("Go", key="go", on_click=slower), ui.Text(str(s.state.slow)))

    def slower(s: mw.Session[Slow], _: Any) -> None:
        s.state.slow = True

    async with TestApp(app).open("/") as page:
        page.session.state.slow = True
        page.session.refresh()
        # Drawing takes longer than the wait, and nothing is left after it.
        await page.settle(timeout=0.1)
        assert "True" in page.text()
        # The same when the time was up before the drawing began.
        page.session.refresh()
        await page.settle(timeout=0)


async def test_selecting_a_row_that_is_not_there_raises() -> None:
    class Chosen(BaseModel):
        keys: list[Any] = [9]

    app = mw.App("select", state=Chosen, public=None)

    @app.page("/")
    def home(s: mw.Session[Chosen]) -> ui.Component:
        return ui.Page(
            ui.Table(
                rows=[{"id": 1}, {"id": 2}],
                selection="rows",
                selected=s.state.keys,
                on_select=lambda s, keys: setattr(s.state, "keys", keys),
                key="t",
            ),
            ui.Table(
                rows=[{"name": "a"}, {"name": "b"}],
                selection="rows",
                on_select=lambda s, keys: setattr(s.state, "keys", keys),
                key="places",
            ),
        )

    async with TestApp(app).open("/") as page:
        for key in ("1", 3):
            with pytest.raises(LookupError, match="has no row"):
                await page.select("t", [key])
        # A row that was selected and is gone is one the tab still holds.
        await page.select("t", [9, 1])
        assert page.state.keys == [9, 1]
        # Rows without a key of their own go by their place.
        await page.select("places", [1])
        assert page.state.keys == [1]


async def test_a_draft_that_is_wrong_twice_hears_of_both() -> None:
    class Order(BaseModel):
        name: str = Field(min_length=1)
        amount: int = Field(1, ge=1, le=10)

    class Share(BaseModel):
        parts: int = 1

        @model_validator(mode="after")
        def _each(self) -> "Share":
            assert 100 / self.parts > 0
            return self

    app = mw.App("both", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(Order, key="order", on_submit=lambda s, order: None),
            ui.Form(
                Share,
                key="share",
                overrides={"parts": {"min": 1}},
                on_submit=lambda s, share: None,
            ),
        )

    async with TestApp(app).open("/") as page:
        await page.submit("order", {"name": "", "amount": 99})
        assert [pointer for pointer, _ in page.issues()] == ["/name", "/amount"]
        # A validator that counts on the limit takes nothing from what is said.
        await page.submit("share", {"parts": 0})
        assert [pointer for pointer, _ in page.issues("share")] == ["/parts"]


async def test_a_wait_for_a_page_that_is_slow_to_close_ends_in_time() -> None:
    app = mw.App("closing", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("home"))

    @home.close
    async def slow(s: mw.Session) -> None:
        await asyncio.sleep(0.5)

    async with TestApp(app).open("/") as page:
        page.session.dismiss()
        with pytest.raises(RuntimeError, match="the page being closed"):
            await page.settle(timeout=0.1)


async def test_a_question_waits_for_the_handler_its_form_came_with() -> None:
    class Name(BaseModel):
        name: str = "ada"

    taken = {"ada"}
    heard: list[str] = []
    answers: list[Any] = []
    app = mw.App("ask", public=None)

    async def keep(s: mw.Session, value: Name) -> None:
        heard.append(value.name)
        if value.name in taken:
            raise ui.FormIssues([("/name", "That name is taken.")])
        if value.name == "broken":
            raise RuntimeError("no")

    def stop(s: mw.Session, _: None) -> None:
        heard.append("cancel")

    async def ask(s: mw.Session, _: None) -> None:
        answers.append(await s.ask(ui.Form(Name, cancel="Cancel", on_submit=keep, on_cancel=stop)))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Button("Ask", key="ask", on_click=ask))

    async with TestApp(app).open("/") as page:
        await page.click("ask")
        # What the handler refuses is no answer, and the question stays.
        await page.answer({"name": "ada"})
        assert page.issues() == [("/name", "That name is taken.")]
        assert answers == []
        # Nor is one it failed on.
        with pytest.raises(RuntimeError, match="no"):
            await page.answer({"name": "broken"})
        page.failures.clear()
        assert answers == []
        await page.answer({"name": "bo"})
        assert [a.name for a in answers] == ["bo"]
        await page.click("ask")
        form = next(n.id for n in page.tree.values() if n.type == "Form")
        await page.event(form, "cancel")
        assert answers[1:] == [None]
    assert heard == ["ada", "broken", "bo", "cancel"]


async def test_a_question_is_not_closed_while_its_answer_is_being_taken() -> None:
    class Name(BaseModel):
        name: str = "ada"

    app = mw.App("ask", public=None)
    may, saving = asyncio.Event(), asyncio.Event()
    answers: list[Any] = []
    saved: list[str] = []

    async def keep(s: mw.Session, value: Name) -> None:
        saving.set()
        await may.wait()
        saved.append(value.name)

    async def ask(s: mw.Session, _: None) -> None:
        answers.append(await s.ask(ui.Form(Name, on_submit=keep)))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Button("Ask", key="ask", on_click=ask))

    async with TestApp(app).open("/") as page:
        await page.click("ask")
        form = next(n.id for n in page.tree.values() if n.type == "Form")
        window = form.rsplit("/", 1)[0]
        s = page.session
        s.event(Event(node=form, name="submit", payload={"name": "ada"}))
        await saving.wait()
        # Closed, and pressed once more, by a person who is quick.
        s.event(Event(node=window, name="close", payload=None))
        s.event(Event(node=form, name="submit", payload={"name": "bo"}))
        await asyncio.sleep(0.05)
        assert answers == []
        may.set()
        await page.settle()
        assert saved == ["ada"]
        assert [a.name for a in answers] == ["ada"]


async def test_a_question_whose_time_runs_out_waits_for_the_answer_that_is_being_taken() -> None:
    class Name(BaseModel):
        name: str = "ada"

    app = mw.App("ask", public=None)
    answers: list[Any] = []

    async def keep(s: mw.Session, value: Name) -> None:
        await asyncio.sleep(0.3)

    async def ask(s: mw.Session, _: None) -> None:
        answers.append(await s.ask(ui.Form(Name, on_submit=keep), timeout=0.15))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Button("Ask", key="ask", on_click=ask))

    async with TestApp(app).open("/") as page:
        await page.click("ask")
        await page.answer({"name": "bo"})
        for _ in range(200):
            if answers:
                break
            await asyncio.sleep(0.01)
        assert [a and a.name for a in answers] == ["bo"]
        # With nobody at work on it, its time is its time.
        await page.click("ask")
        await asyncio.sleep(0.2)
        await page.settle()
        assert answers[1:] == [None]

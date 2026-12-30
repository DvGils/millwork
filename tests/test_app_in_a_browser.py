"""What is around the pages, in a real browser: signing in on the way, the
browser's own buttons, two apps in one tab, questions and what is hidden."""

import asyncio
import contextlib
import json
from types import SimpleNamespace
from typing import Any

import pytest
from browser import Page, needs_a_browser, turns
from fuzzing import LINE
from pydantic import BaseModel
from starlette.responses import JSONResponse, RedirectResponse

import millwork as mw
from millwork import auth, ui

pytestmark = needs_a_browser

TEXT = "document.body.innerText"
ADDRESS = "location.pathname + location.search"


async def follow(page: Page, label: str) -> None:
    await page.read(
        f"[...document.querySelectorAll('a')].find((a) => a.textContent === '{label}').click()"
    )


@pytest.mark.parametrize("way", ["link", "handler", "route"])
async def test_signing_in_on_the_way_leads_to_where_it_was_going(way: str) -> None:
    async def allow(username: str, password: str) -> bool:
        return password == "pw"

    app = mw.App(
        "shop",
        public=None,
        components=None,
        secret="s" * 32,
        auth=auth.Auth(
            [auth.Password(allow)], on_login=lambda i: auth.User(id=i.subject, name=i.subject)
        ),
    )

    @app.page("/", public=True)
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Link(label="Mine", href="/mine?view=all"),
            ui.Button("Go", on_click=lambda s, _: s.navigate("/mine?view=all")),
        )

    @app.page("/mine")
    def mine(s: mw.Session) -> ui.Component:
        assert s.user is not None
        return ui.Page(ui.Text(f"{s.user.name} sees {s.query['view']}"))

    async def export(request: Any) -> Any:
        return JSONResponse(f"ada sees {request.query_params['month']}")

    app.route("/export/{name}", export)

    async with Page(app) as page:
        if way == "link":
            await follow(page, "Mine")
        elif way == "handler":
            await page.read("document.querySelector('button').click()")
        else:
            await page.read("location.assign('/export/50%25%20off?month=all')")
        assert await turns(page, "!!document.querySelector('input[name=password]')")
        for name, text in (("username", "ada"), ("password", "pw")):
            await page.read(f"document.querySelector('input[name={name}]').focus()")
            await page.tab.call("Input.insertText", text=text)
        await page.read("document.querySelector('form').requestSubmit()")
        assert await turns(page, f"{TEXT}.includes('ada sees all')")


async def test_back_twice_and_a_page_that_does_not_come() -> None:
    app = mw.App("steps", public=None, components=None)
    broken = False

    @app.page("/{name:path}")
    def any_page(s: mw.Session) -> ui.Component:
        name = s.params["name"]
        n = int(name or 0)
        return ui.Page(ui.Text(f"Page {n}", key="page"), ui.Link(label="Next", href=f"/{n + 1}"))

    @any_page.connect
    def connect(s: mw.Session, name: str) -> None:
        if broken:
            raise RuntimeError("no database")

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        for n in (1, 2, 3):
            await follow(page, "Next")
            assert await turns(page, f"{TEXT}.includes('Page {n}')")
        # The second press comes before the first has been answered.
        await page.read("void (line.up = line.down = 150)")
        await page.read("history.back()")
        await asyncio.sleep(0.1)
        await page.read("history.back()")
        assert await turns(page, f"{TEXT}.includes('Page 1')")
        await asyncio.sleep(0.4)
        await page.read("history.back()")
        assert await turns(page, f"{TEXT}.includes('Page 0')")
        assert await page.read(ADDRESS) == "/"
        broken = True
        await page.read("history.forward()")
        assert await turns(page, f"{TEXT}.includes('failed')")
        assert await turns(page, f"{ADDRESS} === '/'")


async def test_the_address_is_of_the_page_that_shows() -> None:
    app = mw.App("steps", public=None, components=None)
    done: list[str] = []

    @app.page("/{name}")
    def step(s: mw.Session) -> ui.Component:
        name = s.params["name"]

        def on(s: mw.Session, _: None) -> None:
            done.append(name)
            s.navigate({"one": "/two", "two": "/three"}.get(name, "/one"))

        return ui.Page(ui.Text(f"Step {name}"), ui.Button("Next", on_click=on))

    @step.connect
    async def connect(s: mw.Session, name: str) -> None:
        await asyncio.sleep(0.15)
        if name == "two" and "one" not in done:
            # Nobody comes here before the first step is done.
            s.navigate("/one")
        if name == "broken":
            raise RuntimeError("no database")

    async def shows(name: str) -> None:
        assert await turns(page, f"{TEXT}.includes('Step {name}')")
        assert await page.read(ADDRESS) == f"/{name}"

    async with Page(app) as page:
        await page.go("/one")
        for name in ("two", "three"):
            await page.press("Next")
            await shows(name)
        # Back on a page that sends the tab on, and then there by a handler.
        done.clear()
        await page.read("history.back()")
        await shows("one")
        await page.press("Next")
        await shows("two")
        # Back twice, past a page that does not come.
        count = await page.read("history.length")
        await page.read(
            "for (const at of ['/broken', '/three']) history.pushState({ mw: true }, '', at)"
        )
        await page.read("history.back()")
        await asyncio.sleep(0.05)
        await page.read("history.back()")
        await asyncio.sleep(0.6)
        await shows("two")
        assert await page.read("history.length") == count + 2


async def test_two_apps_in_one_tab_keep_a_session_each() -> None:
    def counter(name: str) -> mw.App:
        app = mw.App(name, public=None, components=None)

        class State(BaseModel):
            count: int = 0

        app.state_model = State

        @app.page("/")
        def home(s: mw.Session) -> ui.Component:
            def more(s: mw.Session, _: None) -> None:
                s.state.count += 1

            return ui.Page(ui.Text(f"{name} {s.state.count}"), ui.Button("More", on_click=more))

        return app

    apps = {f"/{name}": counter(name) for name in ("sales", "stock")}

    async def site(scope: Any, receive: Any, send: Any) -> None:
        """The two of them on one domain, each under a prefix."""
        if scope["type"] == "lifespan":
            await receive()
            async with contextlib.AsyncExitStack() as running:
                for app in apps.values():
                    inside = app.asgi.app  # type: ignore[attr-defined]
                    await running.enter_async_context(inside.router.lifespan_context(inside))
                await send({"type": "lifespan.startup.complete"})
                await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        for prefix, app in apps.items():
            if scope["path"].startswith(prefix):
                await app.asgi({**scope, "root_path": prefix}, receive, send)
                return
        await RedirectResponse("/sales/")(scope, receive, send)

    async with Page(SimpleNamespace(asgi=site)) as page:  # type: ignore[arg-type]
        await page.press("More")
        assert await turns(page, f"{TEXT}.includes('sales 1')")
        await page.go("/stock/")
        assert await turns(page, f"{TEXT}.includes('stock 0')")
        await page.go("/sales/")
        assert await turns(page, f"{TEXT}.includes('sales 1')")


@pytest.mark.parametrize("root", ["Table", "Chat", "Tabs", "Form"])
async def test_a_question_shows_whatever_the_page_is_made_of(root: str) -> None:
    class Note(BaseModel):
        text: str = ""

    app = mw.App("ask", public=None, components=None)
    answers: list[bool] = []

    async def ask(s: mw.Session, *_: Any) -> None:
        answers.append(await s.confirm("Really?"))

    button = ui.Button("Ask", on_click=ask)
    # One and the same object for every session.
    page_of = {
        "Table": lambda: ui.Table(rows=[{"id": 1}], on_row_click=ask),
        "Chat": lambda: ui.Chat(key="c", on_message=ask),
        "Tabs": lambda: ui.Tabs(ui.Tab(button, id="a", label="A")),
        "Form": lambda: ui.Form(Note, on_submit=ask),
    }[root]()

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return page_of

    async with Page(app) as page:
        await page.read(
            {
                "Table": "document.querySelector('tbody td').click()",
                "Chat": "document.querySelector('textarea').focus()",
                "Tabs": "document.querySelector('[role=tabpanel] button').click()",
                "Form": "document.querySelector('form').requestSubmit()",
            }[root]
        )
        if root == "Chat":
            await page.tab.call("Input.insertText", text="Hi")
            await page.read("document.querySelector('button[aria-label=Send]').click()")
        assert await turns(page, "!!document.querySelector('[role=alertdialog]')")
        await page.press("OK")
        assert await turns(page, "!document.querySelector('[role=alertdialog]')")
        assert answers == [True]


async def test_a_draft_goes_on_after_the_form_was_put_back() -> None:
    class Note(BaseModel):
        text: str = ""

    app = mw.App("notes", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def add(s: mw.Session, note: Note) -> None:
            s.reset("new")

        return ui.Page(
            ui.Link(label="Done ones", href="/?show=done"),
            ui.Text(f"Showing {s.query.get('show', 'all')}"),
            ui.Form(Note, key="new", on_submit=add),
        )

    async with Page(app) as page:
        await page.type("/text", "one")
        await page.press("Save")
        assert await turns(page, "document.querySelector('form input').value === ''")
        await page.type("/text", "two")
        await follow(page, "Done ones")
        assert await turns(page, f"{TEXT}.includes('Showing done')")
        assert await page.read("document.querySelector('form input').value") == "two"


async def test_what_is_in_a_hidden_tab_does_not_open_over_the_page() -> None:
    app = mw.App("hidden", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def window(name: str) -> ui.Component:
            return ui.Dialog(ui.Text("Inside"), title=name, open=True, on_close=lambda s, _: None)

        return ui.Page(
            ui.Tabs(
                ui.Tab(ui.Text("First"), id="a", label="A"),
                ui.Tab(window("Tab"), id="b", label="B", hidden=True),
            ),
            ui.Accordion(ui.AccordionItem(window("Item"), id="c", title="C", hidden=True)),
        )

    async with Page(app) as page:
        await asyncio.sleep(0.3)
        assert await page.read("!!document.querySelector('[role=dialog]')") is False


async def test_a_sidebar_that_starts_closed_can_be_opened() -> None:
    app = mw.App("side", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        side = ui.Sidebar(ui.Link(label="Orders", href="/"), default_open=False)
        return ui.Page(side, ui.Text("Body"))

    state = "document.querySelector('[data-slot=sidebar]')?.dataset.state"
    async with Page(app) as page:
        assert await page.read(state) == "collapsed"
        await page.click("[data-slot=sidebar-trigger]")
        assert await turns(page, f"{state} === 'expanded'")
        # Nothing of it is kept outside the page.
        assert await page.read("document.cookie") == ""


async def test_a_sidebar_at_the_right_is_beside_the_page() -> None:
    app = mw.App("right", public=None, components=None)

    @app.page("/{how}")
    def home(s: mw.Session) -> ui.Component:
        how: Any = s.params["how"]
        side = ui.Sidebar(ui.Text("Side"), side="right", collapsible=how)
        return ui.Page(side, ui.Card(ui.Text("Body")))

    async with Page(app) as page:
        for how in ("offcanvas", "none"):
            await page.go(f"/{how}")
            every = "[...document.querySelectorAll('p, span, div')]"
            box = every + ".findLast((e) => {}).getBoundingClientRect()"
            body = await page.read(box.format("e.dataset.slot === 'card'") + ".right")
            side = await page.read(box.format("e.textContent === 'Side'") + ".left")
            assert 0 < body < side


async def test_a_tab_that_was_away_is_loaded_again_for_who_is_there_now() -> None:
    async def allow(username: str, password: str) -> bool:
        return True

    signs_in = auth.Auth(
        [auth.Password(allow)], on_login=lambda i: auth.User(id=i.subject, name=i.subject)
    )
    app = mw.App("desk", public=None, components=None, secret="s" * 32, auth=signs_in)
    saved: list[tuple[str, str]] = []

    @app.page("/", public=True)
    def home(s: mw.Session) -> ui.Component:
        def save(s: mw.Session, text: str) -> None:
            saved.append((s.user.id if s.user else "", text))

        return ui.Page(
            ui.Input(key="note", on_change=save), header=ui.Header(title="Desk", user_menu=True)
        )

    async def become(name: str) -> None:
        # As another tab of this browser does.
        sign_in = (
            "fetch('/_mw/auth/login', { method: 'POST', headers: { 'Content-Type':"
            " 'application/json' }, body: JSON.stringify({ username: NAME, password: 'x' }) })"
            ".then((r) => r.status)"
        )
        assert await page.read(sign_in.replace("NAME", json.dumps(name))) < 400

    header = "(document.querySelector('header')?.innerText ?? '')"
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await become("ada")
        await page.go("/")
        assert "ada" in await page.read(header)
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await page.read("void document.querySelector('input').focus()")
        await page.tab.call("Input.insertText", text="Of Ada")
        await become("bob")
        await page.read("void (line.off = false)")
        assert await turns(page, f"{header}.includes('bob')", 10)
        assert await page.read("document.querySelector('input').value") == ""
        assert [who for who, _ in saved if who == "bob"] == []


async def test_nobody_goes_back_to_a_page_of_someone_else() -> None:
    async def allow(username: str, password: str) -> bool:
        return True

    app = mw.App(
        "desk",
        public=None,
        components=None,
        secret="s" * 32,
        auth=auth.Auth(
            [auth.Password(allow)], on_login=lambda i: auth.User(id=i.subject, name=i.subject)
        ),
    )

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        assert s.user is not None
        return ui.Page(ui.Text(f"This is {s.user.name}."), header=ui.Header(title="Desk"))

    async def sign_in(name: str) -> None:
        assert await turns(page, "!!document.querySelector('input[type=password]')")
        for field in ("input:not([type=password]):not([type=hidden])", "input[type=password]"):
            await page.read(f"void document.querySelector('{field}').focus()")
            await page.tab.call("Input.insertText", text=name)
        await page.read(
            "void setTimeout(() => document.querySelector('button[type=submit]').click())"
        )
        assert await turns(page, f"{TEXT}.includes('This is {name}.')")

    header = "document.querySelector('header').innerText"
    async with Page(app) as page:
        await sign_in("ada")
        await page.read("document.querySelector('header [aria-haspopup=menu]').click()")
        await page.rest()
        await page.read(
            "void setTimeout(() => [...document.querySelectorAll('[role=menuitem]')]"
            ".find((e) => e.textContent.includes('Sign out')).click())"
        )
        assert await turns(page, "location.pathname === '/_mw/login'")
        await sign_in("bob")
        assert "bob" in await page.read(header)
        for _ in range(3):
            await page.read("void history.back()")
            await asyncio.sleep(0.5)
            # Whatever there is behind it, it is Bob's or nobody's.
            assert await turns(page, f"!{TEXT}.includes('ada')")
            typed = "[...document.querySelectorAll('input')].map((e) => e.value).join('')"
            assert "ada" not in await page.read(typed)


async def test_a_sidebar_that_python_opens_opens_on_a_phone() -> None:
    class Panel(BaseModel):
        open: bool = False

    app = mw.App("panel", state=Panel, public=None, components=None)

    @app.page("/")
    def home(s: mw.Session[Panel]) -> ui.Component:
        def turn(s: mw.Session[Panel], _: None) -> None:
            s.state.open = not s.state.open

        def told(s: mw.Session[Panel], open: bool) -> None:
            s.state.open = open

        side = ui.Sidebar(ui.Text("The notes"), side="right", open=s.state.open, on_toggle=told)
        says = ui.Text("Python has it open" if s.state.open else "Python has it shut")
        return ui.Page(side, ui.Button("Notes", on_click=turn), says)

    shown = "!!document.querySelector('[role=dialog]')"
    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=390,
            height=780,
            deviceScaleFactor=1,
            mobile=True,
        )
        await page.rest()
        for _ in range(2):
            await page.press("Notes")
            assert await turns(page, shown)
            await page.key("Escape", 27)
            assert await turns(page, f"!{shown}")
            assert await turns(page, f"{TEXT}.includes('Python has it shut')")

"""What someone types is with the app, in its field, or shown to them."""

import asyncio
import datetime as dt
from functools import partial
from typing import Any

from browser import Page, holds, needs_a_browser, turns
from fuzzing import LINE
from pydantic import BaseModel, SecretStr

import millwork as mw
from millwork import ui

pytestmark = needs_a_browser

NOTICE = "document.querySelector('[data-slot=toast-description]')?.innerText"
ENTRY = 'document.querySelector(\'[data-node$="/entry"] input, input[data-node$="/entry"]\')'


async def write(page: Page, find: str, text: str) -> None:
    await page.read(f"void document.querySelector({find!r}).focus()")
    await page.tab.call("Input.insertText", text=text)


async def test_what_is_typed_on_a_page_that_is_being_left_stays_out_of_the_next() -> None:
    app = mw.App("records", public=None, components=None)
    notes: dict[str, str] = {}
    entries: list[tuple[str, str]] = []
    there = asyncio.Event()

    @app.page("/at/{record}")
    def home(s: mw.Session) -> ui.Component:
        record = s.params["record"]
        return ui.Page(
            ui.Link(label="Next", href="/at/b"),
            ui.Text(f"Record {record}"),
            ui.Textarea(value=notes.get(record, ""), key="note", on_change=partial(keep, record)),
            ui.Input(
                key="entry",
                clear_on_submit=True,
                on_submit=lambda s, text: entries.append((record, text)),
            ),
        )

    def keep(record: str, s: mw.Session, text: str) -> None:
        notes[record] = text

    @home.connect
    async def look_up(s: mw.Session, record: str) -> None:
        if record == "b":
            await there.wait()

    async with Page(app) as page:
        await page.go("/at/a")
        await write(page, "textarea", "Before")
        assert await holds(lambda: notes == {"a": "Before"})
        await page.read("void document.querySelector('a[href=\"/at/b\"]').click()")
        await write(page, "textarea", " and after")
        await write(page, "input", "An entry")
        await page.key("Enter", 13)
        await asyncio.sleep(0.4)
        there.set()
        assert await turns(page, "document.body.innerText.includes('Record b')")
        assert await turns(page, f"{NOTICE} === 'Before and after\\nAn entry'")
        assert await page.read("document.querySelector('textarea').value") == ""
        assert await page.read("document.querySelector('input').value") == ""
        assert notes == {"a": "Before"} and entries == []
        # The notice hands it over.
        await page.read("void (navigator.clipboard.writeText = async (t) => { window.had = t; })")
        await page.press("Copy")
        assert await turns(page, "window.had === 'Before and after\\nAn entry'")
        assert await turns(page, "document.body.innerText.includes('Copied')")


async def test_a_field_that_goes_while_someone_types_leaves_the_text_with_them() -> None:
    class Sheet(BaseModel):
        title: str = ""
        code: SecretStr = SecretStr("")

    app = mw.App("closes", public=None, components=None)
    changed = mw.Signal()
    how = {"now": "open"}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        off = how["now"] == "off"

        def hear(s: mw.Session, value: Any) -> None: ...

        fields: list[ui.Component] = [
            ui.NumberInput(value=1, key="amount", disabled=off, on_change=hear),
            ui.Table(
                rows=[{"id": 1, "cell": "x"}],
                columns=[ui.Column(key="cell", editable=not off)],
                key="cells",
                on_edit=None if off else hear,
            ),
            ui.Form(Sheet, key="form", on_submit=hear),
        ]
        return ui.Page(ui.Text("Here"), *(() if how["now"] == "gone" else fields))

    @home.connect
    def follow(s: mw.Session) -> None:
        s.follow(changed)

    amount = '[data-node$="/amount"] input'
    for now, find, typed, said in (
        ("gone", amount, "25", "125"),
        ("off", amount, "25", "125"),
        ("gone", "[data-cell]", "Bolt", "Bolt"),
        ("off", "[data-cell]", "Bolt", "Bolt"),
        ("gone", '[data-field="/title"] input', "A title", "Title: A title"),
        ("gone", '[data-field="/code"] input', "hunter2", None),
    ):
        how["now"] = "open"
        async with Page(app) as page:
            await page.go("/")
            if find == "[data-cell]":
                await page.read("void document.querySelector('[data-cell]').focus()")
                await page.key("F2", 113)
                find = "table input"
            await write(page, find, typed)
            how["now"] = now
            changed.fire()
            if said is None:
                gone = "!document.querySelector('form')"
                assert await turns(page, gone)
                assert "hunter2" not in await page.read("document.body.innerText")
            else:
                assert await turns(page, f"{NOTICE} === {said!r}"), (now, find)


async def test_a_window_that_someone_closes_hears_the_number_typed_in_it() -> None:
    class Box(BaseModel):
        open: bool = True
        amount: float = 1

    app = mw.App("box", state=Box, public=None, components=None)

    @app.page("/")
    def home(s: mw.Session[Box]) -> ui.Component:
        def keep(s: mw.Session[Box], value: float) -> None:
            s.state.amount = value

        def close(s: mw.Session[Box], _: None) -> None:
            s.state.open = False

        field = ui.NumberInput(value=s.state.amount, key="amount", on_change=keep)
        return ui.Page(
            ui.Text(f"There are {s.state.amount:g}"),
            ui.Dialog(field, title="Amount", open=s.state.open, on_close=close),
        )

    async with Page(app) as page:
        await page.go("/")
        assert await turns(page, "!!document.querySelector('[role=dialog] input')")
        await write(page, "[role=dialog] input", "2")
        await page.key("Escape", 27)
        assert await turns(page, "!document.querySelector('[role=dialog]')")
        assert await turns(page, "document.body.innerText.includes('There are 12')")
        assert await page.read(NOTICE) is None


async def test_a_duplicate_and_its_first_tab_each_have_a_session() -> None:
    app = mw.App("double", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("Here"))

    async with Page(app) as page:
        await page.go("/")
        kept = await page.read("JSON.stringify({...sessionStorage})")
        [first] = app.sessions
        # Another tab begins with what this one had stored.
        await page.read(
            "void (window.frame = Object.assign(document.createElement('iframe'), {src: '/'}),"
            " document.body.append(window.frame))"
        )
        assert await turns(page, "document.body.innerText.includes('opened in another tab')")
        assert list(app.sessions) == [first]
        assert kept != await page.read("JSON.stringify({...sessionStorage})")


async def test_a_date_with_a_time_is_read_as_every_date_is() -> None:
    class Visit(BaseModel):
        at: dt.datetime = dt.datetime(2027, 4, 3, 9, 30)
        next: dt.datetime | None = None

    app = mw.App("visit", public=None, components=None)
    got: list[Visit] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Visit, key="form", on_submit=lambda s, visit: got.append(visit)))

    async with Page(app) as page:
        await page.go("/")
        shown = "[...document.querySelectorAll('[data-field] button')].map((b) => b.innerText)"
        assert "Apr 3, 2027" in (await page.read(shown))[0]
        times = "document.querySelectorAll('input[type=time]')"
        assert await page.read(f"[...{times}].map((e) => e.value)") == ["09:30", ""]
        fill = (
            "(e, v) => (Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')"
            ".set.call(e, v), e.dispatchEvent(new Event('input', {bubbles: true})))"
        )
        await page.read(f"void ({fill})({times}[0], '14:05')")
        # A time without its day is not taken for nothing at all.
        await page.read(f"void ({fill})({times}[1], '10:00')")
        await page.read("void document.querySelector('form').requestSubmit()")
        assert await turns(page, "document.body.innerText.includes('Enter a date and a time.')")
        assert got == []
        await page.read(f"void ({fill})({times}[1], '')")
        await page.read("void document.querySelector('form').requestSubmit()")
        assert await holds(lambda: got == [Visit(at=dt.datetime(2027, 4, 3, 14, 5))])


async def test_no_line_of_the_page_is_lost_on_a_slow_one() -> None:
    app = mw.App("slow", public=None, components=None)
    got: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Input(key="entry", clear_on_submit=True, on_submit=lambda s, v: got.append(v))
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void Object.assign(line, {up: 150, down: 150})")
        for n in range(6):
            await write(page, "input", f"No {n}")
            await page.key("Enter", 13)
        assert await holds(lambda: got == [f"No {n}" for n in range(6)])
        assert await page.read(NOTICE) is None


async def test_a_form_that_is_sent_and_goes_is_no_loss() -> None:
    class Card(BaseModel):
        name: str = ""

    class Desk(BaseModel):
        saving: bool = False
        saved: str = ""

    app = mw.App("saves", state=Desk, public=None, components=None)

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        async def save(s: mw.Session[Desk], card: Card) -> None:
            s.state.saving = True
            await s.task(asyncio.sleep(0.3))
            s.state.saving, s.state.saved = False, card.name

        if s.state.saving:
            return ui.Page(ui.Text("Saving"))
        return ui.Page(ui.Form(Card, key="card", on_submit=save), ui.Text(f"Saved {s.state.saved}"))

    async with Page(app) as page:
        await page.go("/")
        await write(page, "form input", "Ada")
        # As Enter does it, with the keyboard in the field.
        await page.read("void document.querySelector('form').requestSubmit()")
        assert await turns(page, "document.body.innerText.includes('Saving')")
        assert await turns(page, "document.body.innerText.includes('Saved Ada')")
        await page.rest()
        assert await page.read("document.querySelector('[data-slot=toast]')") is None


async def test_what_was_typed_into_a_dead_line_arrives_behind_whatever_else_was_said() -> None:
    app = mw.App("dead", public=None, components=None)
    got: list[str] = []
    turned: list[bool] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Input(key="entry", clear_on_submit=True, on_submit=lambda s, v: got.append(v)),
            ui.Switch(key="switch", on_change=lambda s, v: turned.append(v)),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # The line is dead, and the browser has not noticed.
        await page.read("void Object.assign(line, {up: 600000})")
        for text in ("One", "Two"):
            await write(page, "input", text)
            await page.key("Enter", 13)
        say = "window.__mwEmit('root/switch', 'change', n % 2 === 1)"
        await page.read(f"void Array.from({{length: 80}}, (_, n) => {say})")
        await page.read("void Object.assign(line, {up: 0})")
        await page.read("void [...line.open].forEach((s) => s.drop())")
        assert await holds(lambda: got == ["One", "Two"], 10)
        await page.rest()
        assert await page.read("document.querySelector('[data-slot=toast]')") is None


async def test_a_late_word_on_one_save_does_not_open_the_form_for_a_third() -> None:
    class Card(BaseModel):
        name: str = ""

    app = mw.App("twice", public=None, components=None)
    got: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def save(s: mw.Session, card: Card) -> None:
            got.append(card.name)

        return ui.Page(ui.Form(Card, key="card", on_submit=save))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # The line goes as the first save is told of, before the session is
        # done with it. The second is pressed right behind it, and someone in
        # a hurry goes on pressing until that one is told of as well.
        await page.read(
            """void (() => {
              const form = document.querySelector('form');
              let told = 0;
              window.addEventListener('mw:form-issues', () => {
                told += 1;
                if (told === 1) {
                  [...line.open].forEach((s) => s.drop());
                  Object.assign(line, {up: 300});
                  window.hurry = setInterval(() => form.requestSubmit(), 20);
                } else clearInterval(window.hurry);
              });
              form.requestSubmit();
            })()"""
        )
        assert await holds(lambda: len(got) >= 2, 10)
        await asyncio.sleep(0.5)
        await page.rest()
        assert len(got) == 2


async def test_an_entry_behind_one_that_leads_to_another_page_is_shown() -> None:
    app = mw.App("scans", public=None, components=None)
    heard: list[str] = []

    @app.page("/")
    def desk(s: mw.Session) -> ui.Component:
        async def scan(s: mw.Session, code: str) -> None:
            heard.append(code)
            await asyncio.sleep(0.3)
            s.navigate("/member")

        return ui.Page(ui.Input(key="code", clear_on_submit=True, on_submit=scan))

    @app.page("/member")
    def member(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("The member"), ui.Input(key="code", clear_on_submit=True))

    async with Page(app) as page:
        await page.go("/")
        await page.read("void document.querySelector('input').focus()")
        # As a scanner does it, which waits for nothing.
        enter = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        for code in ("M-1", "B-1", "B-2"):
            await page.tab.call("Input.insertText", text=code)
            await page.tab.call("Input.dispatchKeyEvent", type="keyDown", **enter)
            await page.tab.call("Input.dispatchKeyEvent", type="keyUp", **enter)
        assert await turns(page, "document.body.innerText.includes('The member')")
        assert await turns(page, f"{NOTICE} === 'B-1\\nB-2'")
        assert heard == ["M-1"]
        assert await page.read("document.querySelector('input').value") == ""


async def test_what_was_on_its_way_is_shown_when_the_session_ends_for_good() -> None:
    app = mw.App("ends", public=None, components=None, max_sessions_per_client=1, session_grace=0.2)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Input(key="entry", clear_on_submit=True, on_submit=lambda s, v: None))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await write(page, "input", "An entry")
        await page.key("Enter", 13)
        assert await holds(lambda: not app.sessions, 10)
        # There is no room for it any more.
        app.max_sessions_per_client = 0
        await page.read("void (line.off = false)")
        assert await turns(page, "document.body.innerText.includes('Too many open sessions')", 10)
        assert await turns(page, f"{NOTICE} === 'An entry'")


async def test_a_picture_that_is_gone_keeps_nothing_from_coming_through() -> None:
    app = mw.App("picture", public=None, components=None)
    got: list[str] = []
    held: dict[str, mw.FileRef] = {}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Image(src=held[s.id], alt="A picture"),
            ui.Input(key="entry", clear_on_submit=True, on_submit=lambda s, v: got.append(v)),
        )

    @home.connect
    def lose(s: mw.Session) -> None:
        held[s.id] = s.files.add(b"x", name="a.png")
        s.files.remove(held[s.id].id)

    count = """(() => { window.asked = 0; const C = window.WebSocket;
      window.WebSocket = class extends C { send(d) {
        if (typeof d === 'string' && d.includes('"request"')) window.asked += 1;
        super.send(d); } }; })()"""
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=count)
        await page.go("/")
        for n in range(2):
            await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
            await write(page, "input", f"No {n}")
            await page.key("Enter", 13)
            await page.read("void (line.off = false)")
            assert await holds(lambda n=n: got == [f"No {k}" for k in range(n + 1)], 10)
        await page.rest()
        # It is asked for once on each line, and not over and over.
        assert await page.read("window.asked") == 3
        assert await page.read("window.failed") == []


async def test_a_text_that_was_not_sent_yet_is_shown_when_its_page_goes() -> None:
    app = mw.App("half", public=None, components=None)

    @app.page("/{name}")
    def home(s: mw.Session) -> ui.Component:
        name = s.params["name"]
        return ui.Page(
            ui.Text(f"Page {name}"),
            ui.Link(label="Next", href="/b"),
            ui.Input(key=f"code-{name}", on_submit=lambda s, v: s.navigate("/b")),
        )

    @home.connect
    async def look_up(s: mw.Session, name: str) -> None:
        await asyncio.sleep(0.5 if name == "b" else 0)

    link = "document.querySelector('a[href=\"/b\"]')"
    async with Page(app) as page:
        # Who presses a link has left the field, and what was in it.
        await page.go("/a")
        await write(page, "input", "Left")
        await page.read(f"void ({link}.focus(), {link}.click())")
        assert await turns(page, "document.body.innerText.includes('Page b')")
        assert await page.read(NOTICE) is None
        # So has who sent it.
        await page.go("/a")
        await write(page, "input", "Sent")
        await page.key("Enter", 13)
        assert await turns(page, "document.body.innerText.includes('Page b')")
        assert await page.read(NOTICE) is None
        # Who types on after the press has not.
        await page.go("/a")
        await page.read(f"void ({link}.click(), document.querySelector('input').focus())")
        await page.tab.call("Input.insertText", text="10-")
        assert await turns(page, "document.body.innerText.includes('Page b')")
        assert await turns(page, f"{NOTICE} === '10-'")


async def test_what_is_typed_over_a_form_that_is_being_sent_is_no_part_of_it() -> None:
    class Window(BaseModel):
        open: bool = True

    class Report(BaseModel):
        title: str = ""

    app = mw.App("reports", state=Window, public=None, components=None)
    got: list[str] = []
    go_on = asyncio.Event()

    @app.page("/")
    def home(s: mw.Session[Window]) -> ui.Component:
        async def send(s: mw.Session[Window], report: Report) -> None:
            await go_on.wait()
            got.append(report.title)
            s.state.open = False

        return ui.Page(
            ui.Dialog(
                ui.Form(Report, key="report", submit=None, on_submit=send),
                open=s.state.open,
                title="A report",
                footer=ui.Button("Send it", form="report"),
            )
        )

    button = "[...document.querySelectorAll('button')].find((b) => b.innerText === 'Send it')"
    async with Page(app) as page:
        await page.go("/")
        assert await turns(page, "!!document.querySelector('[role=dialog] input')")
        await write(page, "[role=dialog] input", "First")
        await page.read(f"void {button}.click()")
        # The button is off for as long as it is being sent, also outside the form.
        assert await turns(page, f"{button}.disabled")
        await page.read("void document.querySelector('[role=dialog] input').select()")
        await page.tab.call("Input.insertText", text="Second")
        go_on.set()
        assert await turns(page, "!document.querySelector('[role=dialog] input')")
        assert await turns(page, f"{NOTICE} === 'Title: Second'")
        assert got == ["First"]


async def test_a_text_of_its_own_in_a_combobox_is_no_less_than_any_other() -> None:
    app = mw.App("places", public=None, components=None)
    changed = mw.Signal()
    held: dict[str, Any] = {"place": None, "off": False, "gone": False}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        field = ui.Combobox(
            key="place",
            options=["Bergen", "Hamburg"],
            allow_custom=True,
            value=held["place"],
            disabled=held["off"],
            on_change=lambda s, v: held.update(place=v),
        )
        return ui.Page(ui.Text("Here"), *(() if held["gone"] else (field,)))

    @home.connect
    def follow(s: mw.Session) -> None:
        s.follow(changed)

    field = "document.querySelector('[role=combobox]')"
    for how in ({"place": "Hamburg"}, {"off": True}, {"gone": True}):
        held.update(place=None, off=False, gone=False)
        async with Page(app) as page:
            await page.go("/")
            await write(page, "[role=combobox]", "Aberdeen")
            held.update(how)
            changed.fire()
            if how == {"place": "Hamburg"}:
                # It stays as it is typed, and is what counts once it is left.
                await page.rest()
                assert await page.read(f"{field}.value") == "Aberdeen"
                await page.read("void document.activeElement.blur()")
                assert await holds(lambda: held["place"] == "Aberdeen")
                assert await page.read(NOTICE) is None
            else:
                assert await turns(page, f"{NOTICE} === 'Aberdeen'"), how


async def test_a_page_is_loaded_again_with_what_was_sent() -> None:
    app = mw.App("again", public=None, components=None)
    got: list[object] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.NumberInput(value=None, key="amount", on_change=lambda s, v: got.append(v)),
            ui.Input(key="entry", clear_on_submit=True, on_submit=lambda s, v: got.append(v)),
        )

    async with Page(app) as page:
        await page.go("/")
        await write(page, "[role=spinbutton]", "417")
        await page.key("Enter", 13)
        await write(page, "[role=spinbutton]", "9")
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # Half a number is nobody's to store.
        assert got == [417]
        # With an entry that is on no server yet the browser asks first.
        asks = "(() => { const e = new Event('beforeunload', { cancelable: true });"
        asks += " window.asks = true; window.dispatchEvent(e); return e.defaultPrevented; })()"
        assert await page.read(asks) is False
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        assert await page.read(asks) is False
        await write(page, "input:not([role=spinbutton])", "An entry")
        await page.key("Enter", 13)
        assert await page.read(asks) is True
        await page.read("void (line.off = false)")
        assert await holds(lambda: got == [417, "An entry"], 10)
        await page.rest()
        assert await page.read(asks) is False


async def test_a_second_report_into_a_window_that_closes_is_shown() -> None:
    class Window(BaseModel):
        open: bool = False

    class Report(BaseModel):
        title: str = ""

    app = mw.App("closing", state=Window, public=None, components=None)
    got: list[str] = []

    @app.page("/")
    def home(s: mw.Session[Window]) -> ui.Component:
        def show(s: mw.Session[Window], _: None) -> None:
            s.state.open = True

        def send(s: mw.Session[Window], report: Report) -> None:
            got.append(report.title)
            s.state.open = False

        return ui.Page(
            ui.Button("Open", on_click=show),
            ui.Dialog(
                ui.Form(Report, key="report", submit=None, on_submit=send),
                open=s.state.open,
                title="A report",
                footer=ui.Button("Send it", form="report"),
            ),
        )

    # Typed and sent, and once more so many milliseconds later, as the window
    # is still on the screen.
    twice = """async (ms) => {
      const send = (text) => {
        const field = document.querySelector('[role=dialog] input');
        if (!field) return false;
        field.focus();
        const { set } = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
        set.call(field, text);
        field.dispatchEvent(new Event('input', { bubbles: true }));
        const named = [...document.querySelectorAll('button')];
        const button = named.find((b) => b.innerText === 'Send it');
        button?.focus();
        button?.click();
        return true;
      };
      send('First');
      await new Promise((done) => setTimeout(done, ms));
      return send('Second');
    }"""
    async with Page(app) as page:
        for ms in (0, 10, 30, 60, 100):
            await page.go("/")
            got.clear()
            await page.press("Open")
            assert await turns(page, "!!document.querySelector('[role=dialog] input')")
            typed = await page.read(f"({twice})({ms})")
            assert await turns(page, "!document.querySelector('[role=dialog] input')")
            if typed and "Second" not in got:
                assert await turns(page, f"{NOTICE} === 'Title: Second'"), ms
            assert len(got) == 1, ms


async def test_the_last_letters_before_a_session_ends_are_shown() -> None:
    app = mw.App("last", public=None, components=None)
    sessions: list[mw.Session] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Textarea(key="note", value="", on_change=lambda s, v: None))

    @home.connect
    def came(s: mw.Session) -> None:
        sessions.append(s)

    async with Page(app) as page:
        await page.go("/")
        await page.read("void document.querySelector('textarea').focus()")
        await page.tab.call("Input.insertText", text="Nearly")
        # In the pause in which more could be typed.
        sessions[-1].dismiss("Over and out.")
        assert await turns(page, "document.body.innerText.includes('Over and out.')")
        assert await turns(page, f"{NOTICE} === 'Nearly'")


async def test_a_combobox_that_is_left_without_a_choice_follows_the_app_again() -> None:
    class Team(BaseModel):
        who: str = "Ann"

    town = {"Ann": "Bergen", "Bob": "Hamburg"}
    for custom in (False, True):
        app = mw.App("team", state=Team, public=None, components=None)

        @app.page("/")
        def home(s: mw.Session[Team], custom: bool = custom) -> ui.Component:
            def bob(s: mw.Session[Team], _: None) -> None:
                s.state.who = "Bob"

            return ui.Page(
                ui.Button("Bob", on_click=bob),
                ui.Text("Elsewhere"),
                ui.Link(label="Next", href="/next"),
                ui.Combobox(
                    key="town",
                    options=["Bergen", "Hamburg", "Oslo"],
                    allow_custom=custom,
                    value=town[s.state.who],
                    on_change=lambda s, v: None,
                ),
            )

        @app.page("/next")
        def after(s: mw.Session[Team]) -> ui.Component:
            return ui.Page(ui.Text("The next page"))

        field = "document.querySelector('[role=combobox]')"
        # Text of one's own is stored as the field is left, unless it is
        # taken back with Escape.
        for leave in ("Escape",) if custom else ("Escape", "a click"):
            async with Page(app) as page:
                await page.go("/")
                await write(page, "[role=combobox]", "Os")
                await page.rest()
                if leave == "Escape":
                    await page.key("Escape", 27)
                await page.click("p", "Elsewhere")
                assert await turns(page, f"{field}.value === 'Bergen'"), leave
                await page.press("Bob")
                assert await turns(page, f"{field}.value === 'Hamburg'"), (custom, leave)
                await page.read("void document.querySelector('a[href=\"/next\"]').click()")
                assert await turns(page, "document.body.innerText.includes('The next page')")
                await page.rest()
                assert await page.read(NOTICE) is None


async def test_the_same_field_on_the_next_page_has_a_text_of_its_own() -> None:
    app = mw.App("notes", public=None, components=None)
    held: dict[str, str] = {}

    @app.page("/note/{n:int}")
    def note(s: mw.Session) -> ui.Component:
        n = s.params["n"]

        def keep(s: mw.Session, text: str) -> None:
            held[n] = text

        return ui.Page(
            ui.Text(f"Note {n}"),
            ui.Input(value=held.get(n, ""), key="text", on_change=keep),
            ui.Link(label="Next", href=f"/note/{n + 1}"),
        )

    @note.connect
    async def look_up(s: mw.Session, n: int) -> None:
        await asyncio.sleep(0.4 if n > 1 else 0)

    async with Page(app) as page:
        await page.go("/note/1")
        for n, text in ((1, "The first, a long one"), (2, "The second")):
            # Typed on in the page that is being left.
            await page.read("void document.querySelector('a[href^=\"/note/\"]').click()")
            await write(page, "input", text)
            assert await turns(page, f"document.body.innerText.includes('Note {n + 1}')")
        assert await turns(page, f"{NOTICE} === 'The first, a long one\\nThe second'")
        assert held == {}


async def test_a_line_that_goes_twice_brings_no_older_text_back() -> None:
    app = mw.App("twice", public=None, components=None)
    held = {"note": ""}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def keep(s: mw.Session, text: str) -> None:
            held["note"] = text

        return ui.Page(ui.Textarea(key="note", value=held["note"], on_change=keep))

    note = "document.querySelector('textarea')"
    cut = "[...line.open].forEach((s) => s.drop())"
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read(f"void {note}.focus()")
        typed = ""

        async def write(words: str) -> None:
            nonlocal typed
            for word in words.split():
                typed += word + " "
                await page.tab.call("Input.insertText", text=word + " ")
                # Long enough for each of them to be said on its own.
                await asyncio.sleep(0.3)
                assert await page.read(f"{note}.value") == typed

        await write("one")
        await page.read(f"void (line.off = true, {cut})")
        await write("two three")
        # Back for a moment: what was said gets there, and its answer does not.
        await page.read("void Object.assign(line, {off: false, down: 5000})")
        assert await holds(lambda: held["note"] == typed, 10)
        await page.read(f"void (Object.assign(line, {{off: true, down: 0}}), {cut})")
        await write("four five six")
        # The page as it was drawn with the older one comes in now, before the
        # server has the rest.
        await page.read("void Object.assign(line, {off: false, up: 300})")
        for _ in range(200):
            assert await page.read(f"{note}.value") == typed
            if held["note"] == typed:
                break
            await asyncio.sleep(0.05)
        await write("seven")
        assert await holds(lambda: held["note"] == typed, 10)
        assert await page.read(f"{note}.value") == typed


async def test_a_field_that_is_off_while_its_text_is_answered_stays_empty() -> None:
    class Asked(BaseModel):
        text: str = ""
        busy: bool = False

    for off in ("read_only", "disabled"):
        app = mw.App("asks", state=Asked, public=None, components=None)
        done = asyncio.Event()

        @app.page("/")
        def home(s: mw.Session[Asked], off: str = off, done: asyncio.Event = done) -> ui.Component:
            def keep(s: mw.Session[Asked], text: str) -> None:
                s.state.text = text

            def ask(s: mw.Session[Asked], text: str) -> None:
                async def answer() -> None:
                    await done.wait()
                    s.state.busy = False
                    s.refresh()

                s.state.busy = True
                s.task(answer)

            return ui.Page(
                ui.Text(f"Held: {s.state.text or 'nothing'}, {'busy' if s.state.busy else 'free'}"),
                ui.Input(
                    key="q",
                    value=s.state.text,
                    clear_on_submit=True,
                    on_change=keep,
                    on_submit=ask,
                    **{off: s.state.busy},
                ),
            )

        async with Page(app) as page:
            await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
            await page.go("/")
            await page.read("void Object.assign(line, {up: 60, down: 60})")
            await write(page, "input", "Why?")
            assert await turns(page, "document.body.innerText.includes('Held: Why?, free')")
            await page.key("Enter", 13)
            assert await turns(page, "document.body.innerText.includes('Held: nothing, busy')"), off
            done.set()
            assert await turns(page, "document.body.innerText.includes('Held: nothing, free')")
            await page.read("void document.activeElement.blur()")
            await page.rest()
            assert await page.read("document.querySelector('input').value") == ""


async def test_the_same_page_a_second_time_has_a_text_of_its_own() -> None:
    app = mw.App("back", public=None, components=None)

    @app.page("/{name}")
    def home(s: mw.Session) -> ui.Component:
        if s.params["name"] == "b":
            return ui.Page(ui.Text("Page b"), ui.Link(label="Again", href="/a"))
        return ui.Page(
            ui.Text("Page a"),
            ui.Input(value="", key="text", on_change=lambda s, v: None),
            ui.Link(label="Next", href="/b"),
        )

    @home.connect
    async def look_up(s: mw.Session, name: str) -> None:
        await asyncio.sleep(0.4 if name == "b" else 0)

    async with Page(app) as page:
        for text in ("The first", "Another"):
            await page.go("/a") if text == "The first" else await page.read(
                "void document.querySelector('a[href=\"/a\"]').click()"
            )
            assert await turns(page, "document.body.innerText.includes('Page a')")
            await page.read("void document.querySelector('a[href=\"/b\"]').click()")
            await write(page, "input", text)
            assert await turns(page, "document.body.innerText.includes('Page b')")
        assert await turns(page, f"{NOTICE} === 'The first\\nAnother'")


async def test_a_message_that_came_back_is_shown_when_its_page_is_left() -> None:
    app = mw.App("chats", public=None, components=None)
    got: list[str] = []
    done = asyncio.Event()

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        got.append(turn.text)
        async with turn.reply() as reply:
            await done.wait()
            await reply.text("Yes")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Link(label="Next", href="/next"), ui.Chat(key="c", on_message=answer, cls="h-60")
        )

    @app.page("/next")
    def after(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("The next page"))

    # The second goes off before the tab knows that a reply is being made.
    both = """(() => {
      const field = document.querySelector('textarea');
      const { set } = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
      const send = (text) => {
        set.call(field, text);
        field.dispatchEvent(new Event('input', { bubbles: true }));
        const enter = { key: 'Enter', keyCode: 13, bubbles: true, cancelable: true };
        setTimeout(() => field.dispatchEvent(new KeyboardEvent('keydown', enter)));
      };
      field.focus();
      send('First');
      setTimeout(() => send('Second'), 30);
    })()"""
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void Object.assign(line, {up: 150, down: 150})")
        await page.read(f"void {both}")
        assert await turns(page, "document.querySelector('textarea').value === 'Second'")
        await page.rest()
        assert got == ["First"]
        await page.tab.call("Input.insertText", text=" and more")
        await page.read("void document.querySelector('a[href=\"/next\"]').click()")
        assert await turns(page, "document.body.innerText.includes('The next page')")
        assert await turns(page, f"{NOTICE} === 'Second and more'")
        # Sent again after all, it has nothing to do with what is typed next.
        got.clear()
        await page.read("void sessionStorage.clear()")
        await page.go("/")
        await page.read(f"void (Object.assign(line, {{up: 150, down: 150}}), {both})")
        assert await turns(page, "document.querySelector('textarea').value === 'Second'")
        done.set()
        assert await turns(page, "document.body.innerText.includes('Yes')")
        await page.rest()
        await page.key("Enter", 13)
        assert await holds(lambda: got == ["First", "Second"])
        await page.tab.call("Input.insertText", text="Second thoughts")
        await page.read("void document.querySelector('a[href=\"/next\"]').click()")
        assert await turns(page, "document.body.innerText.includes('The next page')")
        await page.rest()
        assert await page.read(NOTICE) is None

"""A tab whose session ended while it was away: a laptop that slept for longer
than the app waits, or a server that was started again."""

import asyncio
from pathlib import Path
from typing import Any

from browser import Page, holds, needs_a_browser, turns
from fuzzing import LINE
from pydantic import BaseModel, Field, SecretStr

import millwork as mw
from millwork import ui

pytestmark = needs_a_browser

TEXT = "document.body.innerText"


def field(name: str) -> str:
    return f"document.querySelector('[data-field=\"/{name}\"] input')"


async def away(page: Page, doing: list[str]) -> None:
    """The line goes, the person goes on, and the session ends meanwhile."""
    await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
    for what in doing:
        await page.press(what)
    assert await holds(lambda: not page.app.sessions, 10)
    await page.read("void (line.off = false)")
    assert await turns(page, f"!{TEXT}.includes('Reconnecting')", 10)
    await page.rest()


async def test_what_no_session_heard_is_said_and_not_done(tmp_path: Path) -> None:
    class Note(BaseModel):
        text: str = ""

    app = mw.App("away", public=None, components=None, session_grace=0.3)
    heard: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(Note, key="note", on_submit=lambda s, note: heard.append(note.text)),
            ui.Input(key="line", clear_on_submit=True, on_submit=lambda s, v: heard.append(v)),
            ui.Button("Count", on_click=lambda s, _: heard.append("count")),
        )

    line = 'document.querySelector(\'[data-node$="/line"] input, input[data-node$="/line"]\')'
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.type("/text", "Draft")
        # Nothing was done, so there is nothing to say.
        await away(page, [])
        assert "come through" not in await page.read(TEXT)
        await page.read(f"void {line}.focus()")
        await page.tab.call("Input.insertText", text="Milk")
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await page.key("Enter", 13)
        assert await page.read(f"{line}.value") == ""
        await away(page, ["Count", "Save"])
        assert await turns(page, f"{TEXT}.includes('may not have come through')")
        assert heard == []
        # What was sent off is there to read, and so is the button to save.
        said = await page.read("document.querySelector('[data-slot=toast-description]').innerText")
        assert said == "Milk"
        assert await page.read(f"{field('text')}.value") == "Draft"
        await page.press("Save")
        assert await holds(lambda: heard == ["Draft"])


async def test_a_draft_goes_on_in_the_form_as_it_is_now() -> None:
    class Member(BaseModel):
        version: int = Field(0, json_schema_extra={"hidden": True})
        name: str = ""
        city: str = ""

    app = mw.App("draft", public=None, components=None, session_grace=0.3)
    held = Member(version=1, name="Eva", city="Utrecht")
    saved: list[Member] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Member, initial=held, on_submit=lambda s, m: saved.append(m)))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.type("/name", " Vos")
        held.version, held.city = 2, "Gouda"
        await away(page, [])
        await page.press("Save")
        # Someone else changed the record, which the person hears of first.
        assert await turns(page, f"{TEXT}.includes('Look it over and save again')")
        assert saved == []
        shown = [await page.read(f"{field(name)}.value") for name in ("name", "city")]
        assert shown == ["Eva Vos", "Gouda"]
        await page.press("Save")
        assert await holds(lambda: saved)
        assert saved == [Member(version=2, name="Eva Vos", city="Gouda")]


async def test_a_file_that_went_with_the_session_is_missed(tmp_path: Path) -> None:
    class Slip(BaseModel):
        paper: mw.FileRef | None = None

    app = mw.App("slip", public=None, components=None, session_grace=0.3)
    saved: list[str | None] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(Slip, on_submit=lambda s, v: saved.append(v.paper and v.paper.name)),
        )

    paper = tmp_path / "a.txt"
    paper.write_text("a")
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.choose(0, [paper])
        assert await turns(page, f"{TEXT}.includes('a.txt')")
        await page.rest()
        await away(page, [])
        await page.press("Save")
        assert await turns(page, f"{TEXT}.includes('a.txt is no longer there')")
        assert saved == []


async def test_a_choice_that_python_forgot_goes_back_to_where_it_starts() -> None:
    app = mw.App("choices", public=None, components=None, session_grace=0.3)
    heard: list[object] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def told(s: mw.Session, value: object) -> None:
            heard.append(value)

        return ui.Page(
            ui.Switch(label="Done only", key="told", on_change=told),
            ui.Switch(label="Large", key="own"),
            ui.Input(default="", key="note", on_change=told),
            ui.Tabs(
                ui.Tab(ui.Text("First"), id="one", label="One"),
                ui.Tab(ui.Input(key="within", default=""), id="two", label="Two"),
                key="tabs",
                on_change=told,
            ),
        )

    def at(key: str, inside: str) -> str:
        return f"document.querySelector('[data-node$=\"/{key}\"]')?.querySelector('{inside}')"

    async def shown() -> list[object]:
        switches = [
            await page.read(f"{at(k, '[role=switch]')}.ariaChecked") for k in ("told", "own")
        ]
        tab = await page.read("document.querySelector('[role=tab][aria-selected=true]').innerText")
        texts = await page.read(
            "[...document.querySelectorAll('input[type=text]')].map((e) => e.value)"
        )
        return [*switches, tab, texts]

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read(f"void {at('told', '[role=switch]')}.click()")
        await page.read(f"void {at('own', '[role=switch]')}.click()")
        await page.click("[role=tab]", "Two")
        for field in ("0", "1"):
            await page.read(f"void document.querySelectorAll('input[type=text]')[{field}].focus()")
            await page.tab.call("Input.insertText", text="Typed")
        await page.rest()
        assert (await shown())[:3] == ["true", "true", "Two"]
        heard.clear()
        await away(page, [])
        assert await turns(page, f"{at('told', '[role=switch]')}.ariaChecked === 'false'")
        # What Python was never told of is the tab's, and so is a text.
        assert await shown() == ["false", "true", "One", ["Typed", "Typed"]]
        # The text was heard before, and is not told once more.
        assert heard == []


async def test_what_went_into_a_dead_line_is_told_of_too() -> None:
    app = mw.App("dead", public=None, components=None, session_grace=0.3)
    heard: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Input(key="line", clear_on_submit=True, on_submit=lambda s, v: heard.append(v)),
            ui.Link(label="Other", href="/other"),
        )

    app.page("/other")(lambda s: ui.Page(ui.Text("The other page")))
    line = 'document.querySelector(\'[data-node$="/line"] input, input[data-node$="/line"]\')'
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # The line is gone, and nobody has noticed yet.
        await page.read("void (line.up = 1e7)")
        for text in ("Milk", "Eggs"):
            await page.read(f"void {line}.focus()")
            await page.tab.call("Input.insertText", text=text)
            await page.key("Enter", 13)
        await page.read("void (line.up = 0)")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('may not have come through')")
        assert heard == []
        # Both are there to read.
        said = await page.read("document.querySelector('[data-slot=toast-description]').innerText")
        assert said.split() == ["Milk", "Eggs"]
        # A page that was asked for meanwhile is gone to.
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await page.read("void document.querySelector('a[href=\"/other\"]').click()")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('The other page')")
        assert await page.read("location.pathname") == "/other"


async def test_a_text_that_is_saved_as_it_is_typed_goes_on() -> None:
    app = mw.App("saves", public=None, components=None, session_grace=0.3)
    held: dict[str, Any] = {"text": "", "amount": None}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def keep(name: str) -> Any:
            return lambda s, value: held.update({name: value})

        return ui.Page(
            ui.Textarea(value=held["text"], key="text", on_change=keep("text")),
            ui.NumberInput(value=held["amount"], key="amount", on_change=keep("amount")),
        )

    async def write(find: str, text: str) -> None:
        await page.read(f"void document.querySelector('{find}').focus()")
        await page.tab.call("Input.insertText", text=text)

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await write("textarea", "One.")
        await write("input", "2")
        await page.read("void document.activeElement.blur()")
        assert await holds(lambda: held == {"text": "One.", "amount": 2})
        await page.rest()
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await write("textarea", " Two.")
        await write("input", ".5")
        await page.read("void document.activeElement.blur()")
        await away(page, [])
        # What is stored is this tab's own text, and it goes on from there.
        assert await holds(lambda: held == {"text": "One. Two.", "amount": 2.5})
        assert "come through" not in await page.read(TEXT)


async def test_no_text_is_stored_where_it_was_not_typed() -> None:
    class Choice(BaseModel):
        record: int = 1

    app = mw.App("records", state=Choice, public=None, components=None, session_grace=0.3)
    notes = {1: "", 2: "", 3: ""}

    @app.page("/")
    def home(s: mw.Session[Choice]) -> ui.Component:
        def choose(s: mw.Session[Choice], _: None) -> None:
            s.state.record = 3

        def store(s: mw.Session[Choice], text: str) -> None:
            notes[s.state.record] = text

        return ui.Page(
            ui.Button("Third", on_click=choose),
            ui.Text(f"Record {s.state.record}"),
            ui.Textarea(value=notes[s.state.record], key="note", on_change=store),
        )

    note = "document.querySelector('textarea')"
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.press("Third")
        assert await turns(page, f"{TEXT}.includes('Record 3')")
        await page.read(f"void {note}.focus()")
        await page.tab.call("Input.insertText", text="Owes us 400")
        assert await holds(lambda: notes[3] == "Owes us 400")
        await page.read(f"void {note}.blur()")
        await page.rest()
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('Record 1') && {note}.value === ''")
        await page.rest()
        assert notes == {1: "", 2: "", 3: "Owes us 400"}


async def test_a_window_that_went_with_its_text_is_told_of() -> None:
    class Note(BaseModel):
        text: str = ""

    app = mw.App("sheet", public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def ask(s: mw.Session, _: None) -> None:
            await s.ask(ui.Form(Note, key="note"))

        return ui.Page(ui.Button("Ask", on_click=ask))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.press("Ask")
        assert await turns(page, f"!!{field('text')}")
        await page.type("/text", "Half of it")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('may not have come through')")


async def test_a_lost_entry_is_not_put_in_the_next_one() -> None:
    app = mw.App("till", public=None, components=None, session_grace=0.3)
    heard: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        entry = ui.Input(key="e", clear_on_submit=True, on_submit=lambda s, v: heard.append(v))
        return ui.Page(entry, ui.Input(default="", key="find", on_change=lambda s, v: None))

    entry = "document.querySelectorAll('input')[0]"
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read(f"void {entry}.focus()")
        # One that was heard, and changed nothing on the page.
        await page.tab.call("Input.insertText", text="1")
        await page.key("Enter", 13)
        assert await holds(lambda: heard == ["1"])
        await page.rest()
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await page.tab.call("Input.insertText", text="2")
        await page.key("Enter", 13)
        assert await holds(lambda: not page.app.sessions, 10)
        await page.read("void (line.off = false)")
        assert await turns(page, f"{TEXT}.includes('come through')", 10)
        await page.tab.call("Input.insertText", text="9")
        await page.key("Enter", 13)
        assert await holds(lambda: heard == ["1", "9"])
        # It is there to read, and the one that was heard is not.
        said = await page.read("document.querySelector('[data-slot=toast-description]').innerText")
        assert said == "2"


async def test_a_text_that_was_heard_is_not_told_twice() -> None:
    class Search(BaseModel):
        find: str = ""

    app = mw.App("search", state=Search, public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session[Search]) -> ui.Component:
        def find(s: mw.Session[Search], text: str) -> None:
            s.state.find = text

        found = s.state.find
        return ui.Page(ui.Input(default="", key="q", on_change=find), ui.Text(f"For: {found}."))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void document.querySelector('input').focus()")
        await page.tab.call("Input.insertText", text="mo")
        assert await turns(page, f"{TEXT}.includes('For: mo.')")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('For: .')")
        await page.rest()
        # The field keeps its own text, and says it when it is typed in.
        assert await page.read("document.querySelector('input').value") == "mo"
        assert "For: ." in await page.read(TEXT)
        await page.read("void document.querySelector('input').focus()")
        await page.tab.call("Input.insertText", text="s")
        assert await turns(page, f"{TEXT}.includes('For: mos.')")


async def test_a_text_that_was_not_saved_yet_is_shown() -> None:
    class Draft(BaseModel):
        title: str = ""
        body: str = "Start"

    app = mw.App("draft", state=Draft, public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session[Draft]) -> ui.Component:
        def keep(name: str) -> object:
            return lambda s, value: setattr(s.state, name, value)

        return ui.Page(
            ui.Input(value=s.state.title, key="title", on_change=keep("title")),
            ui.Textarea(value=s.state.body, key="body", on_change=keep("body")),
            ui.Text(f"Python has {s.state.title} and {s.state.body}."),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        for find, text in (("input", "A title"), ("textarea", "A text")):
            field = f"document.querySelector('{find}')"
            await page.read(f"void ({field}.focus(), {field}.select())")
            await page.tab.call("Input.insertText", text=text)
        assert await turns(page, f"{TEXT}.includes('Python has A title and A text.')")
        await page.read("void document.activeElement.blur()")
        await page.rest()
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('Python has and Start.')")
        said = await page.read("document.querySelector('[data-slot=toast-description]').innerText")
        assert said.splitlines() == ["A title", "A text"]


async def test_a_tab_that_nobody_typed_in_says_nothing_to_a_new_session() -> None:
    app = mw.App("idle", public=None, components=None, session_grace=0.3)
    held: dict[str, object] = {"note": "Old", "title": "Old title", "amount": 1.0}
    heard: list[object] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def keep(name: str) -> Any:
            def handler(s: mw.Session, value: object) -> None:
                heard.append(value)
                held[name] = value

            return handler

        note, title, amount = held["note"], held["title"], held["amount"]
        return ui.Page(
            ui.Textarea(default=note, key="note", on_change=keep("note")),
            ui.Input(default=title, key="title", on_change=keep("title")),
            ui.NumberInput(default=amount, key="amount", on_change=keep("amount")),
        )

    shown = "[...document.querySelectorAll('textarea, input')].map((e) => e.value)"
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # The note is typed in and stored, and someone else writes over it.
        await page.read(
            "void (document.activeElement, document.querySelector('textarea').select())"
        )
        await page.tab.call("Input.insertText", text="Mine")
        assert await holds(lambda: held["note"] == "Mine")
        heard.clear()
        held.update(note="Theirs", title="New title", amount=2.5)
        await away(page, [])
        assert await turns(page, f"{shown}.join() === 'Theirs,New title,2.5'")
        assert heard == [] and held["note"] == "Theirs"


async def test_a_text_in_a_dialog_that_closed_is_told_of() -> None:
    class Sheet(BaseModel):
        open: bool = False

    app = mw.App("dialog", state=Sheet, public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session[Sheet]) -> ui.Component:
        def show(s: mw.Session[Sheet], _: None) -> None:
            s.state.open = True

        note = ui.Input(default="", key="note", on_change=lambda s, v: None)
        return ui.Page(
            ui.Button("Show", on_click=show),
            ui.Dialog(note, title="Note", open=s.state.open, on_close=lambda s, _: None),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.press("Show")
        assert await turns(page, "!!document.querySelector('[role=dialog] input')")
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await page.read("void document.querySelector('[role=dialog] input').focus()")
        await page.tab.call("Input.insertText", text="A thought")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('A thought')")
        assert await page.read("document.querySelector('[role=dialog] input')") is None


async def test_a_secret_is_not_shown_when_it_is_lost() -> None:
    class Sheet(BaseModel):
        open: bool = False

    app = mw.App("secret", state=Sheet, public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session[Sheet]) -> ui.Component:
        def show(s: mw.Session[Sheet], _: None) -> None:
            s.state.open = True

        fields = [
            ui.Input(kind="password", key="p", on_change=lambda s, v: None),
            ui.Input(key="n", on_change=lambda s, v: None),
        ]
        return ui.Page(ui.Button("Show", on_click=show), *(fields if s.state.open else ()))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.press("Show")
        assert await turns(page, "document.querySelectorAll('input').length === 2")
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        for n, text in enumerate(("hunter2", "A name")):
            await page.read(f"void document.querySelectorAll('input')[{n}].focus()")
            await page.tab.call("Input.insertText", text=text)
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('may not have come through')")
        said = await page.read(TEXT)
        assert "A name" in said and "hunter2" not in said


async def test_entries_that_wait_for_a_slow_one_are_told_of_one_by_one() -> None:
    app = mw.App("counter", public=None, components=None, session_grace=0.3)
    taken: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def take(s: mw.Session, code: str) -> None:
            if taken:
                await asyncio.Event().wait()
            taken.append(code)

        return ui.Page(ui.Input(key="code", clear_on_submit=True, on_submit=take))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void document.querySelector('input').focus()")
        for n in range(1, 5):
            await page.tab.call("Input.insertText", text=f"C-{n}")
            await page.key("Enter", 13)
        assert await holds(lambda: taken == ["C-1"])
        await page.rest()
        await away(page, [])
        said = "document.querySelector('[data-slot=toast-description]')?.innerText"
        # The first was taken, and the page was drawn after it.
        assert await turns(page, f"{said} === 'C-2\\nC-3\\nC-4'")
        assert await page.read("document.querySelector('input').value") == ""


async def test_the_draft_of_a_window_that_is_shut_is_shown() -> None:
    class Sheet(BaseModel):
        open: bool = False

    class Report(BaseModel):
        title: str = ""
        dose: float = 0
        code: SecretStr = SecretStr("")

    app = mw.App("report", state=Sheet, public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session[Sheet]) -> ui.Component:
        def show(s: mw.Session[Sheet], _: None) -> None:
            s.state.open = True

        return ui.Page(
            ui.Button("Show", on_click=show),
            ui.Sheet(
                ui.Form(Report, key="report", on_submit=lambda s, report: None),
                ui.Textarea(default="", key="remark", on_submit=lambda s, text: None),
                title="Report",
                open=s.state.open,
                on_close=lambda s, _: None,
            ),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.press("Show")
        assert await turns(page, "!!document.querySelector('[role=dialog] form')")
        for find, text in (
            ('[data-field="/title"] input', "A title"),
            ('[data-field="/dose"] input', ".5"),
            ('[data-field="/code"] input', "hunter2"),
            ("[role=dialog] textarea", "A remark"),
        ):
            await page.read(f"void document.querySelector({find!r}).focus()")
            await page.tab.call("Input.insertText", text=text)
        await away(page, [])
        said = "document.querySelector('[data-slot=toast-description]')?.innerText"
        assert await turns(page, f"{said} === 'Title: A title\\nDose: 0.5\\nA remark'")


async def test_nobody_is_told_of_a_window_they_typed_nothing_in() -> None:
    class Sheet(BaseModel):
        open: bool = False

    class Report(BaseModel):
        title: str = ""

    app = mw.App("untouched", state=Sheet, public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session[Sheet]) -> ui.Component:
        def show(s: mw.Session[Sheet], _: None) -> None:
            s.state.open = True

        return ui.Page(
            ui.Button("Show", on_click=show),
            ui.Input(key="code", on_submit=lambda s, code: None),
            ui.Dialog(
                ui.Form(Report, key="report", on_submit=lambda s, report: None),
                ui.Input(key="line", on_change=lambda s, v: None),
                title="Report",
                open=s.state.open,
                on_close=lambda s, _: None,
            ),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # An entry that was sent long ago is with the app, also where the
        # field still shows it.
        await page.read("void document.querySelector('input').focus()")
        await page.tab.call("Input.insertText", text="A-1")
        await page.key("Enter", 13)
        await page.press("Show")
        assert await turns(page, "!!document.querySelector('[role=dialog] form')")
        await page.rest()
        await away(page, [])
        assert await turns(page, "!document.querySelector('[role=dialog]')")
        await page.rest()
        assert await page.read("document.querySelector('[data-slot=toast]')") is None


async def test_what_was_lost_is_remembered_until_there_is_a_page_to_tell_it_on() -> None:
    app = mw.App("twice", public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Input(key="line", clear_on_submit=True, on_submit=lambda s, v: None),
            ui.Textarea(value="", key="note", on_change=lambda s, v: None),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        for find, text in (("input", "Milk"), ("textarea", "A note")):
            await page.read(f"void document.querySelector({find!r}).focus()")
            await page.tab.call("Input.insertText", text=text)
            await page.key("Enter", 13)
        await page.read("void document.activeElement.blur()")
        # The next session is there, and the line goes before its page is.
        await page.read("void (line.breaks = 'mount')")
        await away(page, [])
        assert await page.read("line.breaks") is None
        said = "document.querySelector('[data-slot=toast-description]')?.innerText"
        assert await turns(page, f"({said} ?? '').includes('Milk')")
        assert "A note" in await page.read(said)


async def test_nothing_is_put_back_on_a_page_that_someone_leaves() -> None:
    app = mw.App("leaves", public=None, components=None, session_grace=0.3)

    class Note(BaseModel):
        text: str = ""

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def never(s: mw.Session, _: object) -> None:
            await asyncio.Event().wait()

        return ui.Page(
            ui.Link(label="There", href="/there"),
            ui.Form(Note, key="note", on_submit=never),
            ui.Chat(key="chat", on_message=never, cls="h-40"),
        )

    @app.page("/there")
    def there(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("Another page"))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        for find, text in (("form input", "A note"), ("[data-node$='/chat'] textarea", "Hello")):
            await page.read(f"void document.querySelector({find!r}).focus()")
            await page.tab.call("Input.insertText", text=text)
            if find == "form input":
                await page.read("void document.querySelector('form').requestSubmit()")
            else:
                await page.key("Enter", 13)
        await page.read("void document.querySelector('a[href=\"/there\"]').click()")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('Another page')")
        said = "document.querySelector('[data-slot=toast-description]')?.innerText"
        assert await turns(page, f"{said} === 'Text: A note\\nHello'")


async def test_a_text_that_a_colleague_wrote_over_is_shown_with_the_one_after_it() -> None:
    held = {"note": ""}
    changed = mw.Signal()

    def made() -> mw.App:
        app = mw.App("both", public=None, components=None, session_grace=0.3)

        @app.page("/")
        def home(s: mw.Session) -> ui.Component:
            async def slow(s: mw.Session, text: str) -> None:
                await s.task(asyncio.Event().wait())

            return ui.Page(ui.Textarea(key="note", value=held["note"], on_change=slow))

        @home.connect
        def follow(s: mw.Session) -> None:
            s.follow(changed)

        return app

    note = "document.querySelector('textarea')"
    said = "document.querySelector('[data-slot=toast-description]')?.innerText"

    async def put(page: Page, text: str) -> None:
        await page.read(f"void ({note}.focus(), {note}.select())")
        await page.tab.call("Input.insertText", text=text)
        await page.rest()
        await page.read(f"void {note}.blur()")

    for colleague in (False, True):
        held["note"] = ""
        async with Page(made()) as page:
            await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
            await page.go("/")
            await put(page, "The meating")
            if colleague:
                held["note"] = "Theirs"
                changed.fire()
                assert await turns(page, f"{note}.value === 'Theirs'")
            await put(page, "The meeting")
            await away(page, [])
            # What someone corrects is one text, and the last of it is all.
            # What a colleague put in between makes two of them.
            both = "The meating\nThe meeting" if colleague else "The meeting"
            assert await turns(page, f"{said} === {both!r}"), colleague


async def test_a_line_that_goes_before_the_new_page_is_there_brings_no_older_text() -> None:
    app = mw.App("anew", public=None, components=None, session_grace=0.3)
    held = {"note": ""}
    slow = {"s": 0.0}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def keep(s: mw.Session, text: str) -> None:
            held["note"] = text

        return ui.Page(ui.Textarea(key="note", value=held["note"], on_change=keep))

    @home.connect
    async def look_up(s: mw.Session) -> None:
        await asyncio.sleep(slow["s"])

    note = "document.querySelector('textarea')"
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
                await asyncio.sleep(0.3)
                assert await page.read(f"{note}.value") == typed

        await write("one")
        assert await holds(lambda: held["note"] == typed)
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        assert await holds(lambda: not app.sessions, 10)
        # The new session is there well before its page is, and what is typed
        # in between comes back after that, on a slow line.
        slow["s"] = 1.0
        await page.read("void Object.assign(line, {off: false, down: 700})")
        assert await holds(lambda: bool(app.sessions), 10)
        await write("two three four five six seven eight")
        assert await holds(lambda: held["note"] == typed, 10)
        for _ in range(40):
            assert await page.read(f"{note}.value") == typed
            await asyncio.sleep(0.05)


async def test_a_form_that_is_saved_as_its_session_is_lost_says_so() -> None:
    class Order(BaseModel):
        customer: str = ""

    app = mw.App("orders", public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Order, key="order", submit="Save", on_submit=lambda s, order: None))

    field = "document.querySelector('form input')"
    notice = "document.querySelector('[data-slot=toast]')?.innerText ?? ''"
    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read(f"void {field}.focus()")
        await page.tab.call("Input.insertText", text="The Swan")
        # A draft that nobody sent is still there, and there is nothing to say.
        await away(page, [])
        assert await page.read(f"{field}.value") == "The Swan"
        assert await page.read(notice) == ""
        # One that was sent looks the same, saved or not.
        await page.read(
            "void (line.up = 5000, document.querySelector('form button[type=submit]').click())"
        )
        await away(page, [])
        assert await turns(page, f"({notice}).includes('may not have come through')")
        # It is in the form, and not to be copied from there.
        assert await page.read(f"{field}.value") == "The Swan"
        assert "The Swan" not in await page.read(notice)
        assert await turns(page, "!document.querySelector('form button[type=submit]').disabled")
        # Unless it was typed over since.
        await page.read(
            "void (line.up = 5000, document.querySelector('form button[type=submit]').click(),"
            f" {field}.focus(), {field}.select())"
        )
        await page.tab.call("Input.insertText", text="The Crown")
        await away(page, [])
        assert await turns(page, f"({notice}).includes('The Swan')")
        assert await page.read(f"{field}.value") == "The Crown"


async def test_a_text_for_a_combobox_that_nobody_heard_is_shown() -> None:
    app = mw.App("trees", public=None, components=None, session_grace=0.3)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Combobox(
                key="tree",
                options=["Ash", "Oak"],
                allow_custom=True,
                value=None,
                on_change=lambda s, v: None,
            ),
            ui.Button("Elsewhere", on_click=lambda s, _: None),
        )

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        await page.read("void document.querySelector('[role=combobox]').focus()")
        await page.tab.call("Input.insertText", text="Hornbeam")
        await page.rest()
        # Taken as the field is left, and it does not get there.
        await page.read("void (line.up = 5000, document.activeElement.blur())")
        await away(page, [])
        said = "document.querySelector('[data-slot=toast-description]')?.innerText"
        assert await turns(page, f"{said} === 'Hornbeam'")


async def test_what_comes_back_after_a_session_is_lost_is_told_of_as_well() -> None:
    app = mw.App("again", public=None, components=None, session_grace=0.3)
    got: list[str] = []

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        got.append(turn.text)
        async with turn.reply() as reply:
            await reply.text("Yes")

    @app.page("/chat")
    def chat(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Chat(key="c", on_message=answer, cls="h-60"))

    @app.page("/entry")
    def entry(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Textarea(key="c", clear_on_submit=True, on_submit=lambda s, v: got.append(v))
        )

    said = "(document.querySelector('[data-slot=toast]')?.innerText ?? '')"
    for path, ctrl in (("/chat", 0), ("/entry", 2)):
        got.clear()
        async with Page(app) as page:
            await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
            await page.go(path)
            await page.read("void document.querySelector('textarea').focus()")
            await page.tab.call("Input.insertText", text="Once")
            # It is handled, and the answer gets lost with the session.
            await page.read("void (line.down = 5000)")
            for kind in ("keyDown", "keyUp"):
                await page.tab.call(
                    "Input.dispatchKeyEvent",
                    type=kind,
                    key="Enter",
                    code="Enter",
                    windowsVirtualKeyCode=13,
                    modifiers=ctrl,
                    **({"text": "\r"} if kind == "keyDown" else {}),
                )
            assert await holds(lambda: got == ["Once"])
            await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
            assert await holds(lambda: not app.sessions, 10)
            await page.read("void Object.assign(line, {off: false, down: 0})")
            assert await turns(page, "document.querySelector('textarea').value === 'Once'", 15)
            assert await turns(page, f"{said}.includes('may not have come through')"), path

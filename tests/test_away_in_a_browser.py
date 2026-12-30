"""A tab whose session ended while it was away: a laptop that slept for longer
than the app waits, or a server that was started again."""

import asyncio
from pathlib import Path

from browser import Page, needs_a_browser, turns
from fuzzing import LINE
from pydantic import BaseModel, Field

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
    await asyncio.sleep(0.7)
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
        # What was sent off is there again, and so is the button to save.
        assert await turns(page, f"{line}.value === 'Milk'")
        assert await page.read(f"{field('text')}.value") == "Draft"
        await page.press("Save")
        assert await turns(page, "true") and heard == ["Draft"]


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
        await page.rest()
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
        assert await turns(page, "true")
        assert (await shown())[:3] == ["true", "true", "Two"]
        heard.clear()
        await away(page, [])
        assert await turns(page, f"{at('told', '[role=switch]')}.ariaChecked === 'false'")
        # What Python was never told of is the tab's, and so is a text.
        assert await shown() == ["false", "true", "One", ["Typed", "Typed"]]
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
        # One is in the field again, and the other is there to read.
        assert await page.read(f"{line}.value") == "Milk"
        assert "Eggs" in await page.read(TEXT)
        # A page that was asked for meanwhile is gone to.
        await page.read("void (line.off = true, [...line.open].forEach((s) => s.drop()))")
        await page.read("void document.querySelector('a[href=\"/other\"]').click()")
        await away(page, [])
        assert await turns(page, f"{TEXT}.includes('The other page')")
        assert await page.read("location.pathname") == "/other"

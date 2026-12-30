"""What only a browser shows: a form filled in the way a person does it. The
page tests hand a handler its payload as given, so what the tab makes of
what is typed is seen here."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

import pytest
from browser import ALT, DRAWN, WINDOW, Page, needs_a_browser, turns
from pydantic import BaseModel, Field

import millwork as mw
from millwork import ui
from millwork.files import FileWriter
from millwork.nodes import Tone
from millwork.shot import _SETTLE
from millwork.theme import Theme

pytestmark = needs_a_browser


class Range(BaseModel):
    label: str = Field(min_length=1)
    upper: float | None = None


class Recode(BaseModel):
    type: Literal["recode"] = "recode"
    source: str = ""


class Bucket(BaseModel):
    type: Literal["bucket"] = "bucket"
    edges: str = ""


class Buckets(BaseModel):
    name: str = ""
    ranges: list[Range] = []
    steps: list[Annotated[Recode | Bucket, Field(discriminator="type")]] = []
    tags: list[str] = []


async def test_what_is_typed_in_a_row_of_a_list_is_what_the_form_submits() -> None:
    got: list[dict[str, Any]] = []
    app = mw.App("rows", public=None)

    def made(s: mw.Session, doc: Buckets) -> None:
        got.append(doc.model_dump())

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Buckets, key="f", submit="Make", on_submit=made))

    async with Page(app) as page:
        await page.press("Add range")
        await page.press("Add range")
        await page.press("Add steps")
        fields = await page.fields()
        assert "/ranges/0/label" in fields and "/ranges/1/upper" in fields
        assert "/steps/0/source" in fields
        await page.type("/ranges/0/label", "Low")
        await page.type("/ranges/0/upper", "100")
        await page.type("/steps/0/source", "q1")
        # The second range has no label, and is told so at its own field.
        await page.press("Make")
        assert got == []
        assert await page.said_at("/ranges/1/label") == ["This is required."]
        assert await page.said_at("/ranges/0/label") == []
        # A row that is taken out takes what was said of it along.
        await page.press("Remove", nth=1)
        assert "/ranges/1/label" not in await page.fields()
        assert await page.said_at("/ranges") == []
        await page.press("Add range")
        await page.type("/ranges/1/label", "High")
        await page.press("Make")
    assert got == [
        {
            "name": "",
            "ranges": [{"label": "Low", "upper": 100.0}, {"label": "High", "upper": None}],
            "steps": [{"type": "recode", "source": "q1"}],
            "tags": [],
        }
    ]


async def test_an_issue_with_no_field_of_its_own_is_said_at_the_field_above_it() -> None:
    app = mw.App("issues", public=None)

    def refuse(s: mw.Session, doc: Buckets) -> None:
        raise ui.FormIssues(
            [("/tags/1", "No such tag."), ("/owner", "Nobody owns this."), ("/name", "Taken.")]
        )

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Buckets, key="f", submit="Make", on_submit=refuse))

    async with Page(app) as page:
        await page.press("Make")
        assert await page.said_at("/name") == ["Taken."]
        assert await page.said_at("/tags") == ["No such tag."]
        assert await page.said_at(None) == ["Nobody owns this."]


async def test_the_button_that_adds_a_row_says_so_in_the_themes_words() -> None:
    theme = Theme(strings={"add_item": "{Item} toevoegen"})
    app = mw.App("words", public=None, theme=theme)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Buckets, key="f", on_submit=lambda s, doc: None))

    async with Page(app) as page:
        await page.press("Range toevoegen")
        assert "/ranges/0/label" in await page.fields()


class Shelf(BaseModel):
    seen: int = 0


async def test_the_query_of_an_address_is_the_pages_on_every_way_in() -> None:
    app = mw.App("query", state=Shelf, public=None)

    def more(s: mw.Session[Shelf], _: object) -> None:
        s.state.seen += 1

    @app.page("/")
    def home(s: mw.Session[Shelf]) -> ui.Page:
        return ui.Page(
            ui.Text(f"view={s.query.get('view', 'all')};seen={s.state.seen}", key="says"),
            ui.Link(label="Open", href="/?view=open"),
            ui.Link(label="Done", href="/?view=done&tag=a%20b"),
            ui.Link(label="All", href="/"),
            ui.Button("More", on_click=more),
        )

    async with Page(app) as page:
        origin = await page.read("location.origin")

        async def says(want: str) -> str:
            read = "document.querySelector(\"[data-node='root/says']\")?.textContent"
            for _ in range(100):
                if await page.read(read) == want:
                    break
                await asyncio.sleep(0.05)
            return f"{await page.read(read)} at {await page.read('location.search')!r}"

        async def follow(label: str) -> None:
            links = "[...document.querySelectorAll('a')]"
            await page.read(f"void {links}.find((a) => a.textContent === '{label}').click()")

        # The address a person was sent, or typed, opens the page it names.
        await page.tab.call("Page.navigate", url=origin + "/?view=open")
        assert await says("view=open;seen=0") == "view=open;seen=0 at '?view=open'"
        # A reload keeps the address, and with it the session and its state.
        await page.press("More")
        assert await says("view=open;seen=1") == "view=open;seen=1 at '?view=open'"
        await page.tab.call("Page.reload")
        assert await page.tab.value(DRAWN)
        assert await says("view=open;seen=1") == "view=open;seen=1 at '?view=open'"
        # A link to the same page with another query, and to it with none,
        # each change the address, and the history goes back through them.
        await follow("Done")
        assert await says("view=done;seen=1") == "view=done;seen=1 at '?view=done&tag=a%20b'"
        await follow("All")
        assert await says("view=all;seen=1") == "view=all;seen=1 at ''"
        await page.read("void history.back()")
        assert await says("view=done;seen=1") == "view=done;seen=1 at '?view=done&tag=a%20b'"
        await page.read("void history.back()")
        assert await says("view=open;seen=1") == "view=open;seen=1 at '?view=open'"
        await page.read("void history.forward()")
        assert await says("view=done;seen=1") == "view=done;seen=1 at '?view=done&tag=a%20b'"
        await page.read("void history.forward()")
        assert await says("view=all;seen=1") == "view=all;seen=1 at ''"


async def test_a_link_to_a_route_of_the_app_is_followed_by_the_browser() -> None:
    from starlette.responses import PlainTextResponse

    app = mw.App("routes", state=Shelf, public=None)
    asked: list[str] = []

    async def file(request: Any) -> PlainTextResponse:
        asked.append(str(request.url.path) + "?" + str(request.url.query))
        save = {"Content-Disposition": 'attachment; filename="notes.txt"'}
        return PlainTextResponse("notes", headers=save)

    async def plain(request: Any) -> PlainTextResponse:
        return PlainTextResponse("a page of the route's own")

    app.route("/raw/{name}", file)
    app.route("/plain", plain)

    def more(s: mw.Session[Shelf], _: object) -> None:
        s.state.seen += 1

    @app.page("/")
    def home(s: mw.Session[Shelf]) -> ui.Page:
        return ui.Page(
            ui.Text(f"seen={s.state.seen}", key="says"),
            ui.Link(label="Notes", href="/raw/notes.txt?v=2"),
            ui.Button("Later", on_click=lambda s, _: s.navigate("/raw/later.txt")),
            ui.Markdown("[Plain](/plain)"),
            ui.Button("More", on_click=more),
        )

    async with Page(app) as page:

        async def until(script: str, want: object) -> object:
            for _ in range(100):
                if await page.read(script) == want:
                    break
                await asyncio.sleep(0.05)
            return await page.read(script)

        async def follow(label: str) -> None:
            links = "[...document.querySelectorAll('a')]"
            await page.read(f"void {links}.find((a) => a.textContent === '{label}').click()")

        says = "document.querySelector(\"[data-node='root/says']\")?.textContent"
        # A file to save: the browser asks the route for it, and the page
        # stays as it is, with its session.
        await follow("Notes")
        for _ in range(100):
            if asked:
                break
            await asyncio.sleep(0.05)
        assert asked == ["/raw/notes.txt?v=2"]
        await page.press("Later")
        for _ in range(100):
            if len(asked) > 1:
                break
            await asyncio.sleep(0.05)
        assert asked[1:] == ["/raw/later.txt?"]
        await page.press("More")
        assert await until(says, "seen=1") == "seen=1"
        assert await page.read("location.pathname") == "/"
        # What a route answers with a page of its own is where the tab goes.
        await follow("Plain")
        assert await until("location.pathname", "/plain") == "/plain"
        said = "a page of the route's own"
        assert await until("document.body.innerText", said) == said


WIDTHS = """[...document.querySelectorAll("[data-node='root/%s'] th")].map(
  (th) => Math.round(th.getBoundingClientRect().width))"""


async def test_a_column_is_as_wide_as_it_says_in_pixels_or_as_a_length() -> None:
    app = mw.App("widths", public=None)
    rows = [{"id": 1, "a": "x", "b": "y", "c": "z"}]

    @app.page("/")
    def home(s: mw.Session) -> ui.Page:
        def table(width: int | str, key: str) -> ui.Table:
            columns = [ui.Column(key="a", width=width), ui.Column(key="b"), ui.Column(key="c")]
            return ui.Table(rows=rows, columns=columns, row_key="id", key=key)

        return ui.Page(table(320, "number"), table("20rem", "length"))

    async with Page(app) as page:
        await wide(page)
        number, length = await page.read(WIDTHS % "number"), await page.read(WIDTHS % "length")
        assert number[0] == 320 and length == number


EDGES = """(() => {
  const card = document.querySelector("[data-node='root/%s'] [data-slot=card]");
  const box = card.getBoundingClientRect();
  const row = card.querySelector("[data-slot=card-content] p").getBoundingClientRect();
  const round = (n) => Math.round(n);
  return [round(row.top - box.top), round(box.bottom - row.bottom), round(row.left - box.left)];
})()"""


async def test_a_card_without_padding_is_filled_to_its_edges() -> None:
    app = mw.App("flush", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Page:
        def row() -> ui.Text:
            return ui.Text("Row", cls="block border-b px-4 py-3")

        return ui.Page(
            ui.Card(row(), padding=False, key="bare"),
            ui.Card(row(), padding=False, title="Rows", key="titled"),
            ui.Card(row(), padding=False, footer=ui.Text("Foot"), key="footed"),
            ui.Card(row(), key="padded"),
        )

    async with Page(app) as page:
        # Nothing between what the card holds and its edge on any side.
        assert await page.read(EDGES % "bare") == [0, 0, 0]
        # A title keeps the room above it, and what is under it still
        # reaches the sides and the bottom.
        top, bottom, left = await page.read(EDGES % "titled")
        assert top > 40 and (bottom, left) == (0, 0)
        # With a footer under it, it still starts at the top edge.
        top, _, left = await page.read(EDGES % "footed")
        assert (top, left) == (0, 0)
        # A card with its padding has it all around.
        assert await page.read(EDGES % "padded") == [16, 16, 16]


LINES = """Object.fromEntries([...document.querySelectorAll("%s a")].map((a) => [
  a.textContent.trim(), getComputedStyle(a).textDecorationLine,
]))"""


async def test_the_header_draws_a_line_under_the_link_of_the_page_it_is_on() -> None:
    app = mw.App("places", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def links() -> list[ui.Link]:
            return [
                ui.Link(label="Overview", href="/"),
                ui.Link(label="Bills", href="/bills", active=True),
            ]

        return ui.Page(
            ui.Header(title="Places", logo=False, links=links()), ui.Row(*links(), key="row")
        )

    async with Page(app) as page:
        await wide(page)
        assert await page.read(LINES % "header nav") == {"Overview": "none", "Bills": "underline"}
        # Anywhere else a link is underlined, the current one and the others.
        assert await page.read(LINES % "[data-node='root/row']") == {
            "Overview": "underline",
            "Bills": "underline",
        }


# Where a field of a form stands in the window, and how wide it is.
PLACED = """(() => {
  const at = (f) => document.querySelector(`[data-field="${f}"]`).getBoundingClientRect();
  const box = (f) => [at(f).left, at(f).top, at(f).width].map(Math.round);
  return Object.fromEntries(%s.map((f) => [f, box(f)]));
})()"""


async def test_a_row_that_becomes_another_variant_keeps_what_both_have() -> None:
    class Part(BaseModel):
        name: str = ""
        amount: float = 1

    class Oven(BaseModel):
        kind: Literal["oven"] = "oven"
        id: int | None = Field(default=None, json_schema_extra={"hidden": True})
        ref: str = ""
        title: str = ""
        minutes: int = 30
        degrees: int = 180

    class Rest(BaseModel):
        kind: Literal["rest"] = "rest"
        id: int | None = Field(default=None, json_schema_extra={"hidden": True})
        ref: str = ""
        title: str = ""
        minutes: int = 30

    class Side(BaseModel):
        parts: list[Part] = []

    class Recipe(BaseModel):
        name: str = ""
        serves: int = 4
        parts: list[Part] = []
        step: Annotated[Oven | Rest, Field(discriminator="kind")] = Oven()
        side: Side = Side()

    got: list[dict[str, Any]] = []
    app = mw.App("variants", public=None)
    start = Recipe(
        parts=[Part(name="Flour", amount=500)],
        step=Oven(id=7, ref="r-7", minutes=12, degrees=250),
        side=Side(parts=[Part(name="Oil", amount=2)]),
    )

    def made(s: mw.Session, recipe: Recipe) -> None:
        got.append(recipe.step.model_dump())

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        # One field a row holds unseen is left out by the model, the other
        # by the form.
        hide = {"/step/ref": {"widget": "hidden"}}
        return ui.Page(
            ui.Form(
                Recipe,
                initial=start,
                layout=2,
                labels={"/side": {"label": "On the side"}},
                overrides=hide,
                submit="Make",
                on_submit=made,
            )
        )

    async with Page(app) as page:
        await wide(page)
        await page.type("/step/title", "Typed by hand")
        await page.click('[data-field="/step"] [role=combobox]')
        await page.click("[role=option]", "Rest")
        assert "/step/degrees" not in await page.fields()
        await page.press("Make")
        # Back again, the oven has its own degrees and what the row kept.
        await page.click('[data-field="/step"] [role=combobox]')
        await page.click("[role=option]", "Oven")
        await page.press("Make")
        # In a form of two columns a list and a union lie across both, and
        # the fields of a row stand in the same two.
        fields = ["/name", "/serves", "/parts", "/parts/0/name", "/parts/0/amount", "/step"]
        fields += ["/side", "/side/parts/0/name", "/side/parts/0/amount"]
        at = await page.read(PLACED % json.dumps(fields))
        heading = await page.read(
            """document.querySelector('[data-field="/side"] > legend').textContent"""
        )
    assert got == [
        {"kind": "rest", "id": 7, "ref": "r-7", "title": "Typed by hand", "minutes": 12},
        {
            "kind": "oven",
            "id": 7,
            "ref": "r-7",
            "title": "Typed by hand",
            "minutes": 12,
            "degrees": 180,
        },
    ]
    whole = at["/serves"][0] + at["/serves"][2] - at["/name"][0]
    assert at["/parts"][2] == whole and at["/step"][2] == whole
    assert at["/parts/0/name"][1] == at["/parts/0/amount"][1]
    assert at["/parts/0/name"][0] < at["/parts/0/amount"][0]
    # A model in the model is one column wide, where the fields of a row
    # stand under each other, and it is headed by what the form calls it.
    assert at["/side"][2] < whole / 2
    assert at["/side/parts/0/name"][0] == at["/side/parts/0/amount"][0]
    assert at["/side/parts/0/name"][1] < at["/side/parts/0/amount"][1]
    assert heading == "On the side"


async def test_a_select_given_new_options_and_a_value_of_them_keeps_that_value() -> None:
    class Choice(BaseModel):
        options: list[str] = ["a", "b"]
        value: str | None = "a"

    picked: list[str | None] = []
    app = mw.App("select", state=Choice, public=None)

    def pick(s: mw.Session[Choice], value: str | None) -> None:
        picked.append(value)
        s.state.value = value

    def swap(s: mw.Session[Choice], _: Any) -> None:
        s.state.options = ["x", "y"]
        s.state.value = "x"

    def back(s: mw.Session[Choice], _: Any) -> None:
        # With the option the select began at among the new ones.
        s.state.options = ["a", "c"]
        s.state.value = "c"

    @app.page("/")
    def home(s: mw.Session[Choice]) -> ui.Component:
        return ui.Page(
            ui.Select(key="sel", options=s.state.options, value=s.state.value, on_change=pick),
            ui.Button("swap", key="swap", on_click=swap),
            ui.Button("back", key="back", on_click=back),
        )

    shown = "document.querySelector('[data-slot=select-value]').textContent.trim()"
    async with Page(app) as page:
        # A select the person has used, which is when it knows its options.
        await page.click("[role=combobox]")
        await page.click("[role=option]", "b")
        assert picked == ["b"] and await page.read(shown) == "b"
        await page.press("swap")
        # The page chose, and the select has nothing of its own to say.
        assert picked == ["b"]
        assert await page.read(shown) == "x"
        # A key on the closed select still picks the option it starts.
        await page.read("document.querySelector('[role=combobox]').focus()")
        for kind in ("keyDown", "keyUp"):
            await page.tab.call("Input.dispatchKeyEvent", type=kind, key="y", code="KeyY")
        await page.rest()
        assert picked == ["b", "y"] and await page.read(shown) == "y"
        await page.press("back")
        assert picked == ["b", "y"] and await page.read(shown) == "c"


async def test_a_reset_puts_back_the_default_the_handler_gave_with_it() -> None:
    class Search(BaseModel):
        words: str = ""

    app = mw.App("search", state=Search, public=None)

    def keep(s: mw.Session[Search], words: str) -> None:
        s.state.words = words

    def clear(s: mw.Session[Search], _: Any) -> None:
        s.state.words = ""
        s.reset("words")

    @app.page("/")
    def home(s: mw.Session[Search]) -> ui.Component:
        return ui.Page(
            # The draft is kept in the state, so that a reload has it.
            ui.Input(default=s.state.words, key="words", on_change=keep),
            ui.Button("Clear", key="clear", on_click=clear),
            ui.Text(f"kept: {s.state.words}.", key="kept"),
        )

    typed = "document.querySelector('input').value"
    async with Page(app) as page:
        await page.read("document.querySelector('input').focus()")
        await page.tab.call("Input.insertText", text="walnut")
        assert await shows(page, "kept: walnut.")
        await page.press("Clear")
        assert await shows(page, "kept: .")
        assert await page.read(typed) == ""


async def test_a_reset_puts_a_field_the_page_owns_back_to_what_the_page_holds() -> None:
    class Held(BaseModel):
        count: int = 4
        name: str = "abc"

    app = mw.App("held", state=Held, public=None)

    def count(s: mw.Session[Held], value: float | None) -> None:
        if value is None:
            s.reset("count")
        else:
            s.state.count = int(value)

    def name(s: mw.Session[Held], text: str) -> None:
        if text.isalpha():
            s.state.name = text
        else:
            s.reset("name")

    @app.page("/")
    def home(s: mw.Session[Held]) -> ui.Component:
        return ui.Page(
            ui.NumberInput(value=s.state.count, min=1, on_change=count, key="count"),
            ui.Input(value=s.state.name, on_change=name, key="name"),
            ui.Text(f"held: {s.state.count} {s.state.name}.", key="held"),
        )

    def field(key: str) -> str:
        return f"document.querySelector({json.dumps(f'[data-node="root/{key}"] input')})"

    async def comes_to(key: str, text: str) -> bool:
        for _ in range(100):
            if await page.read(field(key) + ".value") == text:
                return True
            await asyncio.sleep(0.05)
        return False

    async with Page(app) as page:
        # A number that is emptied is turned down, and the field has it back.
        await page.read(field("count") + ".select()")
        await page.key("Backspace", 8)
        assert await page.read(field("count") + ".value") == ""
        await page.key("Enter", 13)
        assert await comes_to("count", "4")
        # So has a text, with the keyboard still in it for what is typed next.
        await page.read(field("name") + ".focus()")
        await page.tab.call("Input.insertText", text="1")
        assert await comes_to("name", "abc")
        assert await page.read(f"document.activeElement === {field('name')}")
        await page.tab.call("Input.insertText", text="d")
        assert await shows(page, "held: 4 abcd.")
        assert await page.read(field("name") + ".value") == "abcd"


async def test_a_bar_whose_task_failed_says_what_went_wrong() -> None:
    class Reading(BaseModel):
        job: mw.Task | None = None

    app = mw.App("read", state=Reading, public=None)

    async def read() -> None:
        mw.progress().set(0.3, "Reading")
        raise mw.Failed("the file is not UTF-8")

    def start(s: mw.Session[Reading], _: Any) -> None:
        s.state.job = s.task(read, label="Read", quiet=True)

    @app.page("/")
    def home(s: mw.Session[Reading]) -> ui.Component:
        job = s.state.job
        return ui.Page(
            ui.Button("Start", key="start", on_click=start),
            ui.Progress(task=job, key="bar") if job else None,
        )

    async with Page(app) as page:
        await page.press("Start")
        # The reason, and not the last thing the work said of itself.
        assert await shows(page, "the file is not UTF-8", "[data-slot=progress]")
        assert "Reading" not in await page.read("document.body.textContent")


async def test_a_link_to_a_heading_of_its_own_page_scrolls_to_it() -> None:
    app = mw.App("guide", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Link(label="To the setup", href="#setup"),
            *(ui.Text(f"Line {i}.") for i in range(200)),
            ui.Markdown("## Setup"),
            *(ui.Text(f"Step {i}.") for i in range(200)),
        )

    top = "Math.round(document.getElementById('setup').getBoundingClientRect().top)"
    async with Page(app) as page:
        assert await page.read(top) > 1000
        await page.click("a", "To the setup")
        for _ in range(100):
            if await page.read(top) < 200:
                break
            await asyncio.sleep(0.05)
        assert await page.read(top) < 200
        assert await page.read("location.hash") == "#setup"
        # The page is the one it was: no drawing came for it.
        assert await page.read("document.querySelector('a').textContent") == "To the setup"


async def test_a_link_to_a_heading_in_the_panel_of_a_narrow_window_scrolls_to_it() -> None:
    app = mw.App("guide", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Sidebar(ui.Link(label="To the setup", href="#setup")),
            *(ui.Text(f"Line {i}.") for i in range(200)),
            ui.Markdown("## Setup"),
            *(ui.Text(f"Step {i}.") for i in range(200)),
        )

    top = "Math.round(document.getElementById('setup').getBoundingClientRect().top)"
    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=600,
            height=700,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        await page.click("[data-slot=sidebar-trigger]")
        assert await page.read("document.querySelector('[role=dialog]') !== null")
        await page.click("[role=dialog] a", "To the setup")
        for _ in range(100):
            if await page.read(top) < 200:
                break
            await asyncio.sleep(0.05)
        # The panel has closed by the time the page is still, and the page
        # is where the link sent it.
        await page.rest()
        assert await page.read("document.querySelector('[role=dialog]') === null")
        assert await page.read(top) < 200


async def test_copied_is_said_only_of_what_was_copied() -> None:
    app = mw.App("copy", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Button("Copy", key="copy", on_click=lambda s, _: s.clipboard("text")))

    def writes(how: str) -> str:
        # The browser's own answer is the machine's to give, so it is given here.
        return (
            "Object.defineProperty(navigator.clipboard, 'writeText',"
            f" {{ configurable: true, value: () => Promise.{how} }})"
        )

    said = "[...document.querySelectorAll('[data-slot=toast-title]')].map((e) => e.textContent)"
    async with Page(app) as page:
        await page.read(writes("reject(new Error('refused'))"))
        await page.press("Copy")
        assert await page.read(said) == ["Copying failed"]
        await page.read(writes("resolve()"))
        await page.press("Copy")
        assert "Copied" in await page.read(said)


async def say(page: Page, within: str, text: str) -> None:
    """Type ``text`` into the composer of the chat in ``within`` and send it."""
    focused = await page.read(
        f"(() => {{ const t = document.querySelector({json.dumps(within + ' textarea')});"
        " if (!t) return false; t.focus(); return true; })()"
    )
    assert focused, f"no composer in {within}"
    await page.tab.call("Input.insertText", text=text)
    for kind in ("keyDown", "keyUp"):
        await page.tab.call(
            "Input.dispatchKeyEvent",
            type=kind,
            key="Enter",
            code="Enter",
            windowsVirtualKeyCode=13,
            text="\r" if kind == "keyDown" else "",
        )
    # A spinner turns from here on, so the page does not come to rest.
    await page.rest(800)


async def shows(page: Page, words: str, within: str = "body") -> bool:
    """Whether the page comes to say ``words``, given a few seconds."""
    read = f"document.querySelector({json.dumps(within)})?.textContent ?? ''"
    for _ in range(100):
        if words in await page.read(read):
            return True
        await asyncio.sleep(0.05)
    return False


async def test_a_reply_on_its_way_is_there_after_a_reload_and_after_another_page() -> None:
    import threading

    more = threading.Event()
    app = mw.App("midway", public=None)

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await reply.text("The first half.")
            async with reply.step("Looking it up"):
                await asyncio.to_thread(more.wait, 20)
            await reply.text("The second half.")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Chat(key="c", on_message=answer, show_steps="full", cls="h-[20rem]"),
            ui.Link(label="Elsewhere", href="/b"),
        )

    @app.page("/b")
    def other(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Link(label="Back", href="/"))

    async def follow(page: Page, label: str) -> None:
        links = "[...document.querySelectorAll('a')]"
        await page.read(f"void {links}.find((a) => a.textContent === '{label}').click()")

    try:
        async with Page(app) as page:
            await say(page, "main", "A question")
            assert await shows(page, "The first half.")
            # A tab that is loaded again has nothing of what was streamed
            # to it before, and is told the reply as far as it has come.
            await page.tab.call("Page.reload")
            assert await page.tab.value(DRAWN)
            assert await shows(page, "The first half."), "gone after a reload"
            assert await shows(page, "Looking it up")
            # A chat that left the page and came back has it as well.
            await follow(page, "Elsewhere")
            assert await shows(page, "Back")
            await follow(page, "Back")
            assert await shows(page, "The first half."), "gone after another page"
            more.set()
            assert await shows(page, "The second half.")
            await page.rest()
            said = await page.read("document.querySelector('main').textContent")
            assert said.count("The first half.") == 1
    finally:
        more.set()


async def test_a_question_in_a_reply_is_answered_with_a_button_and_says_what_was_chosen() -> None:
    app = mw.App("asks", public=None)
    got: list[str | None] = []

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await reply.text("Archive holds 14 files.")
            chosen = await reply.ask(
                "Delete the 14 files?",
                "Nothing links to them.",
                options={"no": "Keep them", "yes": "Delete"},
                primary="yes",
            )
            got.append(chosen)
            await reply.text("Deleted." if chosen == "yes" else "Kept.")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Chat(key="c", on_message=answer, cls="h-[30rem]"))

    questions = (
        "[...document.querySelectorAll('[data-slot=question]')].map((q) => ["
        "q.hasAttribute('data-open'), q.textContent,"
        " [...q.querySelectorAll('button')].map((b) => b.textContent)])"
    )
    statuses = "[...document.querySelectorAll('[role=status]')].map((e) => e.textContent)"
    async with Page(app) as page:
        await say(page, "main", "Clean up")
        assert await shows(page, "Delete the 14 files?")
        asked = "Delete the 14 files?Nothing links to them.Keep themDelete"
        assert await page.read(questions) == [[True, asked, ["Keep them", "Delete"]]]
        # The question is what says that the reply waits, and Stop is there.
        assert await page.read(statuses) == []
        assert "Stop" in await page.read("document.querySelector('main').textContent")
        # A tab that is loaded again has the question, and can answer it.
        await page.tab.call("Page.reload")
        assert await page.tab.value(DRAWN)
        assert await shows(page, "Delete the 14 files?"), "gone after a reload"
        assert await page.read(questions) == [[True, asked, ["Keep them", "Delete"]]]
        await page.press("Delete")
        assert await shows(page, "Deleted.")
        await page.rest()
        assert got == ["yes"]
        # Answered, it says what was chosen and has no button left.
        assert await page.read(questions) == [[False, "Delete the 14 files?Delete", []]]
        # A reply that is stopped leaves its question as one nobody answered.
        await say(page, "main", "Again")
        assert await shows(page, "Nothing links to them.")
        await page.press("Stop")
        assert await shows(page, "Not answered")
        await page.rest()
        assert got == ["yes"]
        assert (await page.read(questions))[1] == [False, "Delete the 14 files?Not answered", []]


async def test_a_reply_on_its_way_is_said_in_the_chat_and_on_the_assistants_button() -> None:
    import asyncio
    import threading

    # The server has a thread of its own, so the test holds a reply back
    # with an event of threads.
    hold = {"page": threading.Event(), "helper": threading.Event()}
    tidy = threading.Event()
    app = mw.App("waits", public=None)

    def answers(name: str) -> Any:
        async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
            await asyncio.to_thread(hold[name].wait, 20)
            async with turn.reply() as reply:
                await reply.text(f"Answer from the {name}.")
            if name == "page":
                # What a handler does after its reply, saving it say.
                await asyncio.to_thread(tidy.wait, 20)

        return answer

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Chat(key="page", on_message=answers("page"), waiting="dots", cls="h-[20rem]"),
            ui.Assistant(ui.Chat(key="helper", on_message=answers("helper")), key="a"),
        )

    waiting = (
        "[...document.querySelectorAll('[role=status]')].map((e) => e.ariaLabel || e.textContent)"
    )
    button = "document.querySelector('button[aria-expanded]')"
    async with Page(app) as page:
        # Wide enough for the assistant to be a window and not a sheet.
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=1100,
            height=700,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        await say(page, "main", "A question")
        assert await page.read(waiting) == ["Thinking"]
        hold["page"].set()
        await page.rest()
        # The answer is there and its handler is not done: Stop still
        # shows, and nothing says that more is on its way.
        said = await page.read("document.body.textContent")
        assert said.count("Answer from the page.") == 1
        assert await page.read(
            "[...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Stop')"
        )
        assert await page.read(waiting) == []
        tidy.set()
        await page.rest()
        assert await page.read(waiting) == []

        await page.click("button[aria-expanded]")
        await say(page, "[role=dialog]", "Another")
        assert await page.read(waiting) == ["Thinking"]
        await page.click("button[aria-label=Minimize]", at_most=800)
        assert await page.read(f"{button}.ariaBusy") == "true"
        assert await page.read(f"{button}.ariaLabel") == "Assistant"
        hold["helper"].set()
        await page.rest()
        # The reply came while the window was minimized, which the button says.
        assert await page.read(f"{button}.ariaBusy") is None
        assert await page.read(f"{button}.ariaLabel") == "Assistant, New reply"
        await page.click("button[aria-expanded]")
        await page.click("button[aria-label=Minimize]")
        assert await page.read(f"{button}.ariaLabel") == "Assistant"


async def test_the_assistant_is_at_hand_over_a_dialog_and_under_no_highlight() -> None:
    class Order(BaseModel):
        customer: str = ""
        amount: float | None = None

    class Desk(BaseModel):
        ordering: bool = False
        asked: list[str] = []

    app = mw.App("layers", state=Desk, public=None)

    async def answer(s: mw.Session[Desk], turn: mw.ChatTurn) -> None:
        s.state.asked.append(turn.text)
        async with turn.reply() as reply:
            await reply.text("The amount comes next.")
        s.highlight("order/amount")

    def order(s: mw.Session[Desk], _: Any) -> None:
        s.state.ordering = True

    def done(s: mw.Session[Desk], _: Any = None) -> None:
        s.state.ordering = False

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        return ui.Page(
            ui.Button("New order", key="new", on_click=order),
            ui.Button("Mark", key="mark", on_click=lambda s, _: s.highlight("wide")),
            # Wide enough to lie partly under the assistant's window.
            ui.Card(ui.Text("An order. " * 60), key="wide", title="Orders"),
            ui.Text(f"asked {len(s.state.asked)}", key="asked"),
            ui.Dialog(
                ui.Form(Order, key="order", on_submit=done),
                key="dialog",
                title="New order",
                open=s.state.ordering,
                on_close=done,
            ),
            ui.Assistant(
                ui.Select(key="tone", options=["Brief", "Thorough"], default="Brief"),
                ui.Chat(key="helper", on_message=answer),
                key="a",
            ),
        )

    now = """(() => {
      const over = document.querySelector('[role=dialog][data-mw-over]');
      return {
        dialog: !!document.querySelector('[data-slot=dialog-content]'),
        assistant: !!over && !over.hidden,
        heard: !document.querySelector('button[data-mw-over], [role=dialog][data-mw-over]')
          ?.closest('[aria-hidden=true]'),
        frames: [...document.querySelectorAll('.mw-mark')]
          .filter((m) => m.style.display !== 'none').map((m) => Number(m.style.zIndex)),
        window: over ? Number(getComputedStyle(over).zIndex) : null,
        asked: document.body.textContent.includes('asked 1'),
      };
    })()"""
    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=1100,
            height=700,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        # A highlight on the page lies under the window that covers part of it.
        await page.click("button[data-mw-over]")
        await page.press("Mark")
        await page.rest(1500)
        seen = await page.read(now)
        assert seen["assistant"] and len(seen["frames"]) == 1
        assert seen["frames"][0] < seen["window"]
        # What a field in the window opens lies over the window.
        await page.click("[data-mw-over] [role=combobox]", at_most=1500)
        on_top = await page.read(
            "(() => { const o = [...document.querySelectorAll('[role=option]')]"
            ".find((o) => o.textContent.trim() === 'Thorough'); if (!o) return 'no list';"
            " const r = o.getBoundingClientRect();"
            " const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);"
            " return at && at.closest('[role=option]') ? 'the option' : 'something else'; })()"
        )
        assert on_top == "the option"
        await page.click("[role=option]", "Thorough", at_most=1500)
        await page.click("button[aria-label=Minimize]", at_most=1500)

        # With a dialog open the button is there to press, and pressing it
        # is no press outside the dialog.
        await page.press("New order")
        await page.click("button[data-mw-over]")
        seen = await page.read(now)
        assert seen["dialog"] and seen["assistant"] and seen["heard"]

        # What is asked there arrives, and the field it points at in the
        # dialog is framed over the dialog and under the window.
        await page.read("document.querySelector('[data-mw-over] textarea').focus()")
        await page.tab.call("Input.insertText", text="What comes next?")
        for kind in ("keyDown", "keyUp"):
            await page.tab.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key="Enter",
                code="Enter",
                windowsVirtualKeyCode=13,
                text="\r" if kind == "keyDown" else "",
            )
        await page.rest(1500)
        seen = await page.read(now)
        assert seen["asked"] and seen["dialog"] and seen["assistant"]
        assert len(seen["frames"]) == 1 and 50 < seen["frames"][0] < seen["window"]

        # Escape in the window minimizes the window, and in the dialog
        # closes the dialog.
        await page.read("document.querySelector('[data-mw-over] textarea').focus()")
        await page.key("Escape", 27)
        seen = await page.read(now)
        assert seen["dialog"] and not seen["assistant"]
        await page.click('[data-field="/customer"] input', at_most=1500)
        await page.key("Escape", 27)
        assert not (await page.read(now))["dialog"]


async def test_a_question_and_a_dialog_that_cannot_be_dismissed_lie_over_the_assistant() -> None:
    class Desk(BaseModel):
        ordering: bool = False
        agreeing: bool = False
        wiped: bool = False

    app = mw.App("urgent", state=Desk, public=None)

    def set_to(name: str, value: bool) -> Any:
        return lambda s, _=None: setattr(s.state, name, value)

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Button("New order", key="new", on_click=set_to("ordering", True)),
            ui.Button("Terms", key="terms", on_click=set_to("agreeing", True)),
            ui.Text(f"wiped {st.wiped}", key="wiped"),
            ui.Dialog(
                ui.Text("An order."),
                key="order",
                title="New order",
                open=st.ordering,
                on_close=set_to("ordering", False),
            ),
            ui.Dialog(
                ui.Button("Agree", key="agree", on_click=set_to("agreeing", False)),
                key="must",
                title="The terms",
                open=st.agreeing,
                dismissable=False,
            ),
            ui.Assistant(
                ui.Select(key="tone", options=["Brief", "Thorough"], default="Brief"),
                ui.Button(
                    "Wipe", key="wipe", confirm="Delete everything?", on_click=set_to("wiped", True)
                ),
                key="a",
            ),
        )

    heard = "!document.querySelector('[role=dialog][data-mw-over]').closest('[aria-hidden=true]')"
    dialogs = "document.querySelectorAll('[data-slot=dialog-content]').length"
    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=1000,
            height=700,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        await page.click("button[data-mw-over]")

        # A question asked from the window lies over the window, all of it.
        await page.press("Wipe")
        assert await page.on_top("[data-slot=dialog-content] button", "OK")
        assert not await page.read(heard)
        await page.click("[data-slot=dialog-content] button", "OK")
        assert "wiped True" in await page.read("document.body.textContent")
        assert await page.read(heard)

        # Escape in a list the window opened closes the list, and leaves a
        # dialog of the page as it is.
        await page.press("New order")
        await page.click("[data-mw-over] [role=combobox]")
        assert await page.on_top("[role=option]", "Thorough")
        await page.key("Escape", 27)
        assert await page.read(dialogs) == 1
        assert not await page.read("document.querySelector('[role=option]')?.checkVisibility()")
        # Nor does dragging the window by its header close the dialog.
        at = await page.read(
            "(() => { const r = document.querySelector('[role=dialog][data-mw-over]')"
            ".getBoundingClientRect(); return [r.x + 60, r.y + 20]; })()"
        )
        for kind, x in (
            ("mousePressed", at[0]),
            ("mouseMoved", at[0] - 30),
            ("mouseReleased", at[0] - 30),
        ):
            await page.tab.call(
                "Input.dispatchMouseEvent",
                type=kind,
                x=x,
                y=at[1],
                button="left",
                buttons=1,
                clickCount=1,
            )
        await page.rest()
        assert await page.read(dialogs) == 1
        # With the keyboard nowhere, Escape is the dialog's again, though
        # the assistant was what the person used last.
        await page.read("document.activeElement.blur()")
        assert await page.read("document.activeElement === document.body")
        await page.key("Escape", 27)
        assert await page.read(dialogs) == 0

        # A dialog that cannot be dismissed keeps the assistant under it.
        await page.press("Terms")
        assert not await page.on_top("[role=dialog][data-mw-over] [role=combobox]")
        assert not await page.read(heard)
        await page.click("[data-slot=dialog-content] button", "Agree")
        assert await page.on_top("[role=dialog][data-mw-over] [role=combobox]")
        assert await page.read(heard)


async def test_on_a_phone_the_assistants_sheet_opens_over_a_dialog() -> None:
    class Desk(BaseModel):
        ordering: bool = True

    app = mw.App("phone", state=Desk, public=None)

    def done(s: mw.Session[Desk], _: Any = None) -> None:
        s.state.ordering = False

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        return ui.Page(
            ui.Dialog(
                ui.Text("An order."),
                key="order",
                title="New order",
                open=s.state.ordering,
                on_close=done,
            ),
            ui.Assistant(ui.Chat(key="helper", on_message=lambda s, turn: None), key="a"),
        )

    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=390,
            height=800,
            deviceScaleFactor=1,
            mobile=True,
        )
        await page.rest()
        assert await page.on_top("button[data-mw-over]")
        await page.click("button[data-mw-over]")
        assert await page.on_top("[data-mw-over] textarea")
        assert not await page.read(
            "!!document.querySelector('[data-mw-over] textarea').closest('[aria-hidden=true]')"
        )
        assert (
            await page.read("document.querySelectorAll('[data-slot=dialog-content]').length") == 1
        )


async def test_a_toasts_action_takes_the_toast_with_it() -> None:
    class Bin(BaseModel):
        undone: int = 0

    app = mw.App("undo", state=Bin, public=None)

    def undo(s: mw.Session[Bin], _: Any) -> None:
        s.state.undone += 1

    @app.page("/")
    def home(s: mw.Session[Bin]) -> ui.Component:
        return ui.Page(
            ui.Button(
                "Delete",
                key="del",
                on_click=lambda s, _: s.toast("Deleted.", action=("Undo", undo)),
            ),
            ui.Text(f"undone {s.state.undone}", key="count"),
        )

    toasts = "document.querySelectorAll('[data-slot=toast]').length"
    async with Page(app) as page:
        await page.press("Delete")
        assert await page.read(toasts) == 1
        await page.click("[data-slot=toast-action]")
        assert "undone 1" in await page.read("document.body.textContent")
        # Nothing is left to press a second time.
        assert await page.read(toasts) == 0


# The keys of a table's selected rows, in their order.
TOKENS = """(() => {
  const style = getComputedStyle(document.documentElement);
  return ["--background", "--radius"].map((name) => style.getPropertyValue(name).trim());
})()"""


async def test_a_color_of_the_light_scheme_leaves_the_dark_one_its_default() -> None:
    theme = Theme(mode="dark", tokens={"light": {"background": "#ffffff", "radius": "1rem"}})
    app = mw.App("schemes", public=None, theme=theme)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("A page."))

    async with Page(app) as page:
        assert await page.read("document.documentElement.classList.contains('dark')")
        background, radius = await page.read(TOKENS)
        # The length is for both schemes, the color for the light one alone.
        assert radius == "1rem"
        assert background not in ("", "#ffffff")
        await page.read("document.documentElement.classList.remove('dark')")
        assert await page.read(TOKENS) == ["#ffffff", "1rem"]


# Of the strip of tabs at a place among the page's strips: whether it has
# more than is in sight, the tab it is on, and whether all of that tab is
# in sight.
STRIP = """(() => {
  const list = document.querySelectorAll("[role=tablist]")[%d];
  const strip = list.parentElement.getBoundingClientRect();
  const chosen = list.querySelector("[aria-selected=true]");
  const at = chosen.getBoundingClientRect();
  return [
    list.parentElement.scrollWidth > list.parentElement.clientWidth,
    chosen.textContent,
    at.left >= strip.left - 0.5 && at.right <= strip.right + 0.5,
  ];
})()"""

# Whether that strip lies within the window from side to side.
WITHIN = """(() => {
  const box = document.querySelectorAll("[role=tablist]")[%d].parentElement.getBoundingClientRect();
  return box.left >= 0 && box.right <= innerWidth;
})()"""


async def test_a_strip_of_tabs_wider_than_a_phone_scrolls_and_shows_the_tab_it_is_on() -> None:
    class Desk(BaseModel):
        at: str = "overview"

    app = mw.App("strips", state=Desk, public=None)
    names = ("Overview", "Activity", "Settings", "Members", "Billing", "Integrations")

    def last(s: mw.Session[Desk], _: Any) -> None:
        s.state.at = "integrations"

    def tabs(key: str, **how: Any) -> ui.Component:
        return ui.Tabs(*[ui.Tab(ui.Text(n), id=n.lower(), label=n) for n in names], key=key, **how)

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        return ui.Page(
            tabs("pill", default="overview", variant="pill"),
            tabs("late", default="integrations"),
            tabs("held", value=s.state.at),
            ui.Button("To the last", on_click=last),
            # Where the tabs would take the width of their strip.
            ui.Row(tabs("row", default="overview")),
            ui.Stack(tabs("middle", default="overview"), align="center"),
        )

    wide = "document.documentElement.scrollWidth > innerWidth"
    async with Page(app) as page:
        # On a desk the strips fit, and nothing about them scrolls.
        assert [await page.read(STRIP % n) for n in range(3)] == [
            [False, "Overview", True],
            [False, "Integrations", True],
            [False, "Overview", True],
        ]
        # The window is made as narrow as a phone while the page is open. It
        # stays a desk's window: a browser that is switched to a phone's ways
        # puts everything that scrolls back at its start, which no phone does.
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=390,
            height=800,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        assert not await page.read(wide)
        assert [await page.read(STRIP % n) for n in range(3)] == [
            [True, "Overview", True],
            [True, "Integrations", True],
            [True, "Overview", True],
        ]
        # A choice of the page's brings its tab into sight.
        await page.press("To the last")
        assert await page.read(STRIP % 2) == [True, "Integrations", True]
        # So does a press on a tab that is partly out of sight.
        await page.read(
            "(() => { const strip = document.querySelector('[role=tablist]').parentElement;"
            " strip.scrollLeft = strip.scrollWidth - strip.clientWidth - 30; })()"
        )
        await page.click("[role=tablist] [role=tab]", "Integrations")
        assert await page.read(STRIP % 0) == [True, "Integrations", True]
        assert not await page.read(wide)
        # In a row and in the middle of a column the strip is no wider than
        # the page either, and has its first tab in sight.
        for n in (3, 4):
            assert await page.read(STRIP % n) == [True, "Overview", True]
            assert await page.read(WITHIN % n)


SELECTED = """[...document.querySelectorAll("[data-node='root/%s'] tr[data-state=selected]")]
  .map((r) => Number(r.dataset.part)).sort((a, b) => a - b)"""


async def test_shift_selects_the_rows_from_the_last_one_used_to_this_one() -> None:
    class Picked(BaseModel):
        keys: list[int] = []

    app = mw.App("crew", state=Picked, public=None)
    names = ["Hal", "Ada", "Gus", "Ben", "Fay", "Cas", "Eli", "Dee"]

    def pick(s: mw.Session[Picked], keys: list[int]) -> None:
        s.state.keys = keys

    def table(key: str, **how: Any) -> ui.Component:
        return ui.Table(
            key=key,
            rows=[{"id": n, "name": name} for n, name in enumerate(names, 1)],
            columns=[ui.Column(key="name")],
            selection="rows",
            on_select=pick,
            **how,
        )

    @app.page("/")
    def home(s: mw.Session[Picked]) -> ui.Component:
        return ui.Page(
            table("all", selected=s.state.keys),
            table("paged", selected=s.state.keys, page_size=4),
            ui.Button("Clear", key="clear", on_click=lambda s, _: s.state.keys.clear()),
        )

    def box(n: int, of: str = "all") -> str:
        return f"[data-node='root/{of}'] tr[data-part='{n}'] [role=checkbox]"

    async with Page(app) as page:
        await wide(page)

        # A press on a name leaves where a selection of text would start.
        await page.click("[data-node='root/all'] tr[data-part='1'] td:nth-child(2)")
        await page.click(box(2))
        await page.click(box(5), shift=True)
        assert await page.read(SELECTED % "all") == [2, 3, 4, 5]
        assert await page.read("getSelection().toString()") == ""
        # The keyboard is where the mouse was last, as after any press.
        assert await page.read(
            f"document.activeElement === document.querySelector({json.dumps(box(5))})"
        )
        # A row that was selected is cleared, and the rows up to it with it.
        await page.click(box(3), shift=True)
        assert await page.read(SELECTED % "all") == [2]
        # The rows between are those shown between: sorted by name, Ben
        # and Dee have Cas between them and no other.
        await page.click("[data-node='root/all'] th button", "name")
        await page.click(box(4))
        await page.click(box(8), shift=True)
        assert await page.read(SELECTED % "all") == [2, 4, 6, 8]

        # With nothing selected there is nothing to extend, also where a
        # row was used before.
        await page.press("Clear")
        await page.click(box(1), shift=True)
        assert await page.read(SELECTED % "all") == [1]
        # The keyboard does what the mouse does.
        await page.read(f"document.querySelector({json.dumps(box(7))}).focus()")
        await page.key(" ", 32, shift=True)
        assert await page.read(SELECTED % "all") == [1, 3, 5, 7]

        # A range stays on the page in view: the row used on the first page
        # is not where one on the second starts.
        await page.press("Clear")
        await page.click(box(2, "paged"))
        await page.press("Next")
        await page.click(box(7, "paged"), shift=True)
        assert await page.read(SELECTED % "paged") == [7]
        await page.click(box(5, "paged"), shift=True)
        assert await page.read(SELECTED % "paged") == [5, 6, 7]
        assert await page.read(SELECTED % "all") == [2, 5, 6, 7]


# ------------------------------------------------------------- a color that is picked


async def test_a_color_is_picked_by_dragging_typing_and_pressing() -> None:
    class Paint(BaseModel):
        color: str | None = "#3b82f6"
        picks: int = 0
        refused: int = 0
        saved: str = ""

    class Label(BaseModel):
        color: str = Field(
            "#ef4444", json_schema_extra={"widget": "color", "swatches": ["#14b8a6"]}
        )

    app = mw.App("paint", state=Paint, public=None)

    def pick(s: mw.Session[Paint], color: str | None) -> None:
        s.state.picks += 1
        s.state.color = color

    def refuse(s: mw.Session[Paint], color: str | None) -> None:
        s.state.refused += 1

    def save(s: mw.Session[Paint], label: Label) -> None:
        s.state.saved = label.color

    @app.page("/")
    def home(s: mw.Session[Paint]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.ColorPicker(
                value=st.color,
                swatches=["#ef4444", "#22c55e"],
                clearable=True,
                on_change=pick,
                key="main",
            ),
            # The page holds these two at a color. One has a handler that
            # does not take a pick, and the other has nobody to tell.
            ui.ColorPicker(value="#ff0000", on_change=refuse, key="refused"),
            ui.ColorPicker(value="#00ff00", key="fixed"),
            ui.Text(f"{st.refused} refused", key="refusals"),
            ui.Text(f"{st.picks} picks, now {st.color}, saved {st.saved}", key="said"),
            ui.Form(Label, on_submit=save, key="form"),
        )

    said = "document.querySelector(\"[data-node='root/said']\").textContent"
    button = "[data-node='root/main'] button"
    shown = f"document.querySelector({json.dumps(button)}).textContent.trim()"
    hue = "document.querySelector('.mw-color-strip .mw-color-thumb').style.left"
    is_open = "!!document.querySelector('.mw-color-square')"

    async with Page(app) as page:
        await wide(page)

        async def square() -> tuple[float, float, float, float]:
            x, y, w, h = await page.read(
                "(() => { const r = document.querySelector('.mw-color-square')"
                ".getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()"
            )
            return x, y, w, h

        async def now() -> tuple[int, str]:
            picks, _, rest = (await page.read(said)).partition(" picks, now ")
            return int(picks), rest.partition(",")[0]

        await page.click(button)
        x, y, w, h = await square()

        # A color that is dragged shows here and is not the page's yet.
        await page.drag(".mw-color-square", (x + w * 0.25, y + h * 0.5), let_go=False)
        await page.rest()
        held = (await page.read(shown)).lower()
        assert held != "#3b82f6" and await now() == (0, "#3b82f6")
        # Let go, it is, in one pick. Let go outside, the picker stays.
        await page.let_go((x + w + 300, y + h + 200))
        assert await now() == (1, held) and await page.read(is_open)

        # A gray has no hue of its own, and the strip keeps the one it had.
        was = await page.read(hue)
        await page.drag(".mw-color-square", (x - 40, y + h * 0.5))
        picks, gray = await now()
        assert picks == 2 and gray[1:3] == gray[3:5] == gray[5:7]
        assert await page.read(hue) == was
        await page.drag(".mw-color-square", (x + w * 0.9, y + h * 0.2))
        picks, blue = await now()
        assert picks == 3 and await page.read(hue) == was
        assert int(blue[5:7], 16) > int(blue[1:3], 16)

        # A key held down moves the hue along, and the page hears of it
        # when the key is let go.
        await page.read("document.querySelector('.mw-color-strip').focus()")
        for kind in ("keyDown", "keyDown", "keyDown", "keyUp"):
            await page.tab.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key="ArrowRight",
                code="ArrowRight",
                windowsVirtualKeyCode=39,
            )
        await page.rest()
        picks, turned = await now()
        assert picks == 4 and turned != blue and await page.read(hue) != was

        # A hex code is a color once its six digits are typed.
        await page.read(
            "(() => { const i = document.querySelector('input[aria-label=\"Hex code\"]');"
            " i.focus(); i.select(); })()"
        )
        await page.tab.call("Input.insertText", text="22c55")
        await page.rest()
        assert (await now())[0] == 4
        # A code half typed is not a wrong one.
        assert not await page.read("!!document.querySelector('input[aria-invalid=true]')")
        await page.tab.call("Input.insertText", text="e")
        await page.rest()
        assert await now() == (5, "#22c55e")
        assert await page.read(
            "document.querySelector('.mw-color-swatch[aria-pressed=true]').title"
        ) == ("#22C55E")

        # A color of the app's own is picked with a press, which is all
        # there was to do.
        await page.click(".mw-color-swatch[title='#EF4444']")
        assert await now() == (6, "#ef4444") and not await page.read(is_open)
        await page.click(button)
        await page.click("button[aria-label='No color']")
        assert await now() == (7, "None") and not await page.read(is_open)
        assert await page.read(shown) == "Choose"

        # Three digits are a color when the field is left with Enter.
        await page.click(button)
        await page.read(
            "(() => { const i = document.querySelector('input[aria-label=\"Hex code\"]');"
            " i.focus(); i.select(); })()"
        )
        await page.tab.call("Input.insertText", text="#0af")
        await page.rest()
        assert (await now())[0] == 7
        await page.key("Enter", 13)
        assert await now() == (8, "#00aaff")
        await page.key("Escape", 27)

        def says(key: str) -> str:
            return f"document.querySelector(\"[data-node='root/{key}'] button\").textContent.trim()"

        refusals = "document.querySelector(\"[data-node='root/refusals']\").textContent"

        # A picker the page holds shows the page's color. With nobody to
        # tell, a color that is let go of is gone at once.
        await page.click("[data-node='root/fixed'] button")
        x, y, w, h = await square()
        await page.drag(".mw-color-square", (x + w * 0.5, y + h * 0.9))
        assert await page.read(says("fixed")) == "#00FF00"
        await page.key("Escape", 27)
        # A handler is waited for, and the color stands meanwhile. This one
        # does not take it, so the page's color is back when the wait is over.
        await page.click("[data-node='root/refused'] button")
        x, y, w, h = await square()
        await page.drag(".mw-color-square", (x + w * 0.5, y + h * 0.9))
        assert await page.read(refusals) == "1 refused"
        assert await page.read(says("refused")) != "#FF0000"
        await asyncio.sleep(3.2)
        await page.rest()
        assert await page.read(says("refused")) == "#FF0000"
        # Escape in the middle of a drag takes the drag back.
        await page.drag(".mw-color-square", (x + w * 0.2, y + h * 0.2), let_go=False)
        await page.key("Escape", 27)
        await page.let_go((x + w * 0.2, y + h * 0.2))
        assert not await page.read(is_open)
        assert await page.read(refusals) == "1 refused"
        assert await page.read(says("refused")) == "#FF0000"

        # A field of a form is picked the same way, and saved with the form.
        await page.click("[data-node='root/form'] button[aria-haspopup]")
        await page.click(".mw-color-swatch[title='#14B8A6']")
        await page.press("Save")
        assert (await page.read(said)).endswith("saved #14b8a6")


# ------------------------------------------------------------- rows that are dragged

ROWS = """Object.fromEntries([...document.querySelectorAll('[data-sortable]')].map((l) => [
  l.dataset.sortable.split('/').pop(),
  [...l.querySelectorAll(':scope > [data-sortable-row]')]
    .filter((r) => r.checkVisibility()).map((r) => r.dataset.sortableRow.split('/').pop()),
]))"""
COPIES = "document.querySelectorAll('.mw-sortable-copy').length"


def grip(row: str) -> str:
    return f'[data-sortable-row$="/{row}"] [data-sortable-grip]'


class Camp(BaseModel):
    lists: dict[str, list[str]] = {"todo": ["tent", "water", "map", "stove"], "doing": ["food"]}
    done: list[str] = []
    full: bool = False
    slow: bool = False
    renamed: int = 0


def camp() -> mw.App:
    app = mw.App("camp", state=Camp, public=None)

    async def moved(s: mw.Session[Camp], move: ui.Move) -> None:
        st = s.state
        every = {**st.lists, "done": st.done}
        if move.target == "done" and st.full:
            # The list is full, so the row is left where it was.
            return
        if st.slow:
            await asyncio.sleep(2.2)
        every[move.source].remove(move.key)
        every[move.target].insert(move.to, move.key)

    def rename(s: mw.Session[Camp], _: Any) -> None:
        s.state.renamed += 1

    def rows(name: str, keys: list[str]) -> ui.Component:
        return ui.Stack(
            ui.Text(name, variant="heading"),
            ui.Sortable(
                *[ui.Card(title=key.capitalize(), key=key) for key in keys],
                key=name,
                group="tasks",
                label=f"{name} {mw.session().state.renamed}",
                empty="Nothing here yet",
                on_move=moved,
            ),
            key=f"col-{name}",
        )

    @app.page("/")
    def home(s: mw.Session[Camp]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Grid(*[rows(n, k) for n, k in st.lists.items()], rows("done", st.done), columns=3),
            ui.Button("Full", key="full", on_click=lambda s, _: setattr(s.state, "full", True)),
            ui.Button("Slow", key="slow", on_click=lambda s, _: setattr(s.state, "slow", True)),
            ui.Button("Rename", key="rename", on_click=rename),
        )

    return app


async def wide(page: Page) -> None:
    await page.tab.call(
        "Emulation.setDeviceMetricsOverride",
        width=1000,
        height=700,
        deviceScaleFactor=1,
        mobile=False,
    )
    await page.rest()


async def test_a_row_is_dragged_to_another_place_and_into_another_list() -> None:
    async with Page(camp()) as page:
        await wide(page)
        # Within its list: the last row over the first.
        x, y = await page.middle('[data-sortable-row$="/tent"]')
        await page.drag(grip("stove"), (x, y - 30))
        assert (await page.read(ROWS))["todo"] == ["stove", "tent", "water", "map"]
        # Into the list beside it, let go under that list's one row, where
        # the list itself has ended.
        x, y = await page.middle('[data-sortable$="/doing"]')
        await page.drag(grip("map"), (x, y + 90))
        now = await page.read(ROWS)
        assert now["todo"] == ["stove", "tent", "water"] and now["doing"] == ["food", "map"]
        # Into a list with no rows, which says so until a row is over it.
        assert "Nothing here yet" in await page.read("document.body.textContent")
        x, y = await page.middle('[data-sortable$="/done"]')
        await page.drag(grip("water"), (x, y), let_go=False)
        assert await page.read(
            "!!document.querySelector('[data-sortable$=\"/done\"] [data-sortable-gap]')"
        )
        assert await page.read(COPIES) == 1
        await page.let_go((x, y))
        now = await page.read(ROWS)
        assert now["todo"] == ["stove", "tent"] and now["done"] == ["water"]
        assert await page.read(COPIES) == 0
        assert "Nothing here yet" not in await page.read("document.body.textContent")
        # The keyboard is on the grip of the row where it is now.
        assert await page.read(
            "document.activeElement?.closest('[data-sortable-row]')?.dataset.sortableRow"
        ) == await page.read(
            "document.querySelector('[data-sortable-row$=\"/done/water\"]').dataset.sortableRow"
        )


async def test_a_held_row_stays_held_and_a_dropped_row_waits_for_the_page() -> None:
    async with Page(camp()) as page:
        await wide(page)
        x, y = await page.middle('[data-sortable$="/doing"]')
        # The page changes something of the list that is not its rows, and
        # the row stays in the hand.
        await page.drag(grip("map"), (x, y + 90), let_go=False)
        await page.press("Rename")
        assert (
            await page.read("document.querySelector('[data-sortable$=\"/doing\"]').ariaLabel")
            == "doing 1"
        )
        assert await page.read(COPIES) == 1
        await page.let_go((x, y + 90))
        assert (await page.read(ROWS))["doing"] == ["food", "map"]

        # A handler that takes its time: the row stays where it was let go
        # until the page has it there, and does not go back meanwhile.
        await page.press("Slow")
        x, y = await page.middle('[data-sortable$="/done"]')
        await page.drag(grip("tent"), (x, y), let_go=False)
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1
        )
        await asyncio.sleep(1.8)
        waiting = await page.read(ROWS)
        assert "tent" not in waiting["todo"] and await page.read(COPIES) == 1
        await asyncio.sleep(0.8)
        await page.rest()
        assert (await page.read(ROWS))["done"] == ["tent"] and await page.read(COPIES) == 0

        # A button that came up where the window did not see it lets the row go back.
        x, y = await page.middle('[data-sortable$="/doing"]')
        start = await page.read(ROWS)
        await page.drag(grip("water"), (x, y), let_go=False)
        assert await page.read(COPIES) == 1
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseMoved", x=x + 5, y=y, button="none", buttons=0
        )
        await page.rest()
        assert await page.read(COPIES) == 0 and await page.read(ROWS) == start


async def test_a_row_the_page_does_not_move_goes_back() -> None:
    async with Page(camp()) as page:
        await wide(page)
        start = await page.read(ROWS)
        await page.press("Full")
        # The handler leaves the row where it was.
        x, y = await page.middle('[data-sortable$="/done"]')
        await page.drag(grip("map"), (x, y))
        assert await page.read(ROWS) == start and await page.read(COPIES) == 0
        # Let go beside every list.
        await page.drag(grip("tent"), (995, 400))
        assert await page.read(ROWS) == start and await page.read(COPIES) == 0
        # Escape while the row is held.
        x, y = await page.middle('[data-sortable$="/doing"]')
        await page.drag(grip("water"), (x, y), let_go=False)
        assert await page.read(COPIES) == 1
        # Holding a row changes nothing of the page as a whole, which would
        # have every element of a long page styled anew.
        assert await page.read("document.body.className") == ""
        await page.key("Escape", 27)
        assert await page.read(ROWS) == start and await page.read(COPIES) == 0
        await page.let_go((x, y))
        assert await page.read(ROWS) == start


async def test_the_keyboard_moves_a_row_a_place_at_a_time_and_goes_with_it() -> None:
    held = (
        "document.activeElement?.closest('[data-sortable-row]')"
        "?.dataset.sortableRow.split('/').slice(-2).join('/')"
    )
    async with Page(camp()) as page:
        await wide(page)
        await page.read(f"document.querySelector({json.dumps(grip('map'))}).focus()")
        await page.key("ArrowUp", 38, alt=True)
        assert (await page.read(ROWS))["todo"] == ["tent", "map", "water", "stove"]
        assert await page.read(held) == "todo/map"
        # A plain arrow is no move.
        await page.key("ArrowUp", 38)
        assert (await page.read(ROWS))["todo"] == ["tent", "map", "water", "stove"]
        # Past the end of its list a row goes into the next one, at the top.
        await page.read(f"document.querySelector({json.dumps(grip('stove'))}).focus()")
        await page.key("ArrowDown", 40, alt=True)
        now = await page.read(ROWS)
        assert now["todo"] == ["tent", "map", "water"] and now["doing"] == ["stove", "food"]
        assert await page.read(held) == "doing/stove"
        said = await page.read(
            "[...document.querySelectorAll('[data-sortable] + [aria-live]')]"
            ".map((e) => e.textContent)"
        )
        assert "Place 1 of 2 in doing 0" in said


async def test_lists_in_rows_a_row_dragged_by_all_of_it_and_a_long_list() -> None:
    class Trip(BaseModel):
        days: dict[str, list[str]] = {"mon": ["swim", "hike"], "tue": ["museum"], "wed": []}
        long: list[str] = [f"n{i}" for i in range(40)]
        pressed: list[str] = []

    app = mw.App("trip", state=Trip, public=None)

    def stop_moved(s: mw.Session[Trip], move: ui.Move) -> None:
        days = s.state.days
        days[move.source].remove(move.key)
        days[move.target].insert(move.to, move.key)

    def day_moved(s: mw.Session[Trip], move: ui.Move) -> None:
        day = move.key.removeprefix("day-")
        order = [d for d in s.state.days if d != day]
        order.insert(move.to, day)
        s.state.days = {d: s.state.days[d] for d in order}

    def long_moved(s: mw.Session[Trip], move: ui.Move) -> None:
        s.state.long.remove(move.key)
        s.state.long.insert(move.to, move.key)

    def press(s: mw.Session[Trip], _: Any) -> None:
        s.state.pressed.append("pressed")

    @app.page("/")
    def home(s: mw.Session[Trip]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Grid(
                # Days, each a row with a list of its own in it.
                ui.Sortable(
                    *[
                        ui.Card(
                            ui.Sortable(
                                *[ui.Text(stop, key=stop) for stop in stops],
                                key=day,
                                group="stops",
                                empty="A free day",
                                on_move=stop_moved,
                            ),
                            key=f"day-{day}",
                            title=day,
                        )
                        for day, stops in st.days.items()
                    ],
                    key="days",
                    on_move=day_moved,
                ),
                # Rows dragged by all of them, with a button in each.
                ui.ScrollArea(
                    ui.Sortable(
                        *[
                            ui.Row(ui.Text(n), ui.Button("Press", on_click=press), key=n)
                            for n in st.long
                        ],
                        key="long",
                        handle=False,
                        on_move=long_moved,
                    ),
                    key="scroll",
                    height="20rem",
                ),
                columns=2,
            ),
            ui.Text(f"pressed {len(st.pressed)}", key="pressed"),
        )

    def day_grip(day: str) -> str:
        return f'[data-sortable-row$="/day-{day}"] > [data-sortable-grip]'

    async with Page(app) as page:
        await wide(page)
        # A stop goes into another day's list, and into a day with none.
        x, y = await page.middle('[data-sortable$="/tue"]')
        await page.drag(grip("hike"), (x, y + 4))
        x, y = await page.middle('[data-sortable$="/wed"]')
        await page.drag(grip("swim"), (x, y))
        now = await page.read(ROWS)
        assert (now["mon"], now["tue"], now["wed"]) == ([], ["museum", "hike"], ["swim"])
        # A day is a row of the list of days, and takes its stops along.
        x, y = await page.middle('[data-sortable-row$="/day-mon"]')
        await page.drag(day_grip("wed"), (x, y - 40))
        now = await page.read(ROWS)
        assert now["days"] == ["day-wed", "day-mon", "day-tue"] and now["wed"] == ["swim"]

        # A row with no grip: a press on its button is a press, and the
        # row is dragged by its words.
        await page.click('[data-sortable-row$="/n1"] button')
        assert "pressed 1" in await page.read("document.body.textContent")
        x, y = await page.middle('[data-sortable-row$="/n3"]')
        await page.drag('[data-sortable-row$="/n0"] p', (x, y + 4))
        assert (await page.read(ROWS))["long"][:4] == ["n1", "n2", "n3", "n0"]

        # Held near the foot of what scrolls, the list scrolls under the row.
        scrolled = "document.querySelector('[data-slot=scroll-area-viewport]').scrollTop"
        box = await page.read(
            "(() => { const r = document.querySelector('[data-slot=scroll-area-viewport]')"
            ".getBoundingClientRect(); return [r.x + r.width / 2, r.bottom - 10]; })()"
        )
        assert await page.read(scrolled) == 0
        await page.drag('[data-sortable-row$="/n1"] p', (box[0], box[1]), let_go=False)
        await page.rest(600)
        assert await page.read(scrolled) > 100
        await page.let_go((box[0], box[1]))
        order = (await page.read(ROWS))["long"]
        assert order.index("n1") > 8


async def test_a_list_that_keeps_its_order_or_takes_no_rows_and_a_finger_on_a_row() -> None:
    class Shelf(BaseModel):
        fixed: list[str] = ["f1", "f2", "f3"]
        open: list[str] = ["o1", "o2"]
        plain: list[str] = ["p1", "p2", "p3"]

    app = mw.App("shelf", state=Shelf, public=None)

    def moved(s: mw.Session[Shelf], move: ui.Move) -> None:
        getattr(s.state, move.source).remove(move.key)
        getattr(s.state, move.target).insert(move.to, move.key)

    def rows(name: str, keys: list[str], **how: Any) -> ui.Component:
        return ui.Sortable(
            *[ui.Card(title=key, key=key) for key in keys], key=name, on_move=moved, **how
        )

    @app.page("/")
    def home(s: mw.Session[Shelf]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Grid(
                # Its rows keep their order and it takes none, but they may leave.
                rows("fixed", st.fixed, group="books", reorder=False, takes=False),
                rows("open", st.open, group="books"),
                rows("plain", st.plain, handle=False),
                # Nobody to tell of a move, so there is nothing to hold.
                ui.Sortable(
                    ui.Card(title="still", key="still"), ui.Card(title="too", key="too"), key="deaf"
                ),
                columns=4,
            )
        )

    async with Page(app) as page:
        await wide(page)
        start = await page.read(ROWS)
        assert (
            await page.read("document.querySelectorAll('[data-sortable$=\"/deaf\"] button').length")
            == 0
        )
        # Within the list that keeps its order a row goes nowhere.
        x, y = await page.middle('[data-sortable-row$="/f1"]')
        await page.drag(grip("f3"), (x, y - 20))
        assert await page.read(ROWS) == start
        # It takes no row of another list: one let go over it goes back.
        await page.drag(grip("o1"), (x, y))
        assert await page.read(ROWS) == start and await page.read(COPIES) == 0
        # Its own rows leave it.
        x, y = await page.middle('[data-sortable$="/open"]')
        await page.drag(grip("f2"), (x, y - 60))
        now = await page.read(ROWS)
        assert now["fixed"] == ["f1", "f3"] and now["open"] == ["f2", "o1", "o2"]

        # A finger on a row that is dragged by all of it: moved at once it
        # scrolls the page and holds nothing, and rested for a moment it
        # holds the row.
        await page.tab.call("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=1)
        x, y = await page.middle('[data-sortable-row$="/p1"]')
        last = await page.middle('[data-sortable-row$="/p3"]')
        target = (last[0], last[1] + 10)

        async def touch(kind: str, at: tuple[float, float] | None) -> None:
            points = [] if at is None else [{"x": at[0], "y": at[1]}]
            await page.tab.call("Input.dispatchTouchEvent", type=kind, touchPoints=points)

        await touch("touchStart", (x, y))
        await touch("touchMove", (x, y + 40))
        assert await page.read(COPIES) == 0
        await touch("touchEnd", None)
        await page.rest()
        assert (await page.read(ROWS))["plain"] == ["p1", "p2", "p3"]

        await touch("touchStart", (x, y))
        await page.rest(500)
        assert await page.read(COPIES) == 1
        await touch("touchMove", ((x + target[0]) / 2, (y + target[1]) / 2))
        await touch("touchMove", target)
        await touch("touchEnd", None)
        await page.rest()
        assert (await page.read(ROWS))["plain"] == ["p2", "p3", "p1"]


class Board:
    """Lists that everyone who has the page open shares, and a test that
    changes them for someone else."""

    def __init__(self, card: Callable[[str], ui.Component] | None = None, **lists: str) -> None:
        self.lists = {name: list(keys) for name, keys in lists.items()}
        self.changed = mw.Signal()
        self.moves: list[ui.Move] = []
        self.opened: list[str] = []
        self.full: set[str] = set()
        # Whether a handler may go on. One that may not is at work meanwhile.
        self.go = asyncio.Event()
        self.go.set()
        self.card = card or (lambda key: ui.Card(ui.Text(key), key=key))

    async def moved(self, s: mw.Session, move: ui.Move) -> None:
        self.moves.append(move)
        await self.go.wait()
        if move.target in self.full and move.source != move.target:
            return
        self.lists[move.source].remove(move.key)
        self.lists[move.target].insert(move.to, move.key)
        self.changed.fire()

    def rows(self, name: str, **how: Any) -> ui.Component:
        cards = [self.card(key) for key in self.lists[name]]
        return ui.Sortable(*cards, key=name, group="g", on_move=self.moved, **how)

    def app(self, draw: Callable[[], ui.Component]) -> mw.App:
        app = mw.App("board", public=None)

        @app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return draw()

        @home.connect
        def follow(s: mw.Session) -> None:
            s.follow(self.changed)

        return app

    async def comes_to(self, page: Page, **lists: str) -> bool:
        """Whether the page comes to show these rows in these lists."""
        for _ in range(100):
            now = await page.read(ROWS)
            if all("".join(now[name]) == keys for name, keys in lists.items()):
                return True
            await asyncio.sleep(0.05)
        return False


async def test_the_keyboard_stays_where_the_person_put_it_after_a_move() -> None:
    board = Board(todo="abc", done="xy")
    board.full = {"done"}
    app = board.app(
        lambda: ui.Page(
            ui.Input(placeholder="Type here"),
            ui.Grid(board.rows("todo"), board.rows("done"), columns=2),
        )
    )
    typing = "document.activeElement.placeholder ?? ''"
    async with Page(app) as page:
        await wide(page)
        for by in ("drag", "keyboard"):
            # The move is refused, and the person goes on to type. Then
            # someone else puts the row where it was refused.
            if by == "drag":
                await page.drag(grip("c"), await page.middle('[data-sortable-row$="/x"]'))
            else:
                await page.read(f"document.querySelector({json.dumps(grip('c'))}).focus()")
                await page.key("ArrowDown", 40, alt=True)
            assert board.lists["done"] == ["x", "y"]
            await page.click("input")
            board.lists = {"todo": ["a", "b"], "done": ["c", "x", "y"]}
            board.changed.fire()
            assert await board.comes_to(page, todo="ab", done="cxy")
            await page.rest()
            assert await page.read(typing) == "Type here", by
            board.lists = {"todo": ["a", "b", "c"], "done": ["x", "y"]}
            board.changed.fire()
            assert await board.comes_to(page, todo="abc", done="xy")
        assert len(board.moves) == 2


async def test_a_key_that_is_held_down_moves_a_row_as_far_as_it_was_pressed() -> None:
    board = Board(todo="1234", doing="56", done="78")
    app = board.app(lambda: ui.Page(ui.Grid(*[board.rows(n) for n in board.lists], columns=3)))
    held = "document.activeElement.closest('[data-sortable-row]')?.dataset.sortableRow ?? ''"

    async def press(
        times: int, name: str = "ArrowDown", code: int = 40, *, held_down: bool = False
    ) -> None:
        # One after another as fast as they go, none of them waited for.
        key = {"key": name, "code": name, "windowsVirtualKeyCode": code, "modifiers": ALT}
        for n in range(times):
            again = held_down and n > 0
            await page.tab.call("Input.dispatchKeyEvent", type="keyDown", autoRepeat=again, **key)
            if not held_down or n == times - 1:
                await page.tab.call("Input.dispatchKeyEvent", type="keyUp", **key)

    async with Page(app) as page:
        await wide(page)
        await page.read(f"document.querySelector({json.dumps(grip('1'))}).focus()")
        await press(2)
        assert await board.comes_to(page, todo="2314")
        await page.rest()
        assert (await page.read(held)).endswith("todo/1")
        # On past the end of its list and through the next one.
        await press(4)
        assert await board.comes_to(page, todo="234", doing="561", done="78")
        await page.rest()
        assert (await page.read(held)).endswith("doing/1")
        # Into the next list and two places back up, in one go.
        await press(1)
        await press(2, "ArrowUp", 38)
        assert await board.comes_to(page, todo="234", doing="516", done="78")
        await press(1)
        assert await board.comes_to(page, doing="561")
        await page.rest()
        # A row that is refused goes no further, however far it was sent.
        board.full = {"done"}
        board.go.clear()
        asked = len(board.moves)
        await press(3)
        board.go.set()
        await asyncio.sleep(0.5)
        assert board.lists["done"] == ["7", "8"] and board.lists["doing"][-1] == "1"
        assert len(board.moves) == asked + 1
        # A key that is held down is not saved up for a handler that takes
        # its time: the row stops with the key.
        await press(1, "ArrowUp", 38)
        assert await board.comes_to(page, doing="516")
        await page.rest()
        board.go.clear()
        await press(9, "ArrowUp", 38, held_down=True)
        board.go.set()
        assert await board.comes_to(page, doing="156")
        await asyncio.sleep(0.5)
        assert board.lists["doing"] == ["1", "5", "6"] and board.lists["todo"] == ["2", "3", "4"]


async def test_a_held_row_stays_in_the_hand_when_someone_else_changes_its_list() -> None:
    board = Board(todo="abc", done="xy")
    table = [{"id": n, "name": f"row {n}"} for n in "pqrs"]

    def reorder(s: mw.Session, move: ui.RowMove) -> None:
        row = next(r for r in table if r["id"] == move.key)
        table.remove(row)
        table.insert(move.to, row)
        board.changed.fire()

    app = board.app(
        lambda: ui.Page(
            ui.Grid(board.rows("todo"), board.rows("done"), columns=2),
            ui.Table(rows=list(table), key="table", on_move=reorder),
        )
    )
    names = "[...document.querySelectorAll('tbody tr')].map((r) => r.textContent.trim().slice(-1))"
    dragged = "document.querySelector('[data-mw-dragged]')"
    async with Page(app) as page:
        await wide(page)
        x, y = await page.middle('[data-sortable-row$="/x"]')
        await page.drag(grip("a"), (x, y), let_go=False)
        # A row in front of it, one behind it, and another one is gone.
        board.lists["todo"] = ["n", "a", "c", "m"]
        board.changed.fire()
        assert await board.comes_to(page, todo="ncm")
        assert await page.read(COPIES) == 1
        await page.let_go((x, y))
        assert await board.comes_to(page, todo="ncm", done="axy")
        # It goes back to the place it has by now when it is put back there.
        x, y = await page.middle('[data-sortable-row$="/m"]')
        await page.drag(grip("m"), (x, y + 8), let_go=False)
        board.lists["todo"].insert(0, "o")
        board.changed.fire()
        assert await board.comes_to(page, todo="onc")
        x, y = await page.middle('[data-sortable-row$="/c"]')
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y + 60, button="left", buttons=1
        )
        await page.let_go((x, y + 60))
        assert await board.comes_to(page, todo="oncm") and len(board.moves) == 1
        # One that someone else took is let go.
        await page.drag(grip("c"), (x, y), let_go=False)
        board.lists["todo"].remove("c")
        board.changed.fire()
        assert await turns(page, f"{COPIES} === 0") and await board.comes_to(page, todo="onm")
        await page.let_go((x, y))

        # The rows of a table, which make room for the one that is held.
        def table_grip(n: int) -> str:
            return f"tbody tr:nth-child({n}) .mw-row-grip"

        high = await page.read("document.querySelector('tbody tr').getBoundingClientRect().height")
        x, y = await page.middle(table_grip(2))
        await page.drag(table_grip(2), (x, y + high + 4), let_go=False)
        top = await page.read(f"{dragged}.getBoundingClientRect().top")
        table.insert(0, {"id": "o", "name": "row o"})
        board.changed.fire()
        assert await turns(page, f"{names}.length === 5")
        assert await page.read(f"{dragged}.textContent.trim().slice(-1)") == "q"
        assert abs(await page.read(f"{dragged}.getBoundingClientRect().top") - top) < 2
        await page.let_go((x, y + high + 4))
        assert await turns(page, f"{names}.join('') === 'opqrs'")
        assert await page.read(f"{dragged} === null")
        # Someone else moves a row past the one that is held.
        x, y = await page.middle(table_grip(3))
        await page.drag(table_grip(3), (x, y + 4), let_go=False)
        table.insert(0, table.pop())
        board.changed.fire()
        assert await turns(page, f"{names}.join('') === 'sopqr'")
        await page.tab.call(
            "Input.dispatchMouseEvent",
            type="mouseMoved",
            x=x,
            y=y + 2 * high + 4,
            button="left",
            buttons=1,
        )
        assert await page.read(f"{dragged}.textContent.trim().slice(-1)") == "q"
        await page.let_go((x, y + 2 * high + 4))
        assert await turns(page, f"{names}.join('') === 'soprq'")
        x, y = await page.middle(table_grip(3))
        await page.drag(table_grip(3), (x, y + high + 4), let_go=False)
        table[:] = [r for r in table if r["id"] != "p"]
        board.changed.fire()
        assert await turns(page, f"{names}.join('') === 'sorq'")
        assert await page.read(f"{dragged} === null")
        await page.let_go((x, y + high + 4))
        assert [r["id"] for r in table] == list("sorq")


async def test_a_card_that_opens_is_dragged_by_all_of_it() -> None:
    opened: list[str] = []

    def card(key: str) -> ui.Component:
        def opens(s: mw.Session, _: object) -> None:
            opened.append(key)

        return ui.Card(ui.Text(key), ui.Button(f"Star {key}"), key=key, on_click=opens)

    board = Board(card, todo="abc")
    app = board.app(lambda: ui.Page(board.rows("todo", handle=False)))
    row = '[data-sortable-row$="/{}"] p'
    async with Page(app) as page:
        await wide(page)
        # A press that moves carries the card, and opens nothing, also when
        # the card is put back where it was.
        x, y = await page.middle('[data-sortable-row$="/c"]')
        await page.drag(row.format("a"), (x, y + 20))
        assert await board.comes_to(page, todo="bca")
        x, y = await page.middle(row.format("b"))
        await page.drag(row.format("b"), (x + 30, y + 4))
        assert board.lists["todo"] == ["b", "c", "a"] and opened == []
        # Nor when Escape has put it back before the button comes up.
        await page.drag(row.format("b"), (x + 30, y), let_go=False)
        await page.key("Escape", 27)
        await page.let_go((x + 30, y))
        assert opened == []
        # One that does not is the card's, and one on its button the button's.
        await page.click(row.format("c"))
        assert opened == ["c"]
        x, y = await page.middle('[data-sortable-row$="/a"]')
        await page.drag('[data-sortable-row$="/b"] button', (x, y))
        assert board.lists["todo"] == ["b", "c", "a"] and opened == ["c"]


async def test_a_board_wider_than_the_page_scrolls_under_a_held_row() -> None:
    board = Board(**{f"l{n}": f"{n}" for n in range(6)})
    app = board.app(
        lambda: ui.Page(
            ui.Row(
                *(
                    ui.Stack(
                        board.rows(name, empty="None"), cls="w-72 shrink-0 snap-start", key=name
                    )
                    for name in board.lists
                ),
                wrap=False,
                gap=3,
                # It comes to rest at a column, as a board on a phone does.
                cls="strip h-64 overflow-x-auto snap-x snap-mandatory",
            )
        )
    )
    at = "document.querySelector('.strip').scrollLeft"
    async with Page(app) as page:
        size = {"width": 390, "height": 700, "deviceScaleFactor": 1, "mobile": False}
        await page.tab.call("Emulation.setDeviceMetricsOverride", **size)
        await page.rest()
        # Held at the right, the columns come by, and the row goes into one.
        _, y = await page.middle('[data-sortable$="/l0"]')
        await page.drag(grip("0"), (375, y), let_go=False)
        assert await turns(page, f"{at} > 900")
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseMoved", x=200, y=y, button="left", buttons=1
        )
        await page.rest()
        still = await page.read(at)
        assert await page.read(COPIES) == 1
        await page.let_go((200, y))
        assert board.moves[-1].key == "0" and board.moves[-1].target in ("l3", "l4", "l5")
        assert await page.read(at) > 600 and still > 900
        assert await page.read("document.querySelector('.strip').style.scrollSnapType") == ""
        # A grip lies at the edge of what scrolls. Carried down along that
        # edge, as a hand does that drifts a little, the row stays in its
        # column, and carried on to the side it does not.
        await page.read("document.querySelector('.strip').scrollTo({ left: 1200 })")
        await page.rest()
        before = await page.read(at)
        key = board.lists["l4"][-1]
        x, y = await page.middle(grip(key))
        assert x < 24 + 48
        await page.drag(grip(key), (x - 14, y + 90), let_go=False)
        await asyncio.sleep(0.4)
        assert await page.read(at) == before
        for to in (x - 14, 16, 6):
            await page.tab.call(
                "Input.dispatchMouseEvent", type="mouseMoved", x=to, y=y, button="left", buttons=1
            )
        assert await turns(page, f"{at} < {before - 200}")
        await page.key("Escape", 27)
        await page.let_go((8, y))


async def test_a_board_scrolls_above_a_list_and_a_late_refusal_is_the_end_of_a_move() -> None:
    # The first column is long and the others are short, so what the row is
    # nearest to in them is the list under the board.
    board = Board(l0="abcde", l1="f", l2="g", l3="h", under="xy")
    app = board.app(
        lambda: ui.Page(
            ui.Row(
                *(
                    ui.Stack(board.rows(name), cls="w-72 shrink-0", key=name)
                    for name in board.lists
                    if name != "under"
                ),
                wrap=False,
                align="start",
                cls="strip overflow-x-auto",
            ),
            ui.Input(placeholder="Type here"),
            board.rows("under"),
        )
    )
    async with Page(app) as page:
        size = {"width": 390, "height": 700, "deviceScaleFactor": 1, "mobile": False}
        await page.tab.call("Emulation.setDeviceMetricsOverride", **size)
        await page.rest()
        _, y = await page.middle(grip("d"))
        await page.drag(grip("d"), (350, y), let_go=False)
        assert await turns(page, "document.querySelector('.strip').scrollLeft > 200")
        await page.key("Escape", 27)
        await page.let_go((350, y))
        await page.read("document.querySelector('.strip').scrollTo({ left: 0 })")
        # A move that is refused after longer than the row is waited for: the
        # row is back by then, and the move is over once the refusal is there.
        await page.read(
            "(() => { const real = window.setTimeout; window.setTimeout ="
            " (f, ms, ...more) => real(f, ms === 8000 ? 200 : ms, ...more); })()"
        )
        board.full = {"under"}
        board.go.clear()
        await page.drag(grip("a"), await page.middle('[data-sortable-row$="/y"]'))
        assert await turns(page, f"{COPIES} === 0")
        board.go.set()
        await asyncio.sleep(0.3)
        await page.read("document.activeElement.blur()")
        board.lists["l0"].remove("a")
        board.lists["under"].append("a")
        board.changed.fire()
        assert await board.comes_to(page, under="xya")
        await page.rest()
        assert await page.read("document.activeElement === document.body")


async def test_a_list_beside_a_board_leaves_the_board_where_it_is() -> None:
    board = Board(backlog="ab", **{f"l{n}": f"{n}" for n in range(5)}, done="z")
    side = "w-40 shrink-0"

    def column(name: str) -> ui.Component:
        return ui.Stack(board.rows(name, empty="None"), cls=f"{side} pt-2", key=name)

    app = board.app(
        lambda: ui.Page(
            ui.Row(
                column("backlog"),
                ui.Row(
                    *(column(name) for name in board.lists if name.startswith("l")),
                    wrap=False,
                    cls="strip min-w-0 grow h-64 overflow-x-auto",
                    key="strip",
                ),
                column("done"),
                wrap=False,
                align="start",
            )
        )
    )
    at = "document.querySelector('.strip').scrollLeft"

    async def carry(x: float, y: float) -> None:
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, button="left", buttons=1
        )

    async with Page(app) as page:
        size = {"width": 800, "height": 500, "deviceScaleFactor": 1, "mobile": False}
        await page.tab.call("Emulation.setDeviceMetricsOverride", **size)
        await page.rest()
        await page.read("document.querySelector('.strip').scrollTo({ left: 200 })")
        await page.rest()
        # Picked up in the list beside it, and carried over its near side.
        x, y = await page.middle(grip("a"))
        await page.drag(grip("a"), (x, y + 12), let_go=False)
        await asyncio.sleep(0.4)
        assert await page.read(at) == 200
        left, right = await page.read(
            "(() => { const r = document.querySelector('.strip').getBoundingClientRect();"
            " return [r.left, r.right]; })()"
        )
        await carry(left + 20, y)
        await asyncio.sleep(0.3)
        assert await page.read(at) == 200
        # On over the board and into the list on its other side, which is
        # where it is let go and not in a column that lies hidden there.
        await carry((left + right) / 2, y)
        x, y = await page.middle('[data-sortable$="/done"]')
        await carry(x, y)
        await asyncio.sleep(0.3)
        assert await page.read(at) < 260
        await page.let_go((x, y))
        assert await board.comes_to(page, backlog="b") and "a" in board.lists["done"]


async def test_no_page_of_the_manual_makes_the_window_scroll() -> None:
    """A page scrolls in its own body, under the header. Something on it
    that is placed from outside that body, an element hidden for a screen
    reader for one, makes the window as long as the page and gives it a
    second scrollbar, with nothing to show for it."""
    from pathlib import Path

    import millwork.manual as manual

    pages = Path(manual.__file__).parent / "pages"
    paths = []
    for file in sorted(pages.rglob("*.md")):
        name = file.relative_to(pages).with_suffix("").as_posix()
        paths.append("/" if name == "index" else "/" + name.removesuffix("/index"))
    assert len(paths) > 20
    longer = (
        "(() => { const d = document.documentElement;"
        " return d.scrollHeight > innerHeight + 2 || d.scrollWidth > innerWidth + 2; })()"
    )
    # A page is there once its heading is, however long the machine takes
    # over it: the page of charts is a while in coming on a slow one. Only
    # then is it given a moment to come to rest.
    drawn = """new Promise((done) => {
      const until = performance.now() + 30000;
      const look = () => {
        if (location.pathname === %s && document.querySelector('.mw-shell-body h1')) done(true);
        else if (performance.now() > until) done(false);
        else setTimeout(look, 25);
      };
      look();
    })"""
    scrolls: list[str] = []
    async with Page(manual.make_app()) as page:
        await wide(page)
        base = (await page.read("location.origin")) or ""
        for path in paths:
            await page.tab.call("Page.navigate", url=base + path)
            assert await page.read(drawn % json.dumps(path)), path
            await page.tab.value(_SETTLE % {"timeout": 4000, "still": 100})
            if await page.read(longer):
                scrolls.append(path)
    assert scrolls == []


async def test_what_is_hidden_deep_in_a_long_page_does_not_make_the_window_scroll() -> None:
    app = mw.App("long", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            *[ui.Text(f"Line {n}") for n in range(150)],
            # Each has something in it that only a screen reader or the
            # browser's file dialog has a use for.
            ui.FileUpload(key="upload"),
            ui.FileUpload(key="button", dropzone=False),
            ui.Sortable(ui.Text("a", key="a"), key="rows", on_move=lambda s, m: None),
            ui.MultiSelect(options=["x", "y"], default=["x"], sortable=True),
            # In something that scrolls by itself as well.
            ui.ScrollArea(
                *[ui.Text(f"Inner {n}") for n in range(60)],
                ui.FileUpload(key="inner"),
                key="area",
                height="10rem",
            ),
        )

    async with Page(app) as page:
        await wide(page)
        sizes = await page.read(
            "(() => { const d = document.documentElement;"
            " const b = document.querySelector('.mw-shell-body');"
            " b.scrollTop = b.scrollHeight;"
            " return { window: innerHeight, page: d.scrollHeight, body: b.scrollHeight,"
            " end: Math.round(b.scrollTop + b.clientHeight) }; })()"
        )
        assert sizes["page"] <= sizes["window"] + 2
        # The body is as long as what is in it, and no longer.
        assert sizes["body"] > 3000 and sizes["end"] >= sizes["body"] - 2
        below = await page.read(
            "(() => { const b = document.querySelector('.mw-shell-body');"
            " const box = b.getBoundingClientRect();"
            " const area = document.querySelector('[data-slot=scroll-area]');"
            " return Math.round(box.bottom - area.getBoundingClientRect().bottom); })()"
        )
        # Scrolled to its end, the body ends a little under its last child.
        assert 0 <= below < 80


AT = "document.activeElement.dataset.part ?? document.activeElement.tagName"


async def test_a_row_that_can_be_pressed_is_pressed_from_the_keyboard() -> None:
    class Seen(BaseModel):
        picked: list[int] = []
        gone: list[int] = []

    app = mw.App("rows", state=Seen, public=None)
    clicked: list[int] = []
    few = [{"id": n, "name": f"row {n}"} for n in range(1, 4)]
    many = [{"id": n, "name": f"row {n}"} for n in range(1, 301)]

    def pick(s: mw.Session[Seen], keys: list[int]) -> None:
        s.state.picked = keys

    def click(s: mw.Session[Seen], key: int) -> None:
        clicked.append(key)

    def dismiss(s: mw.Session[Seen], key: int) -> None:
        s.state.gone.append(key)

    @app.page("/")
    def home(s: mw.Session[Seen]) -> ui.Component:
        return ui.Page(
            ui.Button("Before", key="before"),
            ui.Table(
                key="click",
                rows=few,
                on_row_click=click,
                row_actions=[ui.MenuItem(id="edit", label="Edit")],
                on_action=lambda s, _: None,
            ),
            ui.Table(
                key="pick", rows=few, selection="row", selected=s.state.picked, on_select=pick
            ),
            ui.Table(key="plain", rows=few),
            ui.Table(
                key="inbox",
                rows=[r for r in few if r["id"] not in s.state.gone],
                on_row_click=dismiss,
            ),
            ui.Table(key="long", rows=many, height=300, on_row_click=click),
        )

    def rows_of(of: str, read: str) -> str:
        rows = f"document.querySelectorAll(\"[data-node='root/{of}'] tbody tr\")"
        return f"[...{rows}].map((r) => {read})"

    def stops(of: str) -> str:
        return rows_of(of, "r.getAttribute('tabindex')")

    async with Page(app) as page:
        await wide(page)
        # One row of the table takes Tab, and rows nobody can press take none.
        assert await page.read(stops("click")) == ["0", "-1", "-1"]
        assert await page.read(stops("plain")) == [None, None, None]
        await page.read("document.querySelector(\"[data-node='root/before']\").focus()")
        await page.key("Tab", 9)
        while await page.read("document.activeElement.tagName") == "BUTTON":
            # The buttons that sort come before the rows.
            await page.key("Tab", 9)
        assert await page.read(AT) == "1"
        await page.key("Enter", 13)
        await page.key("ArrowDown", 40)
        assert await page.read(AT) == "2"
        # The row the keyboard is on shows it.
        ring = "(() => { const s = getComputedStyle(document.activeElement);"
        ring += " return [s.outlineStyle, s.outlineWidth, s.outlineOffset]; })()"
        assert await page.read(ring) == ["solid", "3px", "-3px"]
        await page.key(" ", 32)
        await page.key("End", 35)
        assert await page.read(AT) == "3"
        await page.key("ArrowDown", 40)
        assert await page.read(AT) == "3"
        await page.key("Home", 36)
        await page.key("ArrowUp", 38)
        assert await page.read(AT) == "1"
        await page.key("ArrowDown", 40)
        # Tab goes on to what the row holds, and comes back to the row it left.
        assert await page.read(stops("click")) == ["-1", "0", "-1"]
        await page.key("Tab", 9)
        assert await page.read("document.activeElement.tagName") == "BUTTON"
        await page.key("Tab", 9, shift=True)
        assert await page.read(AT) == "2"
        # A key in the menu of a row is the menu's own.
        await page.key("Tab", 9)
        await page.key("Enter", 13)
        await page.key("Escape", 27)
        assert clicked == [1, 2]

        # Space on a row of a table that lets one be picked picks it.
        await page.read("document.querySelector(\"[data-node='root/pick'] tbody tr\").focus()")
        await page.key("ArrowDown", 40)
        await page.key(" ", 32)
        assert await page.read(rows_of("pick", "r.dataset.state ?? ''")) == ["", "selected", ""]

        # A row that goes when it is pressed leaves the keyboard on the row
        # that took its place, and the last row leaves it on the one before.
        await page.read("document.querySelector(\"[data-node='root/inbox'] tbody tr\").focus()")
        await page.key("ArrowDown", 40)
        await page.key("Enter", 13)
        assert await page.read(rows_of("inbox", "r.dataset.part")) == ["1", "3"]
        assert await page.read(AT) == "3"
        await page.key("Enter", 13)
        assert await page.read(AT) == "1"

        # A long table draws some of its rows, and the keyboard reaches them all.
        # A row it goes up to is not left under the header.
        await page.read(
            "document.querySelector(\"[data-node='root/long'] tbody tr[data-part]\").focus()"
        )
        await page.key("End", 35)
        await page.rest()
        assert await page.read(AT) == "300"
        for _ in range(12):
            await page.key("ArrowUp", 38)
        assert await page.read(AT) == "288"
        clear = """(() => {
            const row = document.activeElement.getBoundingClientRect();
            const head = document.querySelector("[data-node='root/long'] thead");
            return row.top >= head.getBoundingClientRect().bottom - 1;
        })()"""
        assert await page.read(clear)
        await page.key("Home", 36)
        await page.rest()
        assert await page.read(AT) == "1"
        await page.key("Enter", 13)
        assert clicked == [1, 2, 1]


async def test_a_chart_that_can_be_pressed_is_pressed_from_the_keyboard() -> None:
    app = mw.App("charts", public=None)
    rows = [{"m": "Jan", "v": 3}, {"m": "Feb", "v": 5}]
    clicks: list[Any] = []

    def note(s: mw.Session, point: dict[str, Any]) -> None:
        clicks.append(point)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.BarChart(rows, x="m", y="v", on_click=note, height=150, key="bar"),
            ui.LineChart(rows, x="m", y="v", on_click=note, height=150, key="line"),
            ui.PieChart(rows, x="m", y="v", on_click=note, height=150, key="pie"),
            ui.BarChart(rows, x="m", y="v", height=150, key="still"),
        )

    async with Page(app) as page:
        await wide(page)
        for name in ("bar", "line", "pie", "still"):
            chart = f"[data-node='root/{name}'] svg[role=application]"
            await page.read(f'document.querySelector("{chart}").focus()')
            await page.rest()
            await page.key("Enter", 13)
            await page.key("ArrowRight", 39)
            await page.key(" ", 32)
        # The bar of a chart with one series is the one pressed, as a pointer
        # would press it. A line is pressed at its x.
        assert [c.x for c in clicks] == ["Jan", "Feb"] * 3
        assert clicks[0] == ui.ChartClick(x="Jan", series="v", value=3, values={"v": 3})
        assert clicks[2] == ui.ChartClick(x="Jan", values={"v": 3})
        assert clicks[5] == ui.SliceClick(x="Feb", value=5, share=0.625)
        # A chart the keyboard comes back to shows no tooltip. Enter shows it
        # again, as on a chart nobody can press, and the next one presses.
        await page.read(
            "document.querySelector(\"[data-node='root/bar'] svg[role=application]\").focus()"
        )
        await page.rest()
        del clicks[:]
        await page.key("Enter", 13)
        assert clicks == []
        await page.key("Enter", 13)
        assert [c.x for c in clicks] == ["Feb"]
        # The keyboard stops at a pie once.
        stops = "document.querySelectorAll(\"[data-node='root/pie'] [tabindex='0']\").length"
        assert await page.read(stops) == 1


async def test_escape_over_a_multiselects_open_list_leaves_its_dialog_open() -> None:
    app = mw.App("escape", public=None)
    closed: list[bool] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Dialog(
                ui.MultiSelect(options=["North", "South", "East"], key="plain"),
                ui.MultiSelect(options=["North", "South", "East"], sortable=True, key="sorted"),
                open=not closed,
                title="Regions",
                on_close=lambda s, _: closed.append(True),
            ),
        )

    dialog = "!!document.querySelector('[data-slot=dialog-content]')"
    listed = "!!document.querySelector('[role=listbox]')"
    chosen = "document.querySelectorAll('[data-slot=combobox-chip]').length"
    async with Page(app) as page:
        for name in ("plain", "sorted"):
            await page.click(f"[data-node$='/{name}'] input")
            await page.key("ArrowDown", 40)
            await page.key("Enter", 13)
            assert await page.read(listed)
            await page.key("Escape", 27)
            # The key closed the list and went no further.
            assert not await page.read(listed)
            assert await page.read(dialog) and not closed
        assert await page.read(chosen) == 2
        # With no list open, Escape is the dialog's.
        await page.key("Escape", 27)
        assert closed == [True]


async def test_a_chip_longer_than_its_box_is_cut_and_keeps_its_cross() -> None:
    app = mw.App("chips", public=None)
    long = "A room on the quiet side of the house, with a desk, " * 3
    options = ["Short", ui.Option(value="long", label=long, icon="star")]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Stack(
                ui.MultiSelect(options=options, default=["long", "Short"], key="plain"),
                ui.MultiSelect(options=options, default=["long"], sortable=True, key="sorted"),
                ui.Select(options=options, default="long", key="one"),
                cls="w-72",
            ),
        )

    # How far a chip and its cross stay inside the right edge of their box.
    chips = "[data-node$='/%s'] [data-slot=combobox-chip]"
    room = """[...document.querySelectorAll("CHIPS")].map((c) => {
      const box = c.closest("[data-slot=combobox-chips]").getBoundingClientRect();
      const cross = c.querySelector("[data-slot=combobox-chip-remove]").getBoundingClientRect();
      return [box.right - c.getBoundingClientRect().right >= 0, box.right - cross.right >= 0];
    })""".replace("CHIPS", chips)
    titles = "[...document.querySelectorAll('[data-slot=combobox-chip]')].map((c) => c.title)"
    async with Page(app) as page:
        assert await page.read(room % "plain") == [[True, True], [True, True]]
        assert await page.read(room % "sorted") == [[True, True]]
        # The whole label is there for the pointer.
        assert await page.read(titles) == [long, "Short", long]
        # The chosen option of a select is cut the same way.
        cut = """(() => {
          const value = document.querySelector("[data-node$='/one'] [data-slot=select-value] span");
          return value.scrollWidth > value.clientWidth
            && getComputedStyle(value).textOverflow === "ellipsis";
        })()"""
        assert await page.read(cut)
        # The cross of the long chip can be pressed.
        await page.click("[data-node$='/plain'] [data-slot=combobox-chip-remove]")
        assert await page.read(titles) == ["Short", long]


@pytest.mark.parametrize("count", [80, 300])
async def test_a_table_that_fills_scrolls_in_the_room_left_and_cuts_a_long_column(
    count: int,
) -> None:
    app = mw.App("fills", public=None)
    long = "Take the path along the river, cross at the second bridge and keep left at the fork."
    rows = [
        {"id": i, "kind": "walk", "text": long if i % 2 else "Loop", "note": f"note {i}"}
        for i in range(1, count + 1)
    ]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        columns = [
            ui.Column(key="id", width=90),
            ui.Column(key="kind", format="badge"),
            ui.Column(key="text", lines=1),
            ui.Column(key="note"),
        ]
        table = ui.Table(
            rows=rows, columns=columns, search=True, fill=True, selection="rows", key="t"
        )
        return ui.Page(
            ui.Split(
                ui.Stack(ui.Text("Above the table"), table, fill=True, cls="p-4"),
                ui.Text("Beside it"),
                sizes=[50, 50],
            ),
        )

    measured = """(() => {
      const box = document.querySelector("[data-node$='/t'] .mw-scroll");
      const at = box.getBoundingClientRect();
      const heads = [...box.querySelectorAll("thead th")];
      const cut = [...box.querySelectorAll("tbody td div[title]")].find((d) => d.title.length > 9);
      return {
        bottom: at.bottom,
        page: document.documentElement.scrollHeight,
        scrolls: box.scrollHeight > box.clientHeight,
        sideways: box.scrollWidth > box.clientWidth,
        widths: heads.map((h) => Math.round(h.getBoundingClientRect().width)),
        cut: cut.scrollWidth > cut.clientWidth,
        title: cut.title,
      };
    })()"""
    async with Page(app) as page:
        await wide(page)
        seen = await page.read(measured)
        # The table ends in the window and scrolls its own rows, not the page.
        assert seen["bottom"] <= 700 and seen["page"] == 700 and seen["scrolls"]
        # The long column takes what the others leave and is cut, with its
        # whole text for the pointer. A column that said its width has it,
        # and so has the column of checkboxes, also in a table long enough
        # to draw only the rows in view.
        assert not seen["sideways"] and seen["cut"] and seen["title"] == long
        assert seen["widths"][:2] == [32, 90] and seen["widths"][3] > 150
        # The search reads what the cut hides.
        await page.read("document.querySelector(\"[data-node$='/t'] input\").focus()")
        await page.tab.call("Input.insertText", text="second bridge")
        await page.rest()
        summary = "document.querySelector(\"[data-node$='/t']\").lastElementChild.textContent"
        assert f"{count // 2} of {count} rows" in await page.read(summary)


async def test_a_form_that_was_not_heard_can_be_sent_again() -> None:
    class Desk(BaseModel):
        closed: bool = False
        saved: int = 0

    class Name(BaseModel):
        name: str = "Ada"

    app = mw.App("late", state=Desk, public=None)

    async def close(s: mw.Session[Desk], _: Any) -> None:
        await asyncio.sleep(0.3)
        s.state.closed = True

    def reopen(s: mw.Session[Desk], _: Any) -> None:
        s.state.closed = False

    def save(s: mw.Session[Desk], doc: Name) -> None:
        s.state.saved += 1

    @app.page("/")
    def home(s: mw.Session[Desk]) -> ui.Component:
        return ui.Page(
            ui.Button("Close", on_click=close),
            ui.Button("Reopen", on_click=reopen),
            ui.Form(Name, on_submit=save, disabled=s.state.closed, submit="Save", key="form"),
            ui.Text(f"saved {s.state.saved}"),
        )

    async with Page(app) as page:
        # The form is sent while the handler that closes it is at work.
        await page.read(
            "[...document.querySelectorAll('button')]"
            ".filter((b) => ['Close', 'Save'].includes(b.textContent)).forEach((b) => b.click())"
        )
        await asyncio.sleep(0.5)
        await page.rest()
        assert await shows(page, "saved 0")
        await page.press("Reopen")
        await page.press("Save")
        assert await shows(page, "saved 1")


async def test_the_keyboard_waits_for_a_component_that_is_on_its_way(tmp_path: Any) -> None:
    folder = tmp_path / "components"
    folder.mkdir()
    for name in ("Box", "Crate"):
        (folder / f"{name}.jsx").write_text(
            "export default ({ props, children }) =>"
            " <div><button>{props.says}</button>{children}</div>;",
            encoding="utf-8",
        )

    class Shown(BaseModel):
        box: bool = False
        crate: bool = False

    app = mw.App("late", state=Shown, public=None, components=folder)

    def show(what: str, name: str) -> Any:
        def shown(s: mw.Session[Shown], _: Any) -> None:
            setattr(s.state, what, True)
            s.focus(name)

        return shown

    @app.page("/")
    def home(s: mw.Session[Shown]) -> ui.Component:
        return ui.Page(
            ui.Button("Show the box", on_click=show("box", "box")),
            ui.Button("Show the crate", on_click=show("crate", "inside")),
            ui.Custom("Box", props={"says": "In the box"}, key="box") if s.state.box else None,
            ui.Custom("Crate", ui.Input(key="inside"), props={"says": "In the crate"}, key="crate")
            if s.state.crate
            else None,
        )

    # What the page fetches for a component is held until it is let through.
    hold = """(() => { const fetched = window.fetch; let let_go;
      const held = new Promise((go) => (let_go = go)); window.letThrough = let_go;
      window.fetch = (...asked) => String(asked[0]).includes("/components/")
        ? held.then(() => fetched(...asked)) : fetched(...asked); })()"""
    active = (
        "(() => { const e = document.activeElement;"
        " return (e.tagName === 'BUTTON' && e.textContent) || e.tagName; })()"
    )

    async def there(page: Page, says: str) -> None:
        await page.read("letThrough()")
        assert await shows(page, says)
        await page.rest()

    async with Page(app) as page:
        await page.read(hold)
        await page.press("Show the box")
        assert await page.read(active) == "BODY"
        await there(page, "In the box")
        assert await page.read(active) == "In the box"

    # A field that is held by such a component waits with it.
    async with Page(app) as page:
        await page.read(hold)
        await page.press("Show the crate")
        await there(page, "In the crate")
        assert await page.read(active) == "INPUT"

    # Someone who went on meanwhile keeps the keyboard where it is.
    async with Page(app) as page:
        await page.read(hold)
        await page.press("Show the box")
        await page.key("Tab", 9)
        assert await page.read(active) == "Show the box"
        await there(page, "In the box")
        assert await page.read(active) == "Show the box"


async def test_every_tone_and_every_way_to_set_out_children_is_drawn() -> None:
    app = mw.App("looks", public=None)
    tones = get_args(Tone)
    made: dict[str, dict[str, ui.Component]] = {
        "Text tone": {t: ui.Text("x", tone=t) for t in tones},
        "Stat tone": {t: ui.Stat(label="x", value="1", tone=t) for t in tones},
        "Icon tone": {t: ui.Icon("star", tone=t) for t in tones},
        "Card tone": {t: ui.Card(ui.Text("x"), tone=t) for t in tones},
        "Row justify": {j: ui.Row(ui.Text("x"), justify=j) for j in get_args(ui.Justify)},
        "Stack justify": {j: ui.Stack(ui.Text("x"), justify=j) for j in get_args(ui.Justify)},
        "Row align": {a: ui.Row(ui.Text("x"), align=a) for a in get_args(ui.Align)},
        "Stack align": {a: ui.Stack(ui.Text("x"), align=a) for a in get_args(ui.Align)},
    }

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            *(
                ui.Stack(c, cls=f"look-{n}-{m}")
                for n, looks in enumerate(made.values())
                for m, c in enumerate(looks.values())
            )
        )

    async with Page(app) as page:
        for n, (what, looks) in enumerate(made.items()):
            drawn = await page.read(
                f"[...document.querySelectorAll('[class*=look-{n}-]')]"
                '.map((e) => e.innerHTML.replace(/data-node="[^"]*"/g, \'\'))'
            )
            same: dict[str, list[str]] = {}
            for value, html in zip(looks, drawn, strict=True):
                same.setdefault(html, []).append(value)
            assert [v for v in same.values() if len(v) > 1] == [], what


async def test_a_forms_button_turns_when_its_submit_takes_a_moment() -> None:
    app = mw.App("saving", public=None)

    class Name(BaseModel):
        name: str = "Ada"

    async def slow(s: mw.Session, doc: Name) -> None:
        await s.task(asyncio.sleep, 0.9)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(Name, on_submit=slow, key="slow"),
            ui.Form(Name, on_submit=lambda s, doc: None, key="fast"),
        )

    def button(form: str) -> str:
        return (
            f"(() => {{ const b = document.querySelector(\"[data-node$='/{form}'] "
            'button[type=submit]"); return [b.disabled, !!b.querySelector("svg")]; })()'
        )

    def submit(form: str) -> str:
        return f"document.querySelector(\"[data-node$='/{form}'] button[type=submit]\").click()"

    async with Page(app) as page:
        # A submit that is answered at once never turns its button.
        turned = """new Promise((done) => {
          const b = document.querySelector("[data-node$='/fast'] button[type=submit]");
          let seen = false;
          const watch = new MutationObserver(() => { seen ||= !!b.querySelector("svg"); });
          watch.observe(b, { childList: true, subtree: true });
          b.click();
          setTimeout(() => done([b.disabled, seen]), 600);
        })"""
        assert await page.read(turned) == [False, False]
        # One that takes a moment greys the button at once and turns it after.
        await page.read(submit("slow"))
        await asyncio.sleep(0.1)
        assert await page.read(button("slow")) == [True, False]
        await asyncio.sleep(0.45)
        assert await page.read(button("slow")) == [True, True]
        await asyncio.sleep(0.8)
        await page.rest()
        assert await page.read(button("slow")) == [False, False]


@pytest.mark.parametrize("kind", ["dialog", "sheet"])
async def test_the_cross_of_a_dialog_or_a_sheet_lies_over_nothing(kind: str) -> None:
    app = mw.App("cross", public=None)
    made = ui.Dialog if kind == "dialog" else ui.Sheet
    long = "A title that is long enough to reach the far edge of what it is the title of"

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        titled = s.query.get("titled") == "1"
        field = ui.Input(value="delivery", clearable=True, key="field")
        return ui.Page(made(field, open=True, title=long if titled else None, key="over"))

    # Whether the cross lies clear of the title and of the first thing under it.
    clear = f"""(() => {{
      const cross = document.querySelector("[data-slot={kind}-close]").getBoundingClientRect();
      const apart = (e) => {{
        const r = e.getBoundingClientRect();
        return r.right <= cross.left || r.top >= cross.bottom;
      }};
      const title = document.querySelector("[data-slot={kind}-title]");
      const field = document.querySelector("[data-slot={kind}-body] input");
      return [title ? apart(title) : null, apart(field)];
    }})()"""
    async with Page(app) as page:
        await wide(page)
        assert await page.read(clear) == [None, True]
        await page.tab.call("Page.navigate", url=await page.read("location.origin") + "/?titled=1")
        assert await page.tab.value(DRAWN)
        await page.rest()
        assert await page.read(clear) == [True, True]


@pytest.mark.parametrize("mark", ["help", "info", "underline"])
async def test_a_tooltip_is_behind_the_mark_the_theme_chooses(mark: str) -> None:
    app = mw.App("tips", public=None, theme=Theme(tooltip_mark=mark))  # type: ignore[arg-type]
    pressed: list[bool] = []

    class Guest(BaseModel):
        name: str = ""

    class Booking(BaseModel):
        nights: int = Field(1, json_schema_extra={"tooltip": "From the day you arrive."})
        breakfast: bool = Field(True, json_schema_extra={"tooltip": "Served until ten."})
        guests: list[Guest] = Field([], json_schema_extra={"tooltip": "Everyone who stays."})
        name: str = ""

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Card(
                ui.Form(Booking, on_submit=lambda s, doc: None, key="form"),
                ui.Field(ui.Input(key="zone"), label="Zone", tooltip="Of the dates."),
                title="Booking",
                tooltip="For one room.",
                on_click=lambda s, _: pressed.append(True),
                key="card",
            ),
        )

    marks = """[...document.querySelectorAll("[data-slot=info-tip]")].map((m) => [
      m.tagName, !!m.querySelector("svg"), m.getAttribute("aria-label"),
      getComputedStyle(m).textDecorationStyle, m.textContent,
      m.getAttribute("aria-description")])"""
    shown = (
        "[...document.querySelectorAll('[data-slot=tooltip-content]')].map((e) => e.textContent)"
    )
    title = "[data-slot=card-title] [data-slot=info-tip]"
    async with Page(app) as page:
        found = await page.read(marks)
        # The card, three fields of the form, one of them a list, and the
        # field built by hand. The field without a tooltip has no mark.
        assert len(found) == 5
        if mark == "underline":
            assert [m[0] for m in found] == ["SPAN"] * 5 and not any(m[1] for m in found)
            assert {m[3] for m in found} == {"dotted"}
            assert [m[4] for m in found] == ["Booking", "Nights", "Breakfast", "Guests", "Zone"]
            # The explanation is the text's description, for a screen reader.
            assert found[1][5] == "From the day you arrive."
        else:
            assert [m[0] for m in found] == ["BUTTON"] * 5 and all(m[1] for m in found)
            # The explanation is the mark's name, for a screen reader.
            assert found[0][2] == "For one room." and found[1][2] == "From the day you arrive."
        # A label without a tooltip is as wide as its field, as it was.
        wide_as_field = """(() => {
          const field = document.querySelector('[data-field="/name"]');
          const label = field.querySelector("label").getBoundingClientRect();
          return Math.round(label.width) === Math.round(field.getBoundingClientRect().width);
        })()"""
        assert await page.read(wide_as_field)
        # The keyboard reaches a mark, and the explanation shows there.
        await page.read("document.querySelectorAll('[data-slot=info-tip]')[1].focus()")
        await page.key("Shift", 16)
        await asyncio.sleep(0.8)
        assert await page.read(shown) == ["From the day you arrive."]
        await page.key("Escape", 27)
        await page.read("document.activeElement.blur()")
        await asyncio.sleep(0.4)
        assert await page.read(shown) == []
        if mark == "underline":
            # The title of a card that can be pressed still presses it.
            await page.click(title)
            assert pressed == [True]
            return
        # A press on an icon is the icon's, and does not press the card it
        # is in. It shows the explanation, which is how a finger asks.
        at = await page.middle(title)
        for kind in ("touchStart", "touchEnd"):
            points = [{"x": at[0], "y": at[1]}] if kind == "touchStart" else []
            await page.tab.call("Input.dispatchTouchEvent", type=kind, touchPoints=points)
        await asyncio.sleep(0.6)
        assert await page.read(shown) == ["For one room."]
        assert pressed == []


async def test_the_back_button_passes_a_page_that_sends_the_session_on() -> None:
    app = mw.App("onward", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("Home"))

    @app.page("/tab")
    def tab(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("The tab itself"))

    @tab.connect
    def to_its_first_part(s: mw.Session) -> None:
        s.navigate("/tab/first")

    @app.page("/tab/first")
    def first(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("The first part"))

    where = "[location.pathname, document.querySelector('[data-node] p')?.textContent]"
    async with Page(app) as page:
        # The tab opens at the page's own address and lands on its first part.
        await page.tab.call("Page.navigate", url=await page.read("location.origin") + "/tab")
        assert await page.tab.value(DRAWN)
        await page.rest()
        assert await page.read(where) == ["/tab/first", "The first part"]
        # Back leaves the page, where it used to be sent on again.
        await page.read("history.back()")
        await asyncio.sleep(0.5)
        assert await page.tab.value(DRAWN)
        await page.rest()
        assert await page.read(where) == ["/", "Home"]


async def test_in_a_horizontal_form_the_fields_start_on_one_line() -> None:
    app = mw.App("beside", public=None)

    class Address(BaseModel):
        street: str = Field("", title="Street and number")
        city: str = Field("", title="City")

    class Booking(BaseModel):
        name: str = Field("", title="Name", min_length=1)
        arrival: str = Field("", title="Day of arrival", description="Ready from three.")
        breakfast: bool = Field(True, title="Breakfast")
        note: str = Field("", title="Anything else that we should know before you come")
        code: str = Field("", title="Thereisnoplacetobreakthislabelanywhereatall")
        address: Address = Field(default_factory=Address, title="Address")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def form(key: str) -> ui.Form:
            return ui.Form(Booking, layout="horizontal", on_submit=lambda s, doc: None, key=key)

        return ui.Page(
            ui.Stack(form("roomy"), cls="max-w-xl"),
            ui.Stack(form("tight"), cls="w-80"),
        )

    measured = """(() => {
      const node = document.querySelector("[data-node$='/%s']");
      const form = node.matches("form") ? node : node.querySelector("form");
      const box = (e) => e.getBoundingClientRect();
      const field = (p) => form.querySelector(`[data-field="${p}"]`);
      const control = (p) => box(field(p).querySelector("input, [role=switch]"));
      const label = (p) => box(field(p).querySelector("label"));
      const round = (n) => Math.round(n);
      const help = field("/arrival").querySelector("[data-slot=field-description]");
      const said = field("/name").querySelector("[data-slot=field-error]");
      return {
        starts: ["/name", "/arrival", "/breakfast", "/note", "/code"].map(
          (p) => round(control(p).left)),
        section: ["/address/street", "/address/city"].map((p) => round(control(p).left)),
        left: round(box(form).left),
        beside: ["/name", "/note", "/code"].every((p) => label(p).right <= control(p).left),
        above: ["/name", "/note", "/code"].every((p) => label(p).bottom <= control(p).top),
        wrapped: [label("/note").height > 30, label("/code").height > 30],
        room: round(control("/name").width),
        help: [round(box(help).left), box(help).top >= control("/arrival").bottom],
        issue: said ? [round(box(said).left), box(said).top >= control("/name").bottom] : null,
        fits: form.scrollWidth <= form.clientWidth,
      };
    })()"""
    async with Page(app) as page:
        await wide(page)
        await page.press("Save", 0)
        await page.press("Save", 1)
        seen = await page.read(measured % "roomy")
        # The labels are one column and the fields start where it ends, a
        # switch among them. A label too long for the column wraps, also
        # one that is a single long word, and leaves the fields their room.
        assert len(set(seen["starts"])) == 1 and seen["starts"][0] > seen["left"] + 100
        assert seen["beside"] and seen["wrapped"] == [True, True]
        assert seen["room"] > 250 and seen["fits"]
        # A field's help and what is wrong with it stand under it.
        assert seen["help"] == [seen["starts"][0], True]
        assert seen["issue"] == [seen["starts"][0], True]
        # A model in a model has a column of its own for its labels.
        assert len(set(seen["section"])) == 1
        # With little room, in a narrow part of a wide window as on a
        # phone, the label is above its field.
        tight = await page.read(measured % "tight")
        assert tight["above"] and not tight["beside"] and tight["fits"]
        assert {tight["starts"][i] for i in (0, 1, 3, 4)} == {tight["left"]}
        assert tight["room"] > 250


class Stopwatch(BaseModel):
    pressed: list[str] = []
    asking: bool = False
    unit: str | None = None
    bare: bool = False


# Where a floating thing is in the window, by a class of its own.
PLACE = """(() => {
  const r = document.querySelector(%s).closest(".fixed").getBoundingClientRect();
  return [Math.round(r.x), Math.round(r.y)];
})()"""


async def test_what_a_floating_thing_draws_elsewhere_keeps_its_presses() -> None:
    """A menu, a list of options and a dialog are drawn outside what
    declares them. A floating thing that can be dragged took the press on
    one of them for the start of a drag, and its click with it."""
    app = mw.App("stopwatch", public=None, state=Stopwatch)

    def note(what: str) -> Any:
        def noted(s: mw.Session[Stopwatch], value: Any = None) -> None:
            s.state.pressed.append(what if value is None else f"{what} {value}")
            s.state.asking = False

        return noted

    @app.page("/")
    def home(s: mw.Session[Stopwatch]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Text("; ".join(st.pressed), cls="pressed"),
            ui.Floating(
                ui.Card(
                    ui.Text("Stopwatch", cls="its-name"),
                    ui.DropdownMenu(
                        trigger=ui.Button("More", variant="ghost"),
                        items=[ui.MenuItem(id="lap", label="Lap")],
                        on_select=note("menu"),
                    ),
                    ui.Select(
                        options=["Seconds", "Minutes"],
                        value=st.unit,
                        placeholder="Unit",
                        on_change=note("unit"),
                    ),
                    ui.Button("Reset", on_click=lambda s, _: setattr(s.state, "asking", True)),
                    ui.Dialog(
                        ui.Text("The laps go with it.", cls="its-warning"),
                        open=st.asking,
                        title="Reset the stopwatch?",
                        footer=ui.Button("Yes, reset", on_click=note("reset")),
                        on_close=lambda s, _: setattr(s.state, "asking", False),
                    ),
                    cls="w-72",
                ),
                draggable=True,
                resizable=True,
            ),
        )

    pressed = "document.querySelector('.pressed').textContent"
    async with Page(app) as page:
        await page.click("button", "More")
        await page.click("[role=menuitem]", "Lap")
        assert await page.read(pressed) == "menu lap"
        await page.click("[role=combobox]")
        await page.click("[role=option]", "Minutes")
        assert await page.read(pressed) == "menu lap; unit Minutes"
        await page.click("button", "Reset")
        # A drag over the dialog's own words moves nothing under it.
        before = await page.read(PLACE % json.dumps(".its-name"))
        x, y = await page.middle(".its-warning")
        await page.drag(".its-warning", (x + 60, y + 40))
        assert await page.read(PLACE % json.dumps(".its-name")) == before
        await page.click("button", "Yes, reset")
        assert await page.read(pressed) == "menu lap; unit Minutes; reset"
        # Nor does a press on what dims the page behind the dialog, where
        # the edge of the floating thing lies under it, pull at that edge.
        await page.click("button", "Reset")
        box = """(() => { const r = document.querySelector(".its-name").closest(".fixed")
          .getBoundingClientRect(); return [r.x, r.y + r.height / 2, Math.round(r.width)]; })()"""
        x, y, width = await page.read(box)
        mouse = {"button": "left", "clickCount": 1}
        await page.tab.call("Input.dispatchMouseEvent", type="mousePressed", x=x + 2, y=y, **mouse)
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseMoved", x=x - 60, y=y, buttons=1, **mouse
        )
        await page.let_go((x - 60, y))
        assert (await page.read(box))[2] == width


async def test_a_floating_thing_with_a_handle_is_dragged_by_the_handle_alone() -> None:
    app = mw.App("stopwatch", public=None, state=Stopwatch)

    def reset(s: mw.Session[Stopwatch], _: Any) -> None:
        s.state.pressed.append("reset")

    @app.page("/")
    def home(s: mw.Session[Stopwatch]) -> ui.Component:
        return ui.Page(
            ui.Text(f"pressed {len(s.state.pressed)}", cls="count"),
            ui.Button("Hide the handle", on_click=lambda s, _: setattr(s.state, "bare", True)),
            ui.Floating(
                ui.Card(
                    ui.DragHandle(
                        ui.Row(
                            ui.Text("Stopwatch", cls="handle-words"),
                            ui.Button("Reset", variant="ghost", on_click=reset),
                            justify="between",
                        ),
                        hidden=s.state.bare,
                        cls="handle",
                    ),
                    ui.Text("Four laps, the fastest in 58 seconds.", cls="body-words"),
                    cls="w-72",
                ),
                draggable=True,
            ),
            ui.Floating(
                ui.Card(ui.Text("No handle here.", cls="whole-words"), cls="w-48"),
                side="left",
                draggable=True,
            ),
        )

    def place(of: str) -> str:
        return PLACE % json.dumps(of)

    look = "(() => { const s = getComputedStyle(document.querySelector(%s));"
    look += " return [s.cursor, s.userSelect]; })()"
    async with Page(app) as page:
        start = await page.read(place(".handle"))
        # By its body it stays where it is, and the words there are text
        # like any other.
        x, y = await page.middle(".body-words")
        await page.drag(".body-words", (x - 120, y - 90))
        assert await page.read(place(".handle")) == start
        assert await page.read(look % json.dumps(".body-words")) == ["auto", "auto"]
        assert (await page.read(look % json.dumps(".handle")))[0] == "grab"
        # By its handle it goes along, also now that the drag before has
        # left text selected around the handle, where a press is to the
        # browser the start of a drag of that text.
        assert await page.read("String(window.getSelection())") != ""
        x, y = await page.middle(".handle-words")
        await page.drag(".handle-words", (x - 120, y - 90))
        moved = await page.read(place(".handle"))
        assert [moved[0] - start[0], moved[1] - start[1]] == [-120, -90]
        # A button in the handle is pressed, and is not a place to drag by.
        await page.click("button", "Reset")
        assert "pressed 1" in await page.read("document.querySelector('.count').textContent")
        assert await page.read(place(".handle")) == moved
        # One without a handle is dragged by the whole of it.
        start = await page.read(place(".whole-words"))
        x, y = await page.middle(".whole-words")
        await page.drag(".whole-words", (x + 80, y - 60))
        moved = await page.read(place(".whole-words"))
        assert [moved[0] - start[0], moved[1] - start[1]] == [80, -60]
        # And so is one whose handle is hidden, which nobody could reach.
        await page.click("button", "Hide the handle")
        start = await page.read(place(".body-words"))
        x, y = await page.middle(".body-words")
        await page.drag(".body-words", (x + 50, y - 40))
        moved = await page.read(place(".body-words"))
        assert [moved[0] - start[0], moved[1] - start[1]] == [50, -40]


async def test_a_floating_thing_ends_where_the_pointer_lets_go() -> None:
    """The last move of a drag may not be drawn yet when the pointer lets
    go, or may never have been said. Where it lets go is where the thing
    ends, and how big."""
    app = mw.App("stopwatch", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Floating(
                ui.Card(ui.Text("Four laps.", cls="laps"), cls="h-full"),
                draggable=True,
                resizable=True,
            )
        )

    box = """(() => { const r = document.querySelector(".laps").closest(".fixed")
      .getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); })()"""
    async with Page(app) as page:
        left, top, width, height = await page.read(box)
        # Carried part of the way, and let go further on with no move there.
        x, y = await page.middle(".laps")
        await page.drag(".laps", (x - 60, y - 30), let_go=False)
        await page.let_go((x - 100, y - 70))
        assert await page.read(box) == [left - 100, top - 70, width, height]
        # The same of an edge that is pulled: the left one, by its middle.
        left, top = left - 100, top - 70
        x, y = left + 2, top + height / 2
        mouse = {"button": "left", "clickCount": 1}
        await page.tab.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, **mouse)
        await page.tab.call(
            "Input.dispatchMouseEvent", type="mouseMoved", x=x - 30, y=y, buttons=1, **mouse
        )
        await page.let_go((x - 80, y))
        assert await page.read(box) == [left - 80, top, width + 80, height]


LINEUP = """
import { memo } from "react";
import { useRowDrag, RowGrip, Editable } from "millwork";

const Row = memo(function Row({ runner, row, grip, emit }) {
  window.__drawn = (window.__drawn || 0) + 1;
  return (
    <tr {...row}>
      <td className="h-6 w-6 border-b"><RowGrip {...grip} label={`Move ${runner.name}`} /></td>
      <td className="h-6 w-56 border-b">
        <Editable
          value={runner.name}
          label="Name"
          onCommit={(name) => emit("rename", { key: runner.key, name })}
        />
      </td>
    </tr>
  );
});

export default function Lineup({ props, emit }) {
  const runners = new Map(props.runners.map((r) => [r.key, r]));
  const drag = useRowDrag({
    keys: props.runners.map((r) => r.key),
    onMove: (key, to) => emit("move", { key, to }),
  });
  return (
    <table className="border-separate border-spacing-0 text-xs">
      <tbody ref={drag.list}>
        {drag.order.map((key) => (
          <Row
            key={key}
            runner={runners.get(key)}
            row={drag.row(key)}
            grip={drag.grip(key)}
            emit={emit}
          />
        ))}
      </tbody>
    </table>
  );
}
"""


class Runners(BaseModel):
    runners: list[dict[str, str]] = [{"key": f"r{i}", "name": f"Runner {i}"} for i in range(20)]
    said: list[str] = []


async def test_rows_of_a_custom_component_are_dragged_and_a_text_is_typed_over(
    tmp_path: Any,
) -> None:
    (tmp_path / "components").mkdir()
    (tmp_path / "components" / "Lineup.jsx").write_text(LINEUP, encoding="utf-8")
    app = mw.App("lineup", state=Runners, public=None, components=tmp_path / "components")

    def move(s: mw.Session[Runners], asked: dict[str, Any]) -> None:
        rows = s.state.runners
        at = next(i for i, r in enumerate(rows) if r["key"] == asked["key"])
        s.state.said.append(f"move {asked['key']} {asked['to']}")
        # One runner has a place that is not the page's to change.
        if asked["key"] != "r5":
            rows.insert(asked["to"], rows.pop(at))

    def rename(s: mw.Session[Runners], asked: dict[str, Any]) -> None:
        s.state.said.append(f"rename {asked['key']} {asked['name']}")
        if asked["name"] != "nobody":
            next(r for r in s.state.runners if r["key"] == asked["key"])["name"] = asked["name"]

    @app.page("/")
    def home(s: mw.Session[Runners]) -> ui.Component:
        return ui.Page(
            ui.Text("; ".join(s.state.said), cls="said"),
            ui.Custom(
                "Lineup",
                props={"runners": s.state.runners},
                events={"move": move, "rename": rename},
                key="lineup",
            ),
        )

    order = "[...document.querySelectorAll('tbody tr')].map((r) => r.dataset.mwRow).join(' ')"
    said = "document.querySelector('.said').textContent.split('; ').pop()"
    names = "[...document.querySelectorAll('tbody tr')].slice(0, 4).map((r) => r.textContent)"

    def grip(key: str) -> str:
        return f"tr[data-mw-row='{key}'] .mw-row-grip"

    def name(key: str) -> str:
        return f"tr[data-mw-row='{key}'] .mw-editable"

    start = " ".join(f"r{i}" for i in range(20))
    async with Page(app) as page:
        assert await shows(page, "Runner 19")
        await page.rest()
        assert await page.read(order) == start
        high = await page.read("document.querySelector('tbody tr').getBoundingClientRect().height")
        # Carried down past two rows, a row is dropped in the third's place.
        x, y = await page.middle(grip("r1"))
        await page.drag(grip("r1"), (x, y + 2 * high + 3))
        assert await page.read(said) == "move r1 3"
        assert (await page.read(order)).startswith("r0 r2 r3 r1 r4")
        # A row the page does not move is back in its place as soon as the
        # page has said so, and not after a wait.
        x, y = await page.middle(grip("r5"))
        await page.drag(grip("r5"), (x, y - 2 * high - 3))
        assert await page.read(said) == "move r5 3"
        assert (await page.read(order)).startswith("r0 r2 r3 r1 r4 r5 r6")
        # A place at a time by the keyboard, which stays on the grip.
        await page.read(f"document.querySelector({json.dumps(grip('r0'))}).focus()")
        await page.key("ArrowDown", 40, alt=True)
        assert (await page.read(order)).startswith("r2 r0 r3 r1")
        assert (
            await page.read("document.activeElement.getAttribute('aria-label')") == "Move Runner 0"
        )
        # Three places in quick succession, none of them waited for: each
        # goes from where the one before left the row, and the row does not
        # jump back as the page answers the first.
        down = {"key": "ArrowDown", "code": "ArrowDown", "windowsVirtualKeyCode": 40}
        for _ in range(3):
            for kind in ("keyDown", "keyUp"):
                await page.tab.call("Input.dispatchKeyEvent", type=kind, modifiers=ALT, **down)
        assert (await page.read(order)).startswith("r2 r3 r1 r4 r0 r5")
        await page.rest()
        assert (await page.read(order)).startswith("r2 r3 r1 r4 r0 r5")
        assert (
            await page.read("document.activeElement.getAttribute('aria-label')") == "Move Runner 0"
        )
        await page.read(f"document.querySelector({json.dumps(grip('r0'))}).focus()")
        for _ in range(3):
            await page.key("ArrowUp", 38, alt=True)
        assert (await page.read(order)).startswith("r2 r0 r3 r1")
        # A name is typed over, and only its own row is drawn again.
        await page.read("window.__drawn = 0")
        await page.click(name("r3"))
        await page.tab.call("Input.insertText", text="Ada")
        await page.key("Enter", 13)
        assert await page.read(said) == "rename r3 Ada"
        assert await page.read(names) == ["Runner 2", "Runner 0", "Ada", "Runner 1"]
        assert await page.read("window.__drawn") == 1
        assert await page.read("document.activeElement.textContent") == "Ada"
        # Escape leaves it as it was and says nothing.
        await page.click(name("r3"))
        await page.tab.call("Input.insertText", text="Grace")
        await page.key("Escape", 27)
        assert await page.read(names) == ["Runner 2", "Runner 0", "Ada", "Runner 1"]
        assert await page.read(said) == "rename r3 Ada"
        # A name the page does not take is the old one again at once.
        await page.click(name("r3"))
        await page.tab.call("Input.insertText", text="nobody")
        await page.key("Enter", 13)
        assert await page.read(said) == "rename r3 nobody"
        assert await page.read(names) == ["Runner 2", "Runner 0", "Ada", "Runner 1"]


async def test_columns_of_one_group_stand_under_one_heading() -> None:
    app = mw.App("sales", public=None)
    columns = [
        ui.Column(key="region", header="Region"),
        ui.Column(key="q3", header="Q3", group="2023", align="right"),
        ui.Column(key="q4", header="Q4", group="2023", align="right"),
        ui.Column(key="q1", header="Q1", group="2024", align="right"),
        ui.Column(key="growth", header="Growth", format="percent", align="right"),
    ]

    def rows(n: int) -> list[dict[str, Any]]:
        return [
            {"id": i, "region": f"Region {i}", "q3": 100 + i, "q4": 300 - i, "q1": i, "growth": 0.1}
            for i in range(n)
        ]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Table(rows=rows(4), columns=columns, selection="rows", filters=True, key="short"),
            ui.Table(rows=rows(400), columns=columns, height=200, key="long"),
        )

    def head(table: str) -> str:
        return (
            f"[...document.querySelectorAll(\"[data-node='root/{table}'] thead tr\")]"
            ".map((r) => [...r.children].map((c) => [c.colSpan, c.textContent.trim()]))"
        )

    async with Page(app) as page:
        groups, heads, filters = await page.read(head("short"))
        # One cell over each run of columns: the checkbox and Region have
        # no group, the two quarters of 2023 share theirs, and Growth is
        # alone again. The headers and the filters stay one cell a column.
        assert groups == [[2, ""], [2, "2023"], [1, "2024"], [1, ""]]
        assert [text for _, text in heads] == ["", "Region", "Q3", "Q4", "Q1", "Growth"]
        # A group is a header of the columns under it, and the cell over
        # columns without one is no header at all.
        tags = "[...document.querySelector(\"[data-node='root/short'] thead tr\").children]"
        assert await page.read(f"{tags}.map((c) => c.tagName + (c.scope || ''))") == [
            "TD",
            "THcol",
            "THcol",
            "TD",
        ]
        assert len(filters) == 6 and all(span == 1 for span, _ in heads + filters)
        # A column under a group is sorted by as any other.
        first = (
            "document.querySelector(\"[data-node='root/short'] tbody tr\").children[1].textContent"
        )
        assert await page.read(first) == "Region 0"
        await page.click("[data-node='root/short'] thead button", "Q4")
        await page.click("[data-node='root/short'] thead button", "Q4")
        assert await page.read(first) == "Region 0"
        await page.click("[data-node='root/short'] thead button", "Q1")
        await page.click("[data-node='root/short'] thead button", "Q1")
        assert await page.read(first) == "Region 3"
        # A long table measures its columns by the row of headers, which
        # is the last one, and both rows stay over the rows as they scroll.
        groups, heads = await page.read(head("long"))
        assert groups == [[1, ""], [2, "2023"], [1, "2024"], [1, ""]] and len(heads) == 5
        scroller = "document.querySelector(\"[data-node='root/long'] .mw-scroll\")"
        await page.read(f"{scroller}.scrollTop = 5000")
        await page.rest()
        tops = await page.read(
            f"(() => {{ const box = {scroller}.getBoundingClientRect();"
            f" return [...{scroller}.querySelectorAll('thead tr')]"
            ".map((r) => Math.round(r.getBoundingClientRect().top - box.top)); })()"
        )
        assert tops[0] in (0, 1) and tops[1] > tops[0]
        cells = f"{scroller}.querySelector('tbody tr[data-slot=table-row]').children.length"
        assert await page.read(cells) == 5


class Songs(BaseModel):
    songs: list[dict[str, Any]] = [
        {"id": i, "title": title}
        for i, title in enumerate(["Opening", "Harbor", "Slow", "Loud", "Encore", "Finale"])
    ]
    picked: list[int] = []
    one: list[int] = []
    said: list[str] = []


async def test_rows_of_a_table_are_dragged_and_selected_in_the_order_they_are_shown() -> None:
    app = mw.App("songs", state=Songs, public=None)

    def move(s: mw.Session[Songs], moved: ui.RowMove) -> None:
        songs = s.state.songs
        s.state.said.append(f"move {moved.key} {moved.to}")
        # The finale is last, and stays there.
        if moved.key != 5:
            at = next(i for i, song in enumerate(songs) if song["id"] == moved.key)
            songs.insert(moved.to, songs.pop(at))

    @app.page("/")
    def home(s: mw.Session[Songs]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Text(f"{'; '.join(st.said)} | {st.picked} | {st.one}", cls="said"),
            ui.Table(
                rows=st.songs,
                columns=[ui.Column(key="title", header="Title", group="Set")],
                on_move=move,
                selection="rows",
                selected=st.picked,
                on_select=lambda s, keys: setattr(s.state, "picked", keys),
                key="many",
            ),
            ui.Table(
                rows=st.songs,
                columns=["title"],
                on_move=move,
                selection="row",
                selected=st.one,
                on_select=lambda s, keys: setattr(s.state, "one", keys),
                key="one",
            ),
        )

    def titles(table: str) -> str:
        return (
            f"[...document.querySelectorAll(\"[data-node='root/{table}'] tbody tr\")]"
            ".map((r) => r.lastElementChild.textContent).join(' ')"
        )

    def grip(table: str, n: int) -> str:
        return f"[data-node='root/{table}'] tbody tr:nth-child({n}) .mw-row-grip"

    said = "document.querySelector('.said').textContent"
    async with Page(app) as page:
        # Both tables in view, so a press at a row of the second lands on it.
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=900,
            height=1000,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        assert await page.read(titles("many")) == "Opening Harbor Slow Loud Encore Finale"
        # A table whose rows are dragged is not sorted by its columns.
        assert not await page.read("document.querySelectorAll('thead button').length")
        row = "document.querySelector(\"[data-node='root/many'] tbody tr\")"
        high = await page.read(f"{row}.getBoundingClientRect().height")
        # The second row is carried past two others and dropped.
        x, y = await page.middle(grip("many", 2))
        await page.drag(grip("many", 2), (x, y + 2 * high + 4))
        assert await page.read(titles("many")) == "Opening Slow Loud Harbor Encore Finale"
        assert await page.read(titles("one")) == "Opening Slow Loud Harbor Encore Finale"
        assert (await page.read(said)).startswith("move 1 3 |")
        # A range picked with shift is the rows from the first to the third
        # as they are shown now, and not as they were.
        box = "[data-node='root/many'] tbody tr:nth-child({}) [role=checkbox]"
        await page.click(box.format(1))
        await page.click(box.format(3), shift=True)
        assert (await page.read(said)).split(" | ")[1] == "[0, 2, 3]"
        # A row that is one of several selected is moved alone, and the
        # others stay selected.
        x, y = await page.middle(grip("many", 1))
        await page.drag(grip("many", 1), (x, y + high + 4))
        assert await page.read(titles("many")) == "Slow Opening Loud Harbor Encore Finale"
        assert (await page.read(said)).split(" | ")[1] == "[0, 2, 3]"
        picked = "[...document.querySelectorAll(\"[data-node='root/many'] tbody tr\")]"
        assert await page.read(f"{picked}.map((r) => r.dataset.state === 'selected')") == [
            True,
            True,
            True,
            False,
            False,
            False,
        ]
        # In a table whose rows are selected by a press, a press on the
        # grip is not one on the row, and a press beside it is.
        await page.click(grip("one", 2))
        assert (await page.read(said)).split(" | ")[2] == "[]"
        await page.click("[data-node='root/one'] tbody tr:nth-child(2) td:last-child")
        assert (await page.read(said)).split(" | ")[2] == "[0]"
        # A row the page does not move is back at once.
        x, y = await page.middle(grip("one", 6))
        await page.drag(grip("one", 6), (x, y - 2 * high - 4))
        assert (await page.read(said)).split(" | ")[0].endswith("move 5 3")
        assert await page.read(titles("one")) == "Slow Opening Loud Harbor Encore Finale"
        # A place at a time by the keyboard, which stays on the grip.
        await page.read(f"document.querySelector({json.dumps(grip('one', 1))}).focus()")
        await page.key("ArrowDown", 40, alt=True)
        assert await page.read(titles("one")) == "Opening Slow Loud Harbor Encore Finale"
        assert await page.read("document.activeElement.className") == "mw-row-grip"


class Stages(BaseModel):
    stages: list[dict[str, Any]] = [
        {
            "id": i,
            "stage": name,
            "hours": 2.5 + i / 2,
            "climb": 300 + i * 120,
            "shade": 0.1,
            "open": i % 2 == 0,
        }
        for i, name in enumerate(["Ford", "Saddle", "Hut", "Summit"])
    ]
    said: list[str] = []


async def test_the_cells_of_a_table_are_typed_over_by_the_mouse_and_the_keyboard() -> None:
    app = mw.App("stages", state=Stages, public=None)
    closed = asyncio.Event()

    async def close(s: mw.Session[Stages], row: dict[str, Any]) -> None:
        await closed.wait()
        s.state.stages.remove(row)

    def edit(s: mw.Session[Stages], typed: ui.CellEdit) -> None:
        s.state.said.append(f"{typed.key}.{typed.column}={typed.value!r}")
        row = next(r for r in s.state.stages if r["id"] == typed.key)
        # A stage has a name: one that is emptied stays as it was. And one
        # that is called off is no stage any more.
        if typed.value == "Called off":
            s.state.stages.remove(row)
        elif typed.column != "stage" or typed.value:
            row[typed.column] = typed.value
        # One that is closing goes a while later, by no doing of the tab's.
        if typed.value == "Closing":
            s.task(close, s, row, quiet=True)

    @app.page("/")
    def home(s: mw.Session[Stages]) -> ui.Component:
        return ui.Page(
            ui.Text(" | ".join(s.state.said), cls="said"),
            ui.Table(
                rows=s.state.stages,
                columns=[
                    ui.Column(key="stage", header="Stage", editable=True),
                    ui.Column(key="hours", header="Hours", format="number", editable=True),
                    ui.Column(key="climb", header="Climb", format="integer"),
                    ui.Column(key="shade", header="Shade", format="percent", editable=True),
                    ui.Column(key="open", header="Open", format="bool", editable=True),
                ],
                sortable=False,
                on_edit=edit,
                key="route",
            ),
        )

    last = "document.querySelector('.said').textContent.split(' | ').pop()"
    on = (
        "(() => { const a = document.activeElement; const r = a.closest('tr');"
        " return [a.tagName, a.dataset.col ?? '', r ? r.dataset.part : '']; })()"
    )

    def cell(row: int, column: str) -> str:
        return f"tbody tr:nth-child({row}) [data-col='{column}']"

    def says(row: int, column: str) -> str:
        return f"document.querySelector({json.dumps(cell(row, column))}).textContent"

    async def keys(text: str) -> None:
        for character in text:
            press = {"key": character, "text": character}
            await page.tab.call("Input.dispatchKeyEvent", type="keyDown", **press)
            await page.tab.call("Input.dispatchKeyEvent", type="keyUp", key=character)
        await page.rest()

    async with Page(app) as page:
        # The cells that are typed over are one stop for Tab.
        assert await page.read("document.querySelectorAll('tbody [tabindex=\"0\"]').length") == 1
        widths = "[...document.querySelectorAll('thead th')].map((c) => c.offsetWidth)"
        before = await page.read(widths)
        # A press opens a cell with what it holds selected, and the field
        # changes no column's width. Enter says it and goes down.
        await page.click(cell(1, "stage"))
        assert await page.read("document.activeElement.value") == "Ford"
        await page.tab.call("Input.insertText", text="Ford to the pass, by the long way round")
        assert await page.read(widths) == before
        await page.key("Enter", 13)
        assert await page.read(last) == "0.stage='Ford to the pass, by the long way round'"
        assert await page.read(on) == ["BUTTON", "stage", "1"]
        # A character typed on a cell opens it and is the first one in it.
        # Tab says it and goes to the next cell that is typed over.
        await keys("Pass")
        assert await page.read("document.activeElement.value") == "Pass"
        await page.key("Tab", 9)
        assert await page.read(last) == "1.stage='Pass'"
        assert await page.read(on) == ["BUTTON", "hours", "1"]
        # A number, and Tab again, which passes the column that is not typed over.
        await page.key("Enter", 13)
        assert await page.read("document.activeElement.value") == "3"
        await page.tab.call("Input.insertText", text="4.25")
        await page.key("Tab", 9)
        assert await page.read(last) == "1.hours=4.25"
        assert await page.read(on) == ["BUTTON", "shade", "1"]
        # What is no number keeps the field open and says so. Escape then
        # leaves the cell as it was, with the keyboard on it.
        await page.key("F2", 113)
        await page.tab.call("Input.insertText", text="lots")
        await page.key("Enter", 13)
        assert await page.read(
            "[document.activeElement.tagName, document.activeElement.getAttribute('aria-invalid')]"
        ) == ["INPUT", "true"]
        await page.key("Escape", 27)
        assert await page.read(last) == "1.hours=4.25"
        assert await page.read(on) == ["BUTTON", "shade", "1"]
        # A percent is typed as it is shown.
        await keys("40")
        await page.key("Enter", 13)
        assert await page.read(last) == "1.shade=0.4" and await page.read(says(2, "shade")) == "40%"
        assert await page.read(on) == ["BUTTON", "shade", "2"]
        # The arrow keys go between the cells that are typed over, and a
        # yes or no is set where it stands.
        await page.key("ArrowRight", 39)
        assert (await page.read(on))[1:] == ["open", "2"]
        await page.tab.call(
            "Input.dispatchKeyEvent", type="keyDown", key=" ", code="Space", text=" "
        )
        await page.tab.call("Input.dispatchKeyEvent", type="keyUp", key=" ", code="Space")
        await page.rest()
        assert await page.read(last) == "2.open=False"
        for _ in range(3):
            await page.key("ArrowLeft", 37)
        await page.key("ArrowUp", 38)
        assert await page.read(on) == ["BUTTON", "stage", "1"]
        # A value the page does not take is the old one again at once.
        await page.key("Enter", 13)
        await page.tab.call("Input.insertText", text=" ")
        await page.key("Enter", 13)
        assert await page.read(last) == "1.stage=''"
        assert await page.read(says(2, "stage")) == "Pass"
        # Leaving a field by a press elsewhere says what is in it.
        await page.click(cell(4, "hours"))
        await page.tab.call("Input.insertText", text="6")
        await page.click(".said")
        assert await page.read(last) == "3.hours=6.0"
        assert await page.read("document.querySelectorAll('tbody .mw-editable-field').length") == 0
        # Tab goes on from a yes or no as it does from a field: from the
        # percent of a row to its yes or no, and on to the next row.
        await page.click(cell(1, "shade"))
        await page.key("Tab", 9)
        assert (await page.read(on))[1:] == ["open", "0"]
        await page.key("Tab", 9)
        assert await page.read(on) == ["BUTTON", "stage", "1"]
        # A field that is opened and left as it was says nothing, whichever
        # way it is left: the cell shows 10% and the row may hold more.
        await page.click(cell(1, "shade"))
        assert await page.read("document.activeElement.value") == "10"
        await page.key("Enter", 13)
        assert await page.read(last) == "3.hours=6.0"
        assert await page.read(on) == ["BUTTON", "shade", "1"]
        # Before the first cell there is none to go back to, and the
        # keyboard is on the cell again, from where Tab leaves the table.
        await page.click(cell(1, "stage"))
        await page.key("Tab", 9, shift=True)
        assert await page.read(last) == "3.hours=6.0"
        assert await page.read(on) == ["BUTTON", "stage", "0"]
        # A row that goes while the keyboard is on one of its cells leaves
        # the keyboard on the cell that took its place.
        await page.click(cell(2, "stage"))
        await page.tab.call("Input.insertText", text="Called off")
        await page.key("Tab", 9)
        assert await page.read(last) == "1.stage='Called off'"
        assert await page.read("document.querySelectorAll('tbody tr').length") == 3
        assert await page.read(on) == ["BUTTON", "hours", "2"]
        # A row that the page takes away while one of its cells is open
        # takes what was typed with it, and leaves the keyboard on the
        # table: the rest of what is typed is for no other row.
        await page.click(cell(1, "stage"))
        await page.tab.call("Input.insertText", text="Closing")
        await page.key("Enter", 13)
        assert await page.read(last) == "0.stage='Closing'"
        await page.click(cell(1, "hours"))
        await page.tab.call("Input.insertText", text="9")
        assert await page.read(on) == ["INPUT", "", "0"]
        closed.set()
        assert await shows(page, "Hut", "tbody tr:nth-child(1)")
        await page.rest()
        assert await page.read("document.querySelectorAll('tbody tr').length") == 2
        assert await page.read(last) == "0.stage='Closing'"
        assert await page.read(on) == ["DIV", "", ""]


class Taken(BaseModel):
    uploaded: list[str] = []
    refused: list[str] = []


class Papers(BaseModel):
    scans: list[mw.FileRef] = Field(default_factory=list, json_schema_extra={"max_files": 2})


# A picture of one pixel.
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)

# Files given to the nth place of the page that takes files: dropped on its
# zone, or chosen in the dialog its button opens.
GIVE = """((nth, names, dropped) => {
  const input = document.querySelectorAll("input[type=file]")[nth];
  const given = new DataTransfer();
  for (const name of names)
    given.items.add(new File([name + ", a line"], name, { type: "text/plain" }));
  if (dropped) {
    for (const kind of ["dragenter", "dragover", "drop"])
      input.nextElementSibling.dispatchEvent(
        new DragEvent(kind, { bubbles: true, cancelable: true, dataTransfer: given }),
      );
  } else {
    input.files = given.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }
})(%d, %s, %s)"""


async def test_files_past_the_most_a_place_takes_are_named() -> None:
    app = mw.App("files", state=Taken, public=None)

    def took(s: mw.Session[Taken], refs: list[mw.FileRef]) -> None:
        s.state.uploaded += [r.name for r in refs]

    def refused(s: mw.Session[Taken], said: ui.RejectedFile) -> None:
        s.state.refused.append(f"{said.name}: {said.reason}")

    async def answer(s: mw.Session[Taken], turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await reply.text("Read.")

    @app.page("/")
    def home(s: mw.Session[Taken]) -> ui.Component:
        return ui.Page(
            ui.FileUpload(
                multiple=True, max_files=2, on_upload=took, on_reject=refused, key="many"
            ),
            ui.FileUpload(on_upload=took, on_reject=refused, key="one"),
            ui.Text(", ".join(s.state.uploaded), cls="uploaded"),
            ui.Text(" | ".join(s.state.refused), cls="refused"),
            ui.Form(Papers, on_submit=lambda s, papers: None, key="papers"),
            ui.Chat(
                key="c",
                on_message=answer,
                attachments=ui.Accept(max_files=2),
                cls="h-[16rem]",
            ),
        )

    async def give(nth: int, names: list[str], *, dropped: bool = False) -> None:
        await page.read(GIVE % (nth, json.dumps(names), json.dumps(dropped)))

    many, one, form, chat = (
        "[data-node='root/many']",
        "[data-node='root/one']",
        "[data-node='root/papers']",
        "[data-node='root/c']",
    )
    async with Page(app) as page:
        # Six files dropped where two are taken: the first two are, the
        # zone names the others in one line, and the app is told of each.
        await give(0, [f"{n}.txt" for n in "abcdef"], dropped=True)
        assert await shows(page, "a.txt, b.txt", ".uploaded")
        assert await shows(page, "c.txt, d.txt, e.txt +1: no more than 2 files", many)
        told = " | ".join(f"{n}.txt: no more than 2 files" for n in "cdef")
        assert await shows(page, told, ".refused")
        # Two dropped on a zone that takes one.
        await give(1, ["g.txt", "h.txt"], dropped=True)
        assert await shows(page, "a.txt, b.txt, g.txt", ".uploaded")
        assert await shows(page, "h.txt: no more than one file", one)
        assert await shows(page, told + " | h.txt: no more than one file", ".refused")
        # A choice that fits says nothing, and takes the line away.
        await give(0, ["i.txt"])
        assert await shows(page, "g.txt, i.txt", ".uploaded")
        await page.rest()
        assert "no more than" not in await page.read(
            f"document.querySelector({json.dumps(many)}).textContent"
        )
        # A file field of a form counts the files it already holds.
        # A file it holds is listed with its size.
        await give(2, ["j.txt"])
        assert await shows(page, "j.txt13 B", form)
        await give(2, ["k.txt", "l.txt"])
        assert await shows(page, "l.txt: no more than 2 files", form)
        assert await shows(page, "j.txt13 Bk.txt13 B", form)
        # And so does the composer of a chat, for the one message.
        await give(3, ["m.txt"])
        assert await shows(page, "m.txt", chat)
        await give(3, ["n.txt", "o.txt"])
        assert await shows(page, "o.txt: no more than 2 files", chat)
        await page.rest()
        attached = "[...document.querySelectorAll(\"[data-node='root/c'] [data-slot=badge]\")]"
        assert await page.read(attached + ".map((b) => b.textContent.trim())") == [
            "m.txt",
            "n.txt",
        ]


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """The bytes of an upload are not written until this is set."""
    go = threading.Event()
    write = FileWriter.write

    def wait_and_write(self: FileWriter, chunk: bytes) -> None:
        go.wait(20)
        write(self, chunk)

    monkeypatch.setattr(FileWriter, "write", wait_and_write)
    yield go
    go.set()


async def test_a_file_that_cannot_be_read_is_named_and_the_next_goes_on(
    tmp_path: Path, held: threading.Event
) -> None:
    app = mw.App("unreadable", state=Taken, public=None, files=mw.Files(tmp_path / "files"))

    def took(s: mw.Session[Taken], refs: list[mw.FileRef]) -> None:
        s.state.uploaded += [r.name for r in refs]

    def refused(s: mw.Session[Taken], said: ui.RejectedFile) -> None:
        s.state.refused.append(f"{said.name}: {said.reason}")

    @app.page("/")
    def home(s: mw.Session[Taken]) -> ui.Component:
        return ui.Page(
            ui.FileUpload(multiple=True, on_upload=took, on_reject=refused, key="up"),
            ui.Form(Papers, on_submit=lambda s, papers: None, key="papers"),
            ui.Chat(
                key="c",
                on_message=lambda s, turn: None,
                attachments=ui.Accept(),
                cls="h-[16rem]",
            ),
            ui.Text(", ".join(s.state.uploaded), cls="uploaded"),
            ui.Text(" | ".join(s.state.refused), cls="refused"),
        )

    folder = tmp_path / "Photos"
    folder.mkdir()
    async with Page(app) as page:
        # The first of three is on its way while the second is deleted.
        for nth, where in enumerate(("up", "papers", "c")):
            files = [tmp_path / f"{where}-{n}.txt" for n in ("one", "gone", "two")]
            for file in files:
                file.write_text("words")
            await page.choose(nth, files[: 2 if where == "papers" else 3])
            busy = f"document.querySelectorAll('input[type=file]')[{nth}].disabled"
            if where == "papers":
                assert await shows(page, "papers-one.txt", "[data-node='root/papers']")
            else:
                assert await turns(page, busy)
            files[1].unlink()
        held.set()
        assert await shows(page, "up-one.txt, up-two.txt", ".uploaded")
        assert await shows(page, "up-gone.txt: the file could not be read", ".refused")
        for where in ("up", "papers", "c"):
            said = f"{where}-gone.txt: the file could not be read"
            assert await shows(page, said, f"[data-node='root/{where}']")
        assert await shows(page, "papers-one.txt5 B", "[data-node='root/papers']")
        assert await shows(page, "c-two.txt", "[data-node='root/c']")
        # A folder says what it is, and the zone takes the next file.
        await page.carry("[data-node='root/up'] button", [folder])
        assert await shows(page, "Photos: a folder cannot be uploaded", ".refused")
        after = tmp_path / "after.txt"
        after.write_text("words")
        await page.carry("[data-node='root/up'] button", [after])
        assert await shows(page, "up-two.txt, after.txt", ".uploaded")


async def test_an_upload_does_not_follow_to_another_page(
    tmp_path: Path, held: threading.Event
) -> None:
    app = mw.App("orders", state=Taken, public=None, files=mw.Files(tmp_path / "files"))
    sessions: list[mw.Session[Taken]] = []

    def took(s: mw.Session[Taken], refs: list[mw.FileRef]) -> None:
        s.state.uploaded += [f"{r.name} on {s.path}" for r in refs]

    @app.page("/")
    def home(s: mw.Session[Taken]) -> ui.Component:
        sessions.append(s)
        return ui.Page(ui.Link(label="First", href="/orders/1"))

    @app.page("/orders/{n:int}")
    def order(s: mw.Session[Taken]) -> ui.Component:
        return ui.Page(
            ui.Text(f"Order {s.params['n']} {s.query.get('tab', '')}", cls="order"),
            # In a card, which is the part that is drawn anew on another page.
            ui.Card(ui.FileUpload(multiple=True, on_upload=took, key="up"), key="card"),
            ui.Link(label="Second", href="/orders/2"),
            ui.Link(label="Tab", href=f"/orders/{s.params['n']}?tab=log"),
            ui.Text(", ".join(s.state.uploaded), cls="uploaded"),
        )

    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for file in files:
        file.write_text("words")
    zone = "[data-node='root/card/up']"
    async with Page(app) as page:
        await page.click("a", "First")
        await page.choose(0, files)
        assert await shows(page, "a.txt", zone)
        await page.click("a", "Second")
        assert await shows(page, "Order 2", ".order")
        held.set()
        # Neither the one that was on its way nor the one behind it is for
        # the second order, whose own upload is taken.
        await page.choose(0, files[1:])
        assert await shows(page, "b.txt on /orders/2", ".uploaded")
        assert await page.read("document.querySelector('.uploaded').textContent") == (
            "b.txt on /orders/2"
        )
        assert [f.name for f in sessions[-1].files.all()] == ["b.txt"]
        # On the same page with another query it goes on.
        held.clear()
        await page.choose(0, files)
        assert await shows(page, "a.txt", zone)
        await page.click("a", "Tab")
        assert await shows(page, "Order 2 log", ".order")
        held.set()
        assert await shows(page, "a.txt on /orders/2?tab=log, b.txt on", ".uploaded")


async def test_a_tab_loaded_again_on_the_way_to_a_page_knows_where_it_is(tmp_path: Path) -> None:
    app = mw.App("slow", state=Taken, public=None, files=mw.Files(tmp_path / "files"))
    asked, ready = threading.Event(), threading.Event()
    sessions: list[mw.Session[Taken]] = []

    def took(s: mw.Session[Taken], refs: list[mw.FileRef]) -> None:
        s.state.uploaded += [f"{r.name} on {s.path}" for r in refs]

    @app.page("/")
    def home(s: mw.Session[Taken]) -> ui.Component:
        sessions.append(s)
        return ui.Page(ui.Link(label="Orders", href="/orders"), ui.Text("Home", cls="name"))

    @app.page("/orders")
    def orders(s: mw.Session[Taken]) -> ui.Component:
        return ui.Page(
            ui.Text("Orders", cls="name"),
            ui.FileUpload(on_upload=took, key="up"),
            ui.Text(", ".join(s.state.uploaded), cls="uploaded"),
        )

    @orders.connect
    async def opened(s: mw.Session[Taken]) -> None:
        asked.set()
        await asyncio.to_thread(ready.wait, 20)

    file = tmp_path / "a.txt"
    file.write_text("words")
    async with Page(app) as page:
        await page.read("document.querySelector('a').click()")
        assert await asyncio.to_thread(asked.wait, 10)
        before = sessions[-1].conn
        await page.tab.call("Page.reload")
        async with asyncio.timeout(10):
            while sessions[-1].conn in (None, before):  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        ready.set()
        assert await shows(page, "Orders", ".name")
        assert await page.read("location.pathname") == "/orders"
        await page.choose(0, [file])
        assert await shows(page, "a.txt on /orders", ".uploaded")
        # The page before it is the one Back goes to.
        await page.read("history.back()")
        assert await shows(page, "Home", ".name")


async def test_a_place_that_takes_files_is_one_stop_for_the_keyboard() -> None:
    app = mw.App("stops", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.FileUpload(on_upload=lambda s, refs: None, key="up"),
            ui.Chat(
                key="c",
                on_message=lambda s, turn: None,
                attachments=ui.Accept(),
                cls="h-[16rem]",
            ),
            ui.Link(label="Last", href="/"),
        )

    async with Page(app) as page:
        stops: list[str] = []
        while "Last" not in stops and len(stops) < 10:
            await page.key("Tab", 9)
            stops.append(
                await page.read(
                    "(document.activeElement.ariaLabel || document.activeElement.placeholder"
                    " || document.activeElement.textContent).trim()"
                )
            )
        assert stops == [
            "Drop a file or click to choose",
            "Messages",
            "Type a message",
            "Attach",
            "Last",
        ]


async def test_files_dropped_on_a_chat_are_attached(tmp_path: Path, held: threading.Event) -> None:
    app = mw.App("dropped", state=Taken, public=None, files=mw.Files(tmp_path / "files"))

    async def answer(s: mw.Session[Taken], turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            s.state.uploaded += [f.name for f in turn.files]
            await reply.text("Here is the plan.")
            await reply.image(s.files.add(PIXEL, name="plan.png"))
            await reply.component(ui.FileUpload(key="more", label="One more", on_upload=more))

    def more(s: mw.Session[Taken], refs: list[mw.FileRef]) -> None:
        s.state.uploaded += [f"{r.name} for more" for r in refs]

    @app.page("/")
    def home(s: mw.Session[Taken]) -> ui.Component:
        return ui.Page(
            ui.Chat(
                key="c", on_message=answer, attachments=ui.Accept(max_files=2), cls="h-[30rem]"
            ),
            ui.Chat(
                key="own",
                on_message=answer,
                attachments=ui.Accept(paperclip=False),
                cls="h-[10rem]",
            ),
            ui.Text(", ".join(s.state.uploaded), cls="uploaded"),
            max_width="60rem",
        )

    a, b, c = (tmp_path / f"{n}.txt" for n in "abc")
    for file in (a, b, c):
        file.write_text("words")
    chat = "[data-node='root/c'] > div"
    offers = "document.querySelectorAll('[data-drop]').length"
    attached = (
        "[...document.querySelectorAll(\"[data-node='root/c'] [data-slot=badge]\")]"
        ".map((b) => b.textContent.trim())"
    )
    async with Page(app) as page:
        # Carried over the chat, the chat offers to take it, and not once it
        # is carried on.
        await page.carry(chat, [a], let_go=False)
        assert await shows(page, "Drop to attach", chat)
        await page.carry(".uploaded", [a], let_go=False)
        await page.rest()
        assert await page.read(offers) == 0
        # Let go, it goes where the paperclip puts it. While it is on its
        # way another is not taken, and the browser does not open it either.
        await page.carry(chat, [a])
        assert await page.read(offers) == 0
        await page.carry(chat, [c], let_go=False)
        assert await page.read(offers) == 0
        await page.tab.call(
            "Input.dispatchDragEvent",
            type="drop",
            x=(await page.middle(chat))[0],
            y=(await page.middle(chat))[1],
            data={"items": [], "files": [str(c)], "dragOperationsMask": 1},
        )
        held.set()
        assert await shows(page, "a.txt", "[data-node='root/c'] [data-slot=badge]")
        assert await page.read(attached) == ["a.txt"]
        # The limits are those of the paperclip.
        await page.carry(chat, [b, c])
        assert await shows(page, "c.txt: no more than 2 files", chat)
        assert await turns(page, f"{attached}.join() === 'a.txt,b.txt'")
        await page.press("Send")
        assert await shows(page, "a.txt, b.txt", ".uploaded")
        # An upload inside a message has what is dropped on it for itself.
        assert await shows(page, "One more", chat)
        await page.rest()
        zone = f"{chat} button.border-dashed"
        await page.read(f"document.querySelector({json.dumps(zone)}).scrollIntoView()")
        await page.carry(zone, [c], let_go=False)
        assert await page.read(offers) == 0
        await page.carry(zone, [c])
        assert await shows(page, "c.txt for more", ".uploaded")
        await page.rest()
        assert await page.read(attached) == []
        # Nor is a picture of the chat's own one to attach.
        picture = f"{chat} img"
        await page.read(f"document.querySelector({json.dumps(picture)}).scrollIntoView()")
        await page.read(
            "window.offered = 0; new MutationObserver(() => { offered += "
            + offers
            + "; }).observe(document.body, { childList: true, subtree: true })"
        )
        await page.drag(picture, await page.middle(f"{chat} textarea"))
        assert await page.read("window.offered") == 0 and await page.read(attached) == []
        # Without a paperclip the composer takes no files of its own.
        await page.carry("[data-node='root/own'] > div", [a], let_go=False)
        assert await page.read(offers) == 0


async def test_a_file_dropped_on_a_dialog_of_a_message_is_not_attached(tmp_path: Path) -> None:
    app = mw.App("dialog", public=None, files=mw.Files(tmp_path / "files"))

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await reply.component(ui.Dialog("Sign here.", key="d", open=True, title="Contract"))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Chat(
                key="c",
                on_message=answer,
                suggestions=["Go on"],
                attachments=ui.Accept(),
                cls="h-[30rem]",
            )
        )

    file = tmp_path / "a.txt"
    file.write_text("words")
    chat = "[data-node='root/c'] > div"
    async with Page(app) as page:
        # Before the dialog is there, the chat offers to take it.
        await page.carry(chat, [file], let_go=False)
        assert await shows(page, "Drop to attach", chat)
        await page.press("Go on")
        assert await shows(page, "Contract", "[role=dialog]")
        await page.rest()
        await page.carry("[role=dialog]", [file], let_go=False)
        assert await page.read("document.querySelectorAll('[data-drop]').length") == 0


async def test_a_reply_draws_the_apps_own_pictures_and_links_to_any_other() -> None:
    app = mw.App("pictures", public=None)
    theirs = "https://pictures.invalid/p.png?d=what+the+model+read"
    text = f"Here it is.\n\n![the chart](/public/chart.png)\n\n![a pixel]({theirs})"

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await reply.text(text)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Chat(key="c", on_message=answer, cls="h-[20rem]"),
            ui.Markdown(text, key="all"),
            ui.Markdown(text, key="own", images="own"),
            ui.Markdown(text, key="none", images="none"),
        )

    async with Page(app) as page:
        await say(page, "[data-node='root/c']", "show me")
        assert await shows(page, "Here it is.", "[data-node='root/c']")

        async def drawn(node: str) -> list[list[str]]:
            # The pictures and the links of a node, by where they point.
            within = f"[data-node='root/{node}']"
            read = (
                "(() => { const at = (q, a) => [...document.querySelectorAll("
                f"{json.dumps(within)} + ' ' + q)].map((e) => e.getAttribute(a));"
                " return [at('img', 'src'), at('a', 'href')]; })()"
            )
            for _ in range(100):
                found = await page.read(read)
                if found[0] or found[1]:
                    break
                await asyncio.sleep(0.05)
            return found

        # A reply is a model's text: the picture from another site is a link,
        # which tells that site nothing until it is pressed.
        assert await drawn("c") == [["/public/chart.png"], [theirs]]
        assert await page.read(
            f"document.querySelector('a[href={json.dumps(theirs)}]').textContent"
        ) == ("a pixel")
        # Text of the app's own draws what it is told to.
        assert await drawn("all") == [["/public/chart.png", theirs], []]
        assert await drawn("own") == [["/public/chart.png"], [theirs]]
        assert await drawn("none") == [[], ["/public/chart.png", theirs]]


async def test_a_button_is_as_wide_as_its_label_and_never_wider_than_its_place() -> None:
    app = mw.App("widths", public=None)
    long = "A label that says a good deal more than a phone has room for on one line"

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Stack(ui.Button("Save", key="alone"), key="stack"),
            ui.Card(ui.Button("Save", key="carded"), key="card"),
            ui.Button("Save", key="filled", cls="w-full"),
            ui.Button(long, key="long"),
            ui.Button("Short", key="short"),
            ui.Grid(
                ui.Stack(ui.Text("One"), ui.Text("Two"), ui.Text("Three"), key="tall"),
                ui.Button("Go", key="beside"),
                columns=2,
                key="grid",
            ),
        )

    def box(node: str) -> str:
        return (
            f"(() => {{ const r = document.querySelector(\"[data-node='root/{node}'] > *\")"
            ".getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right),"
            " Math.round(r.height)]; })()"
        )

    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=360,
            height=700,
            deviceScaleFactor=1,
            mobile=True,
        )
        await page.rest()
        stack = await page.read(box("stack"))
        # A column does not stretch a button, in a stack or in a card.
        for node in ("stack/alone", "card/carded"):
            left, right, _ = await page.read(box(node))
            assert right - left < 100, node
        # One that is asked to fill does.
        left, right, _ = await page.read(box("filled"))
        assert (left, right) == (stack[0], stack[1])
        # A label too long for the screen wraps inside the button, which
        # stays on the screen and grows taller than a button of one line.
        left, right, height = await page.read(box("long"))
        one_line = (await page.read(box("short")))[2]
        assert left >= stack[0] and right <= stack[1]
        assert height > one_line
        # Nor does a taller neighbor in a grid stretch a button.
        assert (await page.read(box("grid/tall")))[2] > one_line
        assert (await page.read(box("grid/beside")))[2] == one_line
        assert await page.read(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )


async def test_a_button_in_the_footer_of_a_dialog_fills_it_on_a_phone() -> None:
    app = mw.App("footer", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Dialog(ui.Text("Sure?"), open=True, title="Asked", footer=ui.Button("OK"), key="d")
        )

    widths = (
        "(() => { const f = document.querySelector('[data-slot=dialog-footer]');"
        " if (!f) return null; const b = f.querySelector('[data-slot=button]');"
        " const pad = parseFloat(getComputedStyle(f).paddingLeft) * 2;"
        " return [Math.round(f.getBoundingClientRect().width - pad),"
        " Math.round(b.getBoundingClientRect().width)]; })()"
    )
    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=360,
            height=700,
            deviceScaleFactor=1,
            mobile=True,
        )
        await page.rest()
        footer, button = await page.read(widths)
        assert button == footer
        # On a wide screen the footer is a row, and the button is its label's width.
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=1000,
            height=700,
            deviceScaleFactor=1,
            mobile=False,
        )
        await page.rest()
        footer, button = await page.read(widths)
        assert button < 100 < footer


async def test_the_options_of_a_question_stay_inside_it_on_a_phone() -> None:
    app = mw.App("asked", public=None)

    async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
        async with turn.reply() as reply:
            await reply.ask(
                "Which of the two should it be?",
                options={
                    "a": "The one that was loaded this morning and has not been looked at since",
                    "b": "The one that is kept by hand and corrected at the end of each month",
                    "c": "Neither",
                },
            )

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Chat(key="c", on_message=answer, cls="h-[30rem]"))

    async with Page(app) as page:
        await page.tab.call(
            "Emulation.setDeviceMetricsOverride",
            width=360,
            height=700,
            deviceScaleFactor=1,
            mobile=True,
        )
        await page.rest()
        await say(page, "[data-node='root/c']", "go")
        assert await shows(page, "Which of the two", "[data-node='root/c']")
        edges = await page.read(
            "(() => { const q = document.querySelector('[data-slot=question]');"
            " const right = (e) => Math.round(e.getBoundingClientRect().right);"
            " return [right(q), innerWidth, [...q.querySelectorAll('button')].map(right)]; })()"
        )
        question, screen, buttons = edges
        assert len(buttons) == 3
        assert question <= screen
        assert all(b <= question for b in buttons), edges


async def test_a_custom_component_is_compiled_once_for_all_of_it_on_a_page(tmp_path: Path) -> None:
    (tmp_path / "components").mkdir()
    (tmp_path / "components" / "Item.jsx").write_text(
        "export default function Item({ props }) {\n"
        '  return <div data-item="">{props.name}</div>;\n'
        "}\n"
    )
    app = mw.App("many", public=None, components=tmp_path / "components")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            *(ui.Custom("Item", props={"name": f"Row {i}"}, key=f"r{i}") for i in range(30))
        )

    # The function React draws each of them with: one compiling gives one.
    kinds = (
        "(() => { const kinds = new Set(); const all = document.querySelectorAll('[data-item]');"
        " const fiber = (e) => e[Object.keys(e).find((k) => k.startsWith('__reactFiber$'))];"
        " for (const e of all) { let f = fiber(e);"
        " while (f && !(typeof f.type === 'function' && f.type.name === 'Item')) f = f.return;"
        " kinds.add(f ? f.type : null); }"
        " return [all.length, kinds.size, kinds.has(null)]; })()"
    )
    async with Page(app) as page:
        assert await shows(page, "Row 29")
        assert await page.read(kinds) == [30, 1, False]


async def test_a_component_shows_what_is_put_in_it_or_says_that_it_takes_nothing(caplog) -> None:
    class Note(BaseModel):
        text: str = ""

    rows = [{"id": 1, "m": "a", "v": 2}]
    chart = {"rows": rows, "x": "m", "y": "v"}
    some = {"options": ["a"]}
    # What a component cannot do without, or has to be to show what it holds.
    given: dict[str, dict[str, Any]] = {
        **dict.fromkeys(("AreaChart", "BarChart", "LineChart", "PieChart"), chart),
        **dict.fromkeys(("CheckboxGroup", "Combobox", "MultiSelect"), some),
        **dict.fromkeys(("RadioGroup", "Select", "ToggleGroup"), some),
        **dict.fromkeys(("Assistant", "Dialog", "Sheet"), {"open": True}),
        "AccordionItem": {"id": "a", "title": "t"},
        "Collapsible": {"title": "t", "open": True},
        "Download": {"filename": "a.txt", "content": "a"},
        "DropdownMenu": {"trigger": ui.Button("Menu"), "items": []},
        "Empty": {"title": "t"},
        "Field": {"label": "f"},
        "FileCard": {"name": "n"},
        "Form": {"model": Note},
        "Icon": {"name": "star"},
        "Image": {"src": "/public/x.png"},
        "Kbd": {"keys": ["A"]},
        "Link": {"label": "l", "href": "/"},
        "Pdf": {"src": "/public/x.pdf"},
        "SidebarGroup": {"label": "g", "open": True},
        "Stat": {"label": "l", "value": "v"},
        "Tab": {"id": "a", "label": "a"},
        "Table": {"rows": rows},
        "Tooltip": {"content": "c"},
    }
    # These hold others of the catalog, a custom component is the app's, and
    # a way to sign in needs an app with one.
    skipped = {"Component", "Custom", "Page", "Sidebar", "Tabs", "Accordion", "SignIn"}
    kinds = {
        name: kind
        for name in ui.__all__
        if isinstance(kind := getattr(ui, name), type)
        and issubclass(kind, ui.Component)
        and name not in skipped
    }
    wraps = {
        "Tab": lambda tab: ui.Tabs(tab, value="a"),
        "AccordionItem": lambda item: ui.Accordion(item, value=["a"]),
    }
    app = mw.App("holds", public=None)

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        held = {
            name: kind(**given.get(name, {}), children=[ui.Text(f"in {name}.", key="in")], key=name)
            for name, kind in kinds.items()
        }
        group = held.pop("SidebarGroup")
        return ui.Page(
            ui.Sidebar("in Sidebar.", group),
            *(wraps.get(name, lambda c: c)(c) for name, c in held.items()),
        )

    async with Page(app) as page:
        for name, kind in kinds.items():
            if kind.takes_children:
                assert await shows(page, f"in {name}."), name
        drawn = await page.read("document.body.textContent")
        without = {name for name, kind in kinds.items() if not kind.takes_children}
        assert [name for name in without if f"in {name}." in drawn] == []
    said = [r.getMessage() for r in caplog.records if "draws nothing inside it" in r.getMessage()]
    assert len(said) == len(without) > 40
    assert any("the ui.Input at root/Input was given ui.Text(...) to hold" in s for s in said)


async def test_a_yes_or_no_question_is_an_alert_to_a_screen_reader() -> None:
    app = mw.App("alert", public=None)

    async def ask(s: mw.Session[Any], _: Any) -> None:
        await s.confirm("Archive it?", "It can be restored.")

    async def bare(s: mw.Session[Any], _: Any) -> None:
        await s.ask(ui.Dialog(ui.Text("A note"), title="Read this"))

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        return ui.Page(
            ui.Button("Archive", key="archive", on_click=ask),
            ui.Button("Drop", key="drop", confirm="Drop it?", on_click=lambda s, _: None),
            ui.Button("Note", key="note", on_click=bare),
        )

    # The role, the name and the description a screen reader has of the window.
    says = """(() => {
      const w = document.querySelector('[data-slot=dialog-content]');
      const text = (name) => document.getElementById(w.getAttribute(name))?.textContent ?? null;
      return w && [w.role, text('aria-labelledby'), text('aria-describedby')];
    })()"""

    async def comes_to(what: Any) -> Any:
        for _ in range(100):
            if (said := await page.read(says)) == what:
                break
            await asyncio.sleep(0.05)
        return said

    async with Page(app) as page:
        for button, window in (
            ("Archive", ["alertdialog", "Archive it?", "It can be restored."]),
            ("Drop", ["alertdialog", "Drop it?", None]),
            ("Note", ["dialog", "Read this", None]),
        ):
            await page.press(button)
            assert await comes_to(window) == window
            await page.key("Escape", 27)
            assert await comes_to(None) is None


async def test_a_text_that_is_turned_down_goes_back_as_the_keyboard_leaves() -> None:
    class Held(BaseModel):
        word: str = "abc"
        count: float | None = 4
        slow: str = ""
        asked: str = ""
        broken: str = "start"
        later: str = "abc"

    told: list[Any] = []
    app = mw.App("turned", state=Held, public=None)

    def word(s: mw.Session[Held], value: str) -> None:
        told.append(value)
        if value.isalpha():
            s.state.word = value

    def count(s: mw.Session[Held], value: float | None) -> None:
        told.append(value)
        if value is not None and value < 100:
            s.state.count = value

    async def slow(s: mw.Session[Held], value: str) -> None:
        await asyncio.sleep(0.4)
        s.state.slow = value

    def broken(s: mw.Session[Held], value: str) -> None:
        told.append(value)
        raise ConnectionError("the database is away")

    def later(s: mw.Session[Held], value: str) -> None:
        async def store() -> None:
            await asyncio.sleep(0.5)
            s.state.later = value
            s.refresh()

        s.spawn(store())

    @app.page("/")
    def home(s: mw.Session[Held]) -> ui.Component:
        st = s.state
        return ui.Page(
            ui.Input(value=st.word, on_change=word, debounce_ms=30, key="word"),
            ui.Textarea(value=st.word, on_change=word, debounce_ms=30, key="area"),
            ui.NumberInput(value=st.count, on_change=count, key="count"),
            ui.Input(value=st.slow, on_change=slow, debounce_ms=30, key="slow"),
            ui.Input(value=st.broken, on_change=broken, debounce_ms=30, key="broken"),
            ui.Input(value=st.later, on_change=later, debounce_ms=30, key="later"),
            # It tells nothing as it is typed in, so nothing is turned down.
            ui.Input(value=st.asked, on_submit=lambda s, v: told.append(v), key="asked"),
            ui.Text(st.word, key="holds"),
        )

    def of(key: str) -> str:
        return f"document.querySelector('[data-node=\"root/{key}\"] :is(input, textarea)')"

    async def write(key: str, text: str, over: bool = False) -> None:
        # A number field has no caret to place, and is typed over whole.
        put = "e.select()" if over else "e.setSelectionRange(e.value.length, e.value.length)"
        await page.read(f"(() => {{ const e = {of(key)}; e.focus(); {put}; }})()")
        await page.tab.call("Input.insertText", text=text)

    async def comes_to(key: str, value: str) -> str:
        for _ in range(100):
            if (now := await page.read(f"{of(key)}.value")) == value:
                break
            await asyncio.sleep(0.03)
        return now

    async def told_of(value: Any) -> None:
        for _ in range(100):
            if value in told:
                return
            await asyncio.sleep(0.03)
        raise AssertionError(f"the page was not told of {value!r}: {told}")

    leave = "document.activeElement.blur()"
    async with Page(app) as page:
        assert await shows(page, "abc")
        for key in ("word", "area"):
            told.clear()
            await write(key, "1")
            await told_of("abc1")
            await page.rest()
            # The next letter may make it right, so it stays while one is typing.
            assert await page.read(f"{of(key)}.value") == "abc1"
            await page.read(leave)
            assert await comes_to(key, "abc") == "abc"
        # What is taken stays, and the field that is left at once waits for it.
        await write("word", "d")
        await page.read(leave)
        assert await shows(page, "abcd", '[data-node="root/holds"]')
        assert await page.read(f"{of('word')}.value") == "abcd"
        await write("slow", "later")
        await page.read(leave)
        await page.rest()
        assert await page.read(f"{of('slow')}.value") == "later"
        await asyncio.sleep(0.6)
        assert await page.read(f"{of('slow')}.value") == "later"
        # A number, twice: the same one is turned down again.
        for _ in range(2):
            told.clear()
            await write("count", "500", over=True)
            await page.read(leave)
            await told_of(500)
            assert await comes_to("count", "4") == "4"
        # Turned down with Enter, changed and changed back, then left.
        told.clear()
        await write("count", "500", over=True)
        await page.key("Enter", 13)
        await told_of(500)
        await write("count", "5000", over=True)
        await write("count", "500", over=True)
        await page.read(leave)
        assert await comes_to("count", "4") == "4"
        # Without the page's word on it a text stays: the handler raised, or
        # what stores the text is still at work.
        await write("broken", " and a long paragraph")
        await told_of("start and a long paragraph")
        await page.read(leave)
        await page.rest()
        assert await page.read(f"{of('broken')}.value") == "start and a long paragraph"
        await write("later", "def")
        await page.read(leave)
        await page.rest()
        assert await page.read(f"{of('later')}.value") == "abcdef"
        await write("later", "g")
        await asyncio.sleep(1.2)
        assert await page.read(f"{of('later')}.value") == "abcdefg"
        await write("asked", "a question")
        await page.read(leave)
        await page.rest()
        assert await page.read(f"{of('asked')}.value") == "a question"


async def test_labels_and_names_reach_the_control_they_are_for() -> None:
    class Named(BaseModel):
        name: str = Field("", title="Your name")

    app = mw.App("labels", public=None)
    controls: dict[str, ui.Component] = {
        "text": ui.Input(value="a", key="text"),
        "count": ui.Input(counter=True, key="count"),
        "area": ui.Textarea(key="area"),
        "number": ui.NumberInput(key="number"),
        "select": ui.Select(options=["a"], key="select"),
        "combo": ui.Combobox(options=["a"], key="combo"),
        "several": ui.MultiSelect(options=["a"], default=["a"], key="several"),
        "day": ui.DatePicker(value="2026-12-22", key="day"),
        "color": ui.ColorPicker(value="#3b82f6", key="color"),
        "slider": ui.Slider(value=3, key="slider"),
        "radio": ui.RadioGroup(options=["a"], key="radio"),
        "boxes": ui.CheckboxGroup(options=["a"], key="boxes"),
        "toggles": ui.ToggleGroup(options=["a"], key="toggles"),
        "switch": ui.Switch(key="switch"),
    }

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        return ui.Page(
            *(
                ui.Field(c, label=f"The {n}", help="Help.", error="Wrong.", required=True, key=n)
                for n, c in controls.items()
            ),
            ui.Field(ui.Checkbox("Of its own", key="own"), label="Around", key="around"),
            ui.Field(
                ui.Row(ui.Input(placeholder="First"), ui.Input(placeholder="Last")),
                label="Both",
                key="both",
            ),
            ui.Field(
                ui.Dialog(ui.Input(placeholder="Inner", key="inner"), open=False, key="window"),
                label="Outer",
                error="Wrong.",
                key="outer",
            ),
            ui.Field(
                ui.Table(rows=[{"id": 1}], selection="rows", key="picks"), label="T", key="picked"
            ),
            ui.Form(Named, key="one"),
            ui.Form(Named, key="two"),
            ui.Table(
                rows=[{"who": "Ada", "id": 1}, {"who": "Grace", "id": 2}],
                columns=[ui.Column(key="who")],
                row_actions=[ui.MenuItem(id="x", label="X")],
                selection="rows",
                on_action=lambda s, a: None,
                key="table",
            ),
        )

    # What a screen reader has of the control in a field: its name, what
    # describes it, and whether it is wrong.
    said = """((key) => {
      const at = document.querySelector(`[data-node="root/${key}/${key}"]`);
      const el = [...at.querySelectorAll('*')].find((e) => e.hasAttribute('aria-labelledby'));
      const words = (name) => (el?.getAttribute(name) ?? '').split(' ').filter(Boolean)
        .map((id) => document.getElementById(id)?.textContent ?? '?').join(' | ');
      const wrong = el?.getAttribute('aria-invalid');
      return el && [words('aria-labelledby'), words('aria-describedby'), wrong];
    })"""
    async with Page(app) as page:
        assert await shows(page, "Grace")
        for name in controls:
            told = await page.read(f"{said}({json.dumps(name)})")
            label = {"day": " | Dec 22, 2026", "color": " | #3B82F6"}.get(name, "")
            about = "Wrong. | Help." + (" | 0" if name == "count" else "")
            assert told == [f"The {name} *{label}", about, "true"], name
        # A control that has words of its own is called by those.
        assert await page.read(
            "document.querySelector('[data-node=\"root/around/own\"] [role=checkbox]')"
            ".getAttribute('aria-labelledby') !== null"
            " && ![...document.querySelectorAll('[data-node=\"root/around/own\"] *')]"
            ".some((e) => (e.getAttribute('aria-labelledby') ?? '').includes("
            "document.querySelector('[data-node=\"root/around\"] label').id))"
        )
        # A press on the label goes to the control.
        at = "document.activeElement.closest('[data-node]').dataset.node"
        for name in ("area", "day"):
            await page.read(f"document.querySelector('[data-node=\"root/{name}\"] label').click()")
            assert await page.read(at) == f"root/{name}/{name}"
        # Past the chips, to where one types.
        await page.read("document.querySelector('[data-node=\"root/several\"] label').click()")
        assert await page.read("document.activeElement.tagName") == "INPUT"
        # The label of a switch presses it. One of several controls, of a
        # table or of a checkbox with its own words changes nothing.
        checked = "[...document.querySelectorAll('[role=switch], [role=checkbox]')]"
        checked += ".filter((e) => e.getAttribute('aria-checked') === 'true').length"
        for name, on in (("boxes", 0), ("picked", 0), ("around", 0), ("switch", 1)):
            await page.read(f"document.querySelector('[data-node=\"root/{name}\"] label').click()")
            await page.rest()
            assert await page.read(checked) == on, name
        # Two controls keep their own names, and the field is a group by its label.
        both = "[...document.querySelectorAll('[data-node=\"root/both\"] input')]"
        assert await page.read(f"{both}.some((e) => e.hasAttribute('aria-labelledby'))") is False
        group = "document.querySelector('[data-node=\"root/both\"] [role=group]')"
        named = f"document.getElementById({group}.getAttribute('aria-labelledby')).textContent"
        assert await page.read(named) == "Both"
        # Each form's label is for its own field.
        ids = await page.read("[...document.querySelectorAll('form input')].map((e) => e.id)")
        assert len(set(ids)) == 2
        for form in ("one", "two"):
            await page.read(f"document.querySelector('[data-node=\"root/{form}\"] label').click()")
            assert await page.read(at) == f"root/{form}"
        named = (
            "[...document.querySelectorAll('[data-node=\"root/table\"] tbody [aria-label]')]"
            ".map((e) => e.ariaLabel)"
        )
        assert await page.read(named) == [
            *("Select row Ada", "Actions for Ada", "Select row Grace", "Actions for Grace")
        ]


async def test_a_slider_in_a_tab_that_was_closed_shows_its_thumb_when_it_opens() -> None:
    app = mw.App("late", public=None)

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        return ui.Page(
            ui.Tabs(
                ui.Tab(ui.Text("One"), id="a", label="First"),
                ui.Tab(ui.Slider(value=30, key="slider"), id="b", label="Second"),
            ),
            ui.Sortable(
                ui.Card(ui.Text("Body"), footer=ui.Text("Foot"), key="card"),
                on_move=lambda s, move: None,
                key="list",
            ),
        )

    async with Page(app) as page:
        assert await shows(page, "Foot")
        await page.click("[role=tab]", "Second")
        thumb = "getComputedStyle(document.querySelector('[data-slot=slider-thumb]')).visibility"
        for _ in range(100):
            if await page.read(thumb) == "visible":
                break
            await asyncio.sleep(0.05)
        assert await page.read(thumb) == "visible"
        # The band of a card's footer reaches the card's edge under the grip.
        left = "document.querySelector('[data-slot=%s]').getBoundingClientRect().left"
        assert await page.read(f"{left % 'card-footer'} - {left % 'card'}") <= 1


async def test_a_theme_that_changes_reaches_all_of_an_open_tab(tmp_path) -> None:
    look = tmp_path / "theme.json"
    for name in "ab":
        (tmp_path / f"{name}.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    look.write_text(json.dumps({"logo": "/public/a.svg", "favicon": "/public/a.svg"}))
    app = mw.App("live", public=str(tmp_path))

    async def change(s: mw.Session[Any], _: Any) -> None:
        look.write_text(
            json.dumps(
                {
                    "logo": "/public/b.svg",
                    "favicon": "/public/b.svg",
                    "locale": "nl",
                    "currency": "USD",
                    "strings": {"search": "Find it", "cancel": "Leave it"},
                    "tokens": {"light": {"background": "#00ff00"}},
                }
            )
        )
        assert await app.reload_theme()

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        return ui.Page(
            ui.Logo(),
            ui.Button("Change", key="change", on_click=change),
            ui.Input(key="typed"),
            ui.Text(s.text("cancel"), key="said"),
            ui.Table(
                rows=[{"id": 1, "amount": 1234.5}],
                columns=[ui.Column(key="amount", format="currency")],
                search=True,
            ),
        )

    seen = """(() => [
      getComputedStyle(document.body).backgroundColor,
      document.querySelector('tbody td').innerText.replace(/\\s/g, ' '),
      document.querySelector('[data-node$=Table] input').placeholder,
      document.querySelector('img').getAttribute('src'),
      document.querySelector('link[rel=icon]').getAttribute('href'),
      document.querySelector('[data-node="root/said"]').textContent,
    ])()"""
    async with Page(app) as page:
        assert await shows(page, "€1,234.50")
        await page.read("document.querySelector('[data-node=\"root/typed\"] input').focus()")
        await page.tab.call("Input.insertText", text="kept")
        await page.press("Change")
        after = ["rgb(0, 255, 0)", "US$ 1.234,50", "Find it", "/public/b.svg", "/public/b.svg"]
        for _ in range(100):
            if (now := await page.read(seen)) == [*after, "Leave it"]:
                break
            await asyncio.sleep(0.05)
        assert now == [*after, "Leave it"]
        # Drawn again, and nothing that was typed is lost.
        assert (
            await page.read("document.querySelector('[data-node=\"root/typed\"] input').value")
            == "kept"
        )


async def test_a_custom_component_runs_on_a_page_that_allows_no_eval(tmp_path: Path) -> None:
    folder, public = tmp_path / "components", tmp_path / "public"
    folder.mkdir()
    public.mkdir()
    (public / "greeting.js").write_text("window.greeting = (who) => `Hello from a file, ${who}`;")
    parts = {
        "Typed": """import { useState } from "react";
            import type { ReactNode } from "react";
            import { Button } from "@/components/ui/button";
            type Given = { props: { start: number }; children?: ReactNode };
            const text = "</script><b>not a tag</b>";
            export default function Typed({ props, children }: Given) {
              const [n, setN] = useState<number>(props.start);
              return <div>
                <Button onClick={() => setN(n + 1)}>{`Count ${n}`}</Button>{text}{children}
              </div>;
            }""",
        "Evals": """export default function Evals() {
              let said = "";
              try { said = String(new Function("return 7")()); } catch (e) { said = e.name; }
              loose = said;
              return <p>eval: {loose}</p>;
            }""",
        "Loads": """import { useEffect, useState } from "react";
            export default function Loads({ props }) {
              const [ready, setReady] = useState(false);
              useEffect(() => {
                const script = document.createElement("script");
                script.src = "/public/greeting.js";
                script.onload = () => setReady(true);
                document.head.append(script);
                return () => script.remove();
              }, []);
              return <p>{ready ? window.greeting(props.who) : "Loading"}</p>;
            }""",
        "Twice": "export default function Twice() {\n  const a = 1;\n  const a = 2;\n}",
        "Half": "export default function Half() {\n  return <p>half;\n}",
        "Throws": 'export default function Throws() { throw new Error("it broke in here"); }',
        "Asks": 'import x from "left-pad";\nexport default function Asks() { return x; }',
        "Nothing": "export const Nothing = 1;",
        "Early": 'throw new Error("too early"); export default function Early() { return 1; }',
        "Kept": 'import { memo } from "react"; export default memo(() => <p>kept</p>);',
    }
    for name, code in parts.items():
        (folder / f"{name}.jsx").write_text(code, encoding="utf-8")
    app = mw.App("strict", public=str(public), components=folder, debug=True)

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        given = {"Typed": {"start": 41}, "Loads": {"who": "Ada"}}
        return ui.Page(*(ui.Custom(n, props=given.get(n, {}), key=n) for n in parts))

    async def shown(name: str) -> str:
        return await page.read(f"document.querySelector('[data-node=\"root/{name}\"]').innerText")

    async with Page(app) as page:
        policy = await page.read("fetch('/').then((r) => r.headers.get('content-security-policy'))")
        assert "'nonce-" in policy and "eval" not in policy
        assert await shows(page, "Count 41") and await shows(page, "Hello from a file, Ada")
        assert "</script><b>not a tag</b>" in await shown("Typed")
        assert await shown("Evals") == "eval: EvalError"
        # A mistake says which component it is in, and where.
        twice = await shown("Twice")
        assert "component Twice: SyntaxError" in twice and "(line 3)" in twice, twice
        half = await shown("Half")
        assert half.startswith("custom component Half: ") and "(2:" in half, half
        assert "it broke in here" in await shown("Throws")
        assert "component Asks: it imports left-pad" in await shown("Asks")
        assert "component Nothing: it has no component" in await shown("Nothing")
        assert await shown("Early") == "custom component Early: too early"
        assert await shown("Kept") == "kept"
        # Nothing of how it was run stays behind.
        assert await page.read("'__mwDefine' in window") is False
        # One that is put right while the page is open is drawn anew, and the
        # others keep what they hold.
        await page.press("Count 41")
        assert await shows(page, "Count 42")
        fixed = "export default function Twice() { return <p>once</p>; }"
        (folder / "Twice.jsx").write_text(fixed)
        os.utime(folder / "Twice.jsx", (1, 1))
        await app.check_components()
        assert await shows(page, "once") and "Count 42" in await shown("Typed")


async def test_a_row_of_controls_fits_a_phone_and_is_one_line_where_there_is_room() -> None:
    app = mw.App("rows", public=None)
    long = "Placed on Friday, four boxes, to be delivered before noon and signed for."
    chosen = ("Open", "Everyone", "This week")

    def buttons(key: str) -> ui.Row:
        names = ("Approve", "Request changes", "Assign", "Archive")
        return ui.Row(*(ui.Button(n) for n in names), gap=2, key=key)

    @app.page("/")
    def home(s: mw.Session[Any]) -> ui.Component:
        return ui.Page(
            buttons("buttons"),
            ui.Row(
                *(ui.Select(options=[n], default=n) for n in chosen),
                ui.Button("Go"),
                gap=2,
                key="fields",
            ),
            ui.Row(ui.Input(), ui.Button("Search"), gap=2, key="search"),
            ui.Row(ui.Input(cls="w-20"), ui.Input(), ui.Button("Go"), gap=2, key="sized"),
            ui.Row(ui.Text(long), ui.Button("Open"), justify="between", key="text"),
            ui.Row(ui.Text(long), buttons("actions"), key="title"),
            ui.Row(
                ui.Text(long),
                *(ui.Button(n) for n in ("Approve", "Request changes", "Assign")),
                key="loose",
            ),
            ui.Row(ui.Text(long), ui.Card(buttons("boxed")), key="box"),
        )

    # The lines of a row, each with the widths of what stands in it.
    lines = """((key) => {
      const row = document.querySelector(`[data-node$="/${key}"]`).firstElementChild;
      const out = new Map();
      for (const at of row.children) {
        const box = at.firstElementChild.getBoundingClientRect();
        const line = Math.round(box.top + box.height / 2);
        out.set(line, [...(out.get(line) ?? []), Math.round(box.width)]);
      }
      return [...out.values(), row.scrollWidth <= row.clientWidth + 1];
    })"""

    async def at(width: int) -> dict[str, Any]:
        size = {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": False}
        await page.tab.call("Emulation.setDeviceMetricsOverride", **size)
        await page.rest()
        keys = ("buttons", "fields", "search", "sized", "text", "title", "actions", "loose", "box")
        return {k: await page.read(f"{lines}({json.dumps(k)})") for k in keys}

    async with Page(app) as page:
        wide, phone = await at(1280), await at(360)
    # One line of everything, where the fields share what the button leaves.
    assert all(len(row) == 2 and row[1] for row in wide.values()), wide
    fields = wide["fields"][0]
    assert max(fields[:3]) - min(fields[:3]) <= 1 and sum(fields) > 1200
    assert 60 < wide["sized"][0][0] <= 80 and wide["sized"][0][1] > 1000
    # A text that would be left a sliver goes above the buttons beside it, each
    # as wide as it needs. One in a row with a box stays beside the box.
    assert [len(phone[k]) - 1 for k in ("title", "loose", "box")] == [2, 2, 1], phone
    assert phone["title"][0][0] > 250 and phone["loose"][0][0] > 250, phone
    assert phone["actions"][:-1] == phone["buttons"][:-1], phone
    # On a phone they go on below, and nothing runs out of the page.
    assert [len(phone[k]) - 1 for k in ("buttons", "fields")] == [2, 2], phone
    assert all(phone[k][-1] for k in ("buttons", "fields", "search", "sized", "text")), phone
    # A field and its button stay together, and a text gives way to its own.
    assert [len(phone[k]) - 1 for k in ("search", "sized", "text")] == [1, 1, 1], phone


async def test_a_row_on_a_phone_wraps_when_it_is_full_and_only_then() -> None:
    class Names(BaseModel):
        last: str = "C"
        asks: bool = False

    app = mw.App("full", state=Names, public=None)

    def longer(s: mw.Session[Names], _: Any) -> None:
        s.state.last = "C" if len(s.state.last) > 1 else "A label that takes a line"

    @app.page("/")
    def home(s: mw.Session[Names]) -> ui.Component:
        def pair(key: str, **more: Any) -> ui.Row:
            return ui.Row(ui.Button("Approve all"), ui.Button("Request changes"), key=key, **more)

        narrow = "w-72"
        few = (ui.Button("A"), ui.Button("B"))
        return ui.Page(
            # A field gives way before the row wraps, wherever it stands.
            ui.Stack(
                ui.Row(ui.Input(clearable=True, prefix_icon="search"), ui.Button("Go"), key="card"),
                ui.Row(ui.Select(options=["a"], clearable=True), ui.Button("Go"), key="select"),
                ui.Row(ui.NumberInput(value=1), ui.NumberInput(value=2), key="numbers"),
                ui.Row(ui.Checkbox(label="A label of a good many words"), ui.Badge("x"), key="box"),
                # A thing that is pulled out over the edge is not one too many.
                ui.Row(ui.Button("Back", cls="-ml-3"), ui.Input(cls="w-60"), key="pulled"),
                cls=narrow,
            ),
            # As wide as the page with its margins, and still on one line.
            ui.Row(ui.Button("Back"), ui.Button("Save"), cls="-mx-6 px-6", key="bleed"),
            ui.Stack(ui.ScrollArea(pair("scrolls")), cls="w-56"),
            # What sticks out on the left is out as well.
            ui.Stack(pair("start"), pair("end", justify="end"), cls="w-56"),
            # Said by the page, or laid out by a class of the app's.
            ui.Stack(
                pair("off", wrap=False),
                pair("strip", cls="overflow-x-auto"),
                pair("column", cls="flex-col"),
                ui.Row(ui.Input(), ui.Input(), wrap=True, key="on"),
                cls="w-56",
            ),
            # What a row in it needs counts as well when that row stays on one
            # line, by itself and in a stack, and not when it clips.
            ui.Stack(
                ui.Row(ui.Text("One"), ui.Row(*few, wrap=False), key="fits"),
                ui.Row(ui.Text("One"), pair("kept", wrap=False), key="around"),
                ui.Row(ui.Text("One"), ui.Stack(pair("deep", wrap=False)), key="deeper"),
                ui.Row(
                    ui.Text("One"),
                    pair("cut", wrap=False, cls="min-w-0 overflow-hidden"),
                    key="clips",
                ),
                cls="w-72",
            ),
            ui.Tabs(
                ui.Tab(ui.Text("One"), id="a", label="First"),
                ui.Tab(ui.Stack(pair("later"), cls="w-56"), id="b", label="Second"),
            ),
            ui.Dialog(ui.Stack(pair("asked"), cls="w-56"), open=s.state.asks, key="dialog"),
            ui.Button("Ask", on_click=lambda s, _: setattr(s.state, "asks", True)),
            ui.Text("Filler", cls="block h-[900px]"),
            ui.Stack(
                ui.Row(
                    ui.Button("Longer", on_click=longer), ui.Button(s.state.last), key="changes"
                ),
                pair("full"),
                cls="w-56",
            ),
        )

    count = """((key) => new Set([...document.querySelector(`[data-node$="/${key}"]`)
      .firstElementChild.children].map((e) => {
        const box = e.firstElementChild.getBoundingClientRect();
        return Math.round(box.top + box.height / 2);
      })).size)"""

    async def lines(key: str, become: int) -> int:
        for _ in range(100):
            if (now := await page.read(f"{count}({json.dumps(key)})")) == become:
                break
            await asyncio.sleep(0.03)
        return now

    async def widen(pixels: int) -> None:
        size = {"width": pixels, "height": 900, "deviceScaleFactor": 1, "mobile": False}
        await page.tab.call("Emulation.setDeviceMetricsOverride", **size)
        await page.rest()

    async with Page(app) as page:
        assert await shows(page, "Filler")
        # On a wide screen nothing is measured, whatever is full.
        full = "document.querySelectorAll('[data-full]').length"
        assert await page.read(full) == 0 and await lines("start", 1) == 1
        await widen(360)
        one = ("card", "select", "box", "pulled", "bleed", "scrolls", "off", "strip")
        for key in (*one, "fits", "clips", "kept", "deep"):
            assert await lines(key, 1) == 1, key
        for key in ("start", "end", "column", "on", "full", "around", "deeper"):
            assert await lines(key, 2) == 2, key
        # One that was in a closed tab when it was drawn.
        second = "[...document.querySelectorAll('[role=tab]')][1]"
        await page.read(f"{second}.scrollIntoView({{ block: 'center' }})")
        await page.click("[role=tab]", "Second")
        assert await lines("later", 2) == 2
        # A label that changes fills the row and empties it, and a page that
        # is scrolled to its end stays there while the rows are measured.
        await page.read("document.querySelector('main').scrollTo(0, 1e6)")
        await page.press("Longer")
        assert await lines("changes", 2) == 2
        await page.read("document.querySelector('main').scrollTo(0, 1e6)")
        at = await page.read("document.querySelector('main').scrollTop")
        width = "document.querySelector('[data-node$=\"/full\"]').firstElementChild.style.width"
        for size in ("220px", "221px", ""):
            await page.read(f"{width} = {json.dumps(size)}")
            await page.rest()
        assert await page.read("document.querySelector('main').scrollTop") == at > 0
        await page.press("Longer")
        assert await lines("changes", 1) == 1
        assert await page.read(
            "document.querySelector('[data-node$=\"/bleed\"]').firstElementChild.offsetWidth"
        ) == await page.read("document.querySelector('main').clientWidth")
        # In a dialog, which is drawn smaller while it opens.
        await page.press("Ask")
        assert await lines("asked", 2) == 2
        await widen(1280)
        assert await page.read(full) == 0 and await lines("start", 1) == 1


async def test_a_choice_whose_value_is_an_empty_text_is_a_choice() -> None:
    class Pick(BaseModel):
        owner: str = ""
        team: str = "a"
        topic: str = ""

    class Seen(BaseModel):
        view: str | None = "a"

    app = mw.App("choices", state=Seen, public=None)
    choices = [("", "Nobody"), ("a", "Ada")]
    sent: list[Pick] = []

    def look(s: mw.Session[Seen], view: str | None) -> None:
        s.state.view = view

    @app.page("/")
    def home(s: mw.Session[Seen]) -> ui.Component:
        return ui.Page(
            ui.Form(
                Pick,
                key="f",
                submit="Save",
                on_submit=lambda s, pick: sent.append(pick),
                overrides={
                    "/owner": {"choices": choices},
                    "/team": {"choices": choices, "widget": "toggle"},
                    # An empty text that is none of the choices is none chosen.
                    "/topic": {"choices": [("a", "Ada")]},
                },
            ),
            ui.Select(options=choices, value="", placeholder="Whose", key="chosen"),
            ui.Select(options=choices, placeholder="Whose", key="open"),
            ui.ToggleGroup(options=choices, value=s.state.view, on_change=look, key="view"),
        )

    # What each select says, and whether it says it as its placeholder.
    said = (
        "[...document.querySelectorAll('[data-slot=select-trigger]')].map((e) =>"
        " [e.querySelector('[data-slot=select-value]').textContent,"
        " e.hasAttribute('data-placeholder')])"
    )
    pressed = (
        "[...document.querySelectorAll('[data-slot=toggle-group-item]')]"
        ".map((e) => e.ariaPressed === 'true')"
    )
    async with Page(app) as page:
        assert await page.read(said) == [
            ["Nobody", False],
            ["Choose", True],
            ["Nobody", False],
            ["Whose", True],
        ]
        assert await page.read(pressed) == [False, True, False, True]
        for group in ("f", "view"):
            await page.click(f"[data-node='root/{group}'] [data-slot=toggle-group-item]", "Nobody")
        assert await turns(page, f"{pressed}.join() === 'true,false,true,false'")
        await page.press("Save")
        assert sent == [Pick(owner="", team="", topic="")]


async def test_a_text_field_that_grows_opens_as_high_as_its_rows() -> None:
    app = mw.App("areas", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            *(
                ui.Textarea(rows=rows, autosize=grows, key=f"{rows}-{grows}")
                for rows in (1, 6, 100)
                for grows in (False, True)
            ),
            ui.Textarea(rows=6, autosize=True, cls="min-h-28", key="own"),
        )

    async with Page(app) as page:
        high = "[...document.querySelectorAll('textarea')].map((e) => e.offsetHeight)"
        plain, grown = (await page.read(high))[:-1][::2], (await page.read(high))[:-1][1::2]
        assert plain == grown and plain[0] < plain[1] < plain[2] <= 0.6 * WINDOW["height"] + 1
        # A height that the app gives it goes before that.
        assert (await page.read(high))[-1] == 112
        await page.read("document.querySelectorAll('textarea')[3].focus()")
        await page.tab.call("Input.insertText", text="line\n" * 9)
        await page.rest()
        assert (await page.read(high))[3] > grown[1]


async def test_the_links_of_a_group_that_does_not_fold_stay_inside_it() -> None:
    app = mw.App("sides", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Sidebar(
                *(
                    ui.SidebarGroup(
                        ui.Link(label="Inbox", href="/", active=True, key="inbox"),
                        label=label,
                        collapsible=folds,
                        key=label,
                    )
                    for label, folds in (("Fixed", False), ("Folds", True))
                )
            )
        )

    async with Page(app) as page:
        fixed, folds = await page.read(
            "[...document.querySelectorAll('a')].filter((a) => a.textContent.includes('Inbox'))"
            ".map((a) => { const r = a.getBoundingClientRect(); return [r.left, r.right]; })"
        )
        assert fixed == folds


async def test_a_slider_has_one_thumb_and_goes_back_when_the_page_keeps_its_value() -> None:
    class Dose(BaseModel):
        amount: float = Field(3, ge=0, le=10, json_schema_extra={"widget": "slider"})

    class Levels(BaseModel):
        kept: int = 25
        taken: int = 25

    told: list[int] = []
    app = mw.App("slider", state=Levels, public=None)

    def keep(s: mw.Session[Levels], value: int) -> None:
        told.append(value)

    async def ask(s: mw.Session[Levels], value: int) -> None:
        if await s.confirm(f"Set it to {value}?"):
            s.state.kept = value

    def take(s: mw.Session[Levels], value: int) -> None:
        s.state.taken = value

    @app.page("/")
    def home(s: mw.Session[Levels]) -> ui.Component:
        return ui.Page(
            ui.Slider(value=s.state.kept, on_change=keep, key="kept"),
            ui.Slider(value=s.state.kept, on_change=ask, key="asked"),
            ui.Slider(value=s.state.taken, on_change=take, key="taken"),
            ui.Slider(value=40, key="fixed"),
            ui.Slider(default=10, key="own"),
            ui.Form(Dose, key="dose"),
        )

    def field(key: str) -> str:
        return json.dumps(f'[data-node="root/{key}"] input[type=range]')

    def thumbs(key: str) -> str:
        return f"document.querySelectorAll({field(key)}).length"

    def at(key: str) -> str:
        return f"Number(document.querySelector({field(key)}).value)"

    async def to_the_end(key: str) -> None:
        await page.read(f"document.querySelector({field(key)}).focus()")
        await page.key("End", 35)

    async def comes_to(key: str, value: int) -> bool:
        """Whether the slider comes to show the value, given a few seconds."""
        for _ in range(100):
            if await page.read(at(key)) == value:
                return True
            await asyncio.sleep(0.05)
        return False

    async with Page(app) as page:
        for key in ("kept", "asked", "taken", "fixed", "own", "dose"):
            assert await page.read(thumbs(key)) == 1, key
        # The page was told and kept what it had, which is what the slider shows.
        await to_the_end("kept")
        assert await comes_to("kept", 25)
        # It stays where it was put for as long as the page is asking.
        await to_the_end("asked")
        assert await shows(page, "Set it to 100?")
        assert await page.read(at("asked")) == 100
        await page.press("Cancel")
        assert await comes_to("asked", 25)
        await to_the_end("asked")
        await page.press("OK")
        assert await comes_to("kept", 100) and await page.read(at("asked")) == 100
        # A page that takes the value has the slider stay, and one with no
        # handler has nothing that could move it.
        await to_the_end("taken")
        assert await page.read(at("taken")) == 100
        await to_the_end("fixed")
        assert await comes_to("fixed", 40)
        # The browser's own keeps what it was given.
        await to_the_end("own")
        assert await page.read(at("own")) == 100
        # Dragged with the mouse it follows the mouse, and then the page.
        thumb = '[data-node="root/kept"] [data-slot=slider-thumb]'
        x, y = await page.middle(thumb)
        await page.drag(thumb, (x - 120, y), let_go=False)
        assert await page.read(at("kept")) < 100
        await page.let_go((x - 120, y))
        assert await comes_to("kept", 100)
        assert len(told) == 2 and told[0] == 100 and told[1] < 100


class Item(BaseModel):
    name: str = Field("", title="Name")
    receipt: mw.FileRef | None = Field(None, title="Receipt")


class Claim(BaseModel):
    items: list[Item] = Field([], title="Items")
    photos: list[mw.FileRef] = Field([], title="Photos")


async def test_a_form_waits_for_the_files_that_are_on_their_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from millwork import work

    a, b, big = (tmp_path / name for name in ("a.txt", "b.txt", "big.txt"))
    a.write_text("a")
    b.write_text("b")
    big.write_text("x" * 1_100_000)
    # A slow line: an upload is taken in once it may be.
    may = asyncio.Event()
    take = work._receive_upload

    async def slowly(*args: Any) -> None:
        await may.wait()
        await take(*args)

    monkeypatch.setattr(work, "_receive_upload", slowly)
    app = mw.App("claims", public=None)
    got: list[Claim] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                Claim,
                key="f",
                initial={"items": [{"name": n} for n in ("one", "two", "three")]},
                overrides={"/photos": {"max_size_mb": 1}},
                on_submit=lambda s, claim: got.append(claim),
            )
        )

    async def begin(nth: int, file: Path) -> None:
        may.clear()
        await page.choose(nth, [file])
        assert await turns(page, f"document.body.textContent.includes('{file.name}…')")

    async def say(what: str) -> bool:
        return await turns(page, f"document.querySelector('form').innerText.includes('{what}')")

    async with Page(app) as page:
        # A file goes with its row, wherever that is by the time it is in.
        await begin(1, b)
        await page.press("Remove", nth=0)
        may.set()
        assert await turns(page, "!document.body.textContent.includes('b.txt…')")
        await begin(0 + 2, a)
        # Its field takes no second one meanwhile, not by its label either.
        shut = "document.querySelectorAll('input[type=file]')[2].disabled"
        assert await page.read(shut) is True
        # And a submit goes with it.
        await page.press("Save")
        assert got == []
        may.set()
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.02)
        assert [(i.name, i.receipt and i.receipt.name) for i in got[0].items] == [
            ("two", "b.txt"),
            ("three", None),
        ]
        assert [p.name for p in got[0].photos] == ["a.txt"]
        # A file that is taken out stays out when the next one comes in.
        got.clear()
        await begin(2, b)
        await page.read(
            "[...document.querySelectorAll('[data-field=\"/photos\"] button')]"
            ".find((b) => b.ariaLabel === 'Remove').click()"
        )
        may.set()
        assert await turns(page, "!document.body.textContent.includes('b.txt…')")
        await page.press("Save")
        assert [p.name for p in got[0].photos] == ["b.txt"]
        # One that is refused keeps the form where it is, and can be left out.
        got.clear()
        await begin(2, big)
        await page.press("Save")
        may.set()
        assert await say("larger than 1 MB")
        await asyncio.sleep(0.2)
        assert got == []
        await page.press("Save")
        assert [p.name for p in got[0].photos] == ["b.txt"]


async def test_a_label_opens_no_picker_in_a_form_that_only_shows() -> None:
    app = mw.App("shown", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Item, read_only=True, on_submit=lambda s, item: None))

    async with Page(app) as page:
        assert await page.read("document.querySelector('input[type=file]').disabled") is True


async def test_a_group_of_choices_is_called_by_its_label() -> None:
    class Order(BaseModel):
        size: Literal["S", "M"] = Field("S", json_schema_extra={"widget": "radio"})
        extras: list[Literal["x", "y"]] = Field([])
        look: Literal["p", "q"] = Field("p", json_schema_extra={"widget": "toggle"})
        level: int = Field(3, ge=0, le=10, json_schema_extra={"widget": "slider"})

    app = mw.App("groups", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Order, on_submit=lambda s, order: None))

    async with Page(app) as page:
        await page.tab.call("Accessibility.enable")
        nodes = (await page.tab.call("Accessibility.getFullAXTree"))["nodes"]
    said = {(n["role"]["value"], n["name"]["value"]) for n in nodes if "name" in n and "role" in n}
    groups = {("radiogroup", "Size"), ("group", "Extras"), ("group", "Look"), ("slider", "Level")}
    assert groups <= said


async def test_a_link_in_a_table_opens_a_page_of_the_app_where_it_is() -> None:
    from starlette.responses import PlainTextResponse

    app = mw.App("links", public=None)
    rows = [{"id": 1, "here": "/other", "file": "/files/1", "there": "https://nowhere.invalid/x"}]
    link = [ui.Column(key=key, format="link") for key in ("here", "file", "there")]

    async def file(request: Any) -> PlainTextResponse:
        return PlainTextResponse("one")

    # What a route serves is shown beside the app and not in its place.
    app.route("/files/{n}", file)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Table(rows=rows, columns=link))

    @app.page("/other")
    def other(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("The other page"))

    async with Page(app) as page:
        targets = "[...document.querySelectorAll('td a')].map((a) => a.target)"
        assert await page.read(targets) == ["", "_blank", "_blank"]
        await page.read("window.same = true")
        await page.click("td a", "/other")
        assert await turns(page, "document.body.textContent.includes('The other page')")
        assert await page.read("window.same") is True


async def test_an_id_of_64_bits_is_shown_and_handed_back_as_it_is() -> None:
    # Next to each other, which a browser's own numbers cannot tell apart.
    ids = [10**18 + n for n in range(3)]
    app = mw.App("ids", public=None)
    pressed: list[Any] = []
    chosen: list[Any] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Table(
                rows=[{"id": i, "name": f"row {n}"} for n, i in enumerate(ids)],
                selection="rows",
                selected=[ids[2]],
                on_select=lambda s, keys: chosen.append(keys),
                on_row_click=lambda s, key: pressed.append(key),
            )
        )

    async with Page(app) as page:
        shown = "[...document.querySelectorAll('tbody tr')].map((r) => r.children[1].textContent)"
        assert await page.read(shown) == [str(i) for i in ids]
        ticks = "[...document.querySelectorAll('tbody [role=checkbox]')]"
        assert await page.read(f"{ticks}.map((c) => c.ariaChecked)") == ["false", "false", "true"]
        await page.click("td", "row 1")
        await page.read(f"void {ticks}[0].click()")
        await page.rest()
    assert pressed == [ids[1]]
    assert chosen and sorted(chosen[-1]) == [ids[0], ids[2]]


async def test_the_bar_of_work_that_is_done_is_full() -> None:
    app = mw.App("bar", public=None)
    tasks: list[mw.Task[Any]] = []

    async def early() -> None:
        mw.progress().set(0.6, "Row 60, and the rest was empty")

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        if not tasks:
            tasks.append(s.task(early, label="Read"))
        return ui.Page(ui.Progress(task=tasks[0]))

    async with Page(app) as page:
        now = "document.querySelector('[role=progressbar]').ariaValueNow"
        assert await turns(page, f"{now} === '100'")


# A connection that is slow to bring what the server says, by so much.
SLOWLY = """(() => {
  const Real = window.WebSocket;
  window.WebSocket = class extends Real {
    set onmessage(f) {
      super.onmessage = (e) => setTimeout(() => f(e), %d);
    }
  };
})()"""


async def test_a_press_on_the_page_that_is_left_is_not_one_on_the_next() -> None:
    app = mw.App("orders", public=None)
    done: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Link(label="First", href="/orders/1"))

    @app.page("/orders/{n}")
    def order(s: mw.Session) -> ui.Component:
        n = int(s.params["n"])
        return ui.Page(
            ui.Text(f"Order {n}", key="title"),
            ui.Link(label="Next", href=f"/orders/{n + 1}"),
            ui.Button("Delete", on_click=lambda s, _: done.append(f"deleted {n}")),
            ui.Input(key="note", on_change=lambda s, text: done.append(f"{n}: {text}")),
            header=ui.Header(ui.Button("Help", on_click=lambda s, _: done.append("help"))),
        )

    async def follow_and(press: str) -> None:
        """Press something while the page that was asked for is on its way."""
        done.clear()
        await page.go("/orders/1")
        await page.read("[...document.querySelectorAll('a')].at(-1).click()")
        await asyncio.sleep(0.25)
        assert await page.read("document.querySelector('[data-node$=\"/title\"]').textContent") == (
            "Order 1"
        )
        await page.press(press)
        assert await turns(page, "document.body.textContent.includes('Order 2')")
        await asyncio.sleep(0.3)

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=SLOWLY % 600)
        await follow_and("Delete")
        assert done == []
        # What stands around every page is the same on this one.
        await follow_and("Help")
        assert done == ["help"]
        # What was typed is of the page it was typed on, said a moment later.
        done.clear()
        await page.go("/orders/1")
        await page.read("document.querySelector('input').focus()")
        await page.tab.call("Input.insertText", text="call back")
        await page.read("[...document.querySelectorAll('a')].at(-1).click()")
        assert await turns(page, "document.body.textContent.includes('Order 2')")
        assert done == ["1: call back"]
        assert await page.read("document.querySelector('input').value") == ""


async def test_a_form_that_is_drawn_again_keeps_what_is_filled_in() -> None:
    class Note(BaseModel):
        text: str = ""

    class Longer(Note):
        extra: str = "more"

    class Another(BaseModel):
        text: str = "b"
        extra: str = "less"

    app = mw.App("again", public=None)
    changed = mw.Signal()
    now: dict[str, Any] = {"model": Note, "help": "", "initial": {"text": "a"}}
    saved: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                now["model"],
                initial=now["initial"],
                labels={"/text": {"help": now["help"]}},
                on_submit=lambda s, note: saved.append(note.text),
            )
        )

    home.connect(lambda s: s.follow(changed))
    values = "[...document.querySelectorAll('form input')].map((i) => i.value).join()"

    async with Page(app) as page:
        await page.type("/text", "bc")
        await page.press("Save")
        assert saved == ["abc"]
        # Nothing about what it opens with is new, and the draft is saved.
        now["help"] = "Saved once."
        changed.fire()
        assert await turns(page, "document.body.textContent.includes('Saved once.')")
        assert await page.read(values) == "abc"
        # A field that is new comes with its own start.
        now["model"] = Longer
        changed.fire()
        assert await turns(page, f"{values} === 'abc,more'")
        # One of the same name that starts as something else is another field.
        now["model"] = Another
        changed.fire()
        assert await turns(page, f"{values} === 'a,less'")
        # And another start is what a form with nothing unsaved in it takes.
        now["initial"] = {"text": "new"}
        changed.fire()
        assert await turns(page, f"{values} === 'new,less'")


async def test_a_file_that_is_refused_as_it_is_sent_leaves_its_field_free(tmp_path: Path) -> None:
    class Slip(BaseModel):
        paper: mw.FileRef | None = None

    big = tmp_path / "big.txt"
    big.write_text("x" * 1_400_000)
    app = mw.App("slip", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        small = {"/paper": {"max_size_mb": 1}}
        return ui.Page(ui.Form(Slip, overrides=small, on_submit=lambda s, slip: None))

    async with Page(app) as page:
        # The refusal comes in between two pieces of the file.
        await page.read(
            "(() => { const real = Blob.prototype.arrayBuffer; Blob.prototype.arrayBuffer ="
            " async function () { const b = await real.call(this);"
            " await new Promise((r) => setTimeout(r, 150)); return b; }; })()"
        )
        await page.choose(0, [big])
        assert await turns(page, "document.body.textContent.includes('larger than 1 MB')")
        await asyncio.sleep(0.5)
        assert "big.txt…" not in await page.read("document.body.textContent")
        assert await page.read("document.querySelector('input[type=file]').disabled") is False


async def test_a_form_that_was_saved_as_the_connection_went_is_saved_once() -> None:
    from fuzzing import LINE

    class Order(BaseModel):
        item: str = "tea"

    app = mw.App("once", public=None)
    saved: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Form(Order, on_submit=lambda s, order: saved.append(order.item)))

    async with Page(app) as page:
        await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
        await page.go("/")
        # What is sent now is on its way for longer than the line is there.
        save = "document.querySelector('form button[type=submit]')"
        await page.read(f"void (line.up = 2000, {save}.click())")
        await asyncio.sleep(0.1)
        await page.read("void [...line.open].forEach((s) => s.drop())")
        await asyncio.sleep(0.1)
        assert await page.read(f"{save}.disabled") is True
        await page.read(f"void (line.up = 0, {save}.click())")
        for _ in range(200):
            if saved:
                break
            await asyncio.sleep(0.02)
        assert await turns(page, f"{save}.disabled === false")
        await asyncio.sleep(0.3)
        assert saved == ["tea"]


async def test_what_is_typed_while_the_page_is_asked_for_again_is_kept() -> None:
    app = mw.App("search", public=None)
    kept: list[str] = []

    @app.page("/")
    def items(s: mw.Session) -> ui.Component:
        q = s.query.get("q", "")
        return ui.Page(
            ui.Input(key="q", value=q, on_change=lambda s, text: s.navigate(f"/?q={text}")),
            ui.Text(f"Results for {q}", key="results"),
            ui.Link(label="All", href="/?view=all"),
            ui.Input(key="note", on_change=lambda s, text: kept.append(text)),
        )

    @items.connect
    async def look_up(s: mw.Session) -> None:
        await asyncio.sleep(0.4)

    def field(key: str) -> str:
        return f"document.querySelector('[data-node$=\"/{key}\"] input')"

    async with Page(app) as page:
        # Each letter goes to the page with another query, which takes longer
        # to come than the next letter.
        await page.read(f"{field('q')}.focus()")
        for letter in "abcd":
            await page.tab.call("Input.insertText", text=letter)
            await asyncio.sleep(0.3)
        assert await turns(page, "document.body.textContent.includes('Results for abcd')")
        assert await page.read(f"{field('q')}.value") == "abcd"

        await page.read("document.querySelector('a').click()")
        await asyncio.sleep(0.05)
        await page.read(f"{field('note')}.focus()")
        await page.tab.call("Input.insertText", text="call back")
        for _ in range(200):
            if kept:
                break
            await asyncio.sleep(0.02)
        assert kept == ["call back"]
        assert await page.read(f"{field('note')}.value") == "call back"


async def test_a_field_that_is_only_passed_through_says_nothing() -> None:
    app = mw.App("through", public=None)
    said: list[tuple[str, Any]] = []
    changed = mw.Signal()
    held: dict[str, Any] = {"number": 5}

    def told(name: str) -> Any:
        return lambda s, value: said.append((name, value))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Input(value="a", on_change=told("text"), key="text"),
            ui.Textarea(value="a", on_change=told("area"), key="area"),
            ui.NumberInput(value=held["number"], on_change=told("number"), key="number"),
            ui.NumberInput(default=5, on_change=told("own"), key="own"),
            ui.ColorPicker(value="#112233", on_change=told("color"), key="color"),
            ui.Combobox(options=["a", "b"], value="a", on_change=told("combo"), key="combo"),
        )

    home.connect(lambda s: s.follow(changed))

    def field(key: str) -> str:
        node = f"document.querySelector('[data-node$=\"/{key}\"]')"
        return f"{node}.querySelector('input, textarea, button')"

    async with Page(app) as page:
        for key in ("text", "area", "number", "own", "color", "combo"):
            await page.read(f"{field(key)}.focus()")
            await asyncio.sleep(0.05)
            await page.read("document.activeElement.blur()")
        await asyncio.sleep(0.5)
        assert said == []
        # What was typed is said on leaving. A number that someone else puts
        # there meanwhile does not take its place.
        await page.read(f"{field('number')}.select()")
        await page.tab.call("Input.insertText", text="7")
        await page.read("document.activeElement.blur()")
        for _ in range(100):
            if said:
                break
            await asyncio.sleep(0.02)
        assert said == [("number", 7)]
        # The page did not take it.
        assert await turns(page, f"{field('number')}.value === '5'")
        await page.read(f"{field('number')}.select()")
        await page.tab.call("Input.insertText", text="8")
        held["number"] = 20
        changed.fire()
        await page.rest()
        assert await page.read(f"{field('number')}.value") == "8"
        await page.read("document.activeElement.blur()")
        assert await turns(page, "true")
        await page.rest()
        assert said == [("number", 7), ("number", 8)]
        # And a number of someone else's shows where nothing was typed.
        await page.read(f"{field('number')}.focus()")
        held["number"] = 30
        changed.fire()
        assert await turns(page, f"{field('number')}.value === '30'")
        await page.read("document.activeElement.blur()")
        await page.rest()
        assert len(said) == 2


async def test_a_form_can_be_filled_in_and_sent_while_it_is_being_saved() -> None:
    class Search(BaseModel):
        q: str = ""
        where: str = ""

    app = mw.App("saving", public=None)
    kept: dict[str, str] = {"q": "", "where": ""}
    sent: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def store(s: mw.Session, search: Search) -> None:
            await asyncio.sleep(0.4)
            sent.append(search.q)
            kept.update(search.model_dump())
            s.navigate(f"/?q={search.q}")

        return ui.Page(ui.Form(Search, initial=dict(kept), on_submit=store))

    @home.connect
    async def look_up(s: mw.Session) -> None:
        await asyncio.sleep(0.4 if s.query else 0)

    values = "[...document.querySelectorAll('form input')].map((i) => i.value).join()"
    free = "document.querySelector('form button[type=submit]').disabled === false"

    async with Page(app) as page:
        await page.type("/q", "red")
        await page.read("document.querySelector('form').requestSubmit()")
        # Typed while the first field is on its way to be kept, which comes
        # back as what the form opens with.
        await page.type("/where", "attic")
        assert await turns(page, free)
        assert await page.read(values) == "red,attic"
        # Sent again while the page is asked for with what was kept.
        await page.type("/q", "der")
        await page.read("document.querySelector('form').requestSubmit()")
        for _ in range(200):
            if len(sent) == 2:
                break
            await asyncio.sleep(0.02)
        assert await turns(page, free)
        assert sent == ["red", "redder"]
        assert kept == {"q": "redder", "where": "attic"}
        assert await page.read(values) == "redder,attic"


async def test_a_new_record_that_is_saved_twice_is_one_record() -> None:
    class Part(BaseModel):
        name: str
        count: int = 1

    class Item(BaseModel):
        id: int | None = Field(None, json_schema_extra={"hidden": True})
        name: str = ""
        note: str = ""
        parts: list[Part] = []

    app = mw.App("items", public=None)
    stored: dict[int, Item] = {}
    now: list[Item] = [Item(parts=[Part(name="bolt")])]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def store(s: mw.Session, item: Item) -> None:
            await asyncio.sleep(0.5)
            if item.id is None:
                item.id = len(stored) + 7
            stored[item.id] = item
            now[0] = item

        return ui.Page(ui.Form(Item, initial=now[0], on_submit=store))

    free = "document.querySelector('form button[type=submit]').disabled === false"

    async with Page(app) as page:
        await page.type("/name", "gate")
        await page.read("document.querySelector('form').requestSubmit()")
        # Filled in further while the record is being made.
        await page.type("/note", "oak")
        await page.type("/parts/0/name", "s")
        assert await turns(page, free)
        assert [i.model_dump() for i in stored.values()] == [
            {"id": 7, "name": "gate", "note": "", "parts": [{"name": "bolt", "count": 1}]}
        ]
        await page.read("document.querySelector('form').requestSubmit()")
        for _ in range(200):
            if stored[7].note:
                break
            await asyncio.sleep(0.02)
        assert [i.model_dump() for i in stored.values()] == [
            {"id": 7, "name": "gate", "note": "oak", "parts": [{"name": "bolts", "count": 1}]}
        ]

"""Tables, charts and lists in a real browser: that what is shown, sorted,
found and typed over is what the rows hold."""

import asyncio
from decimal import Decimal
from typing import Any

import pytest
from browser import Page, needs_a_browser, turns

import millwork as mw
from millwork import ui
from millwork.theme import Theme

pytestmark = needs_a_browser

CELLS = "[...document.querySelectorAll('tbody tr')].map((r) => r.children[0].innerText)"


async def open_cell(page: Page, column: str, text: str) -> str:
    """Open the cell that says a text, and give what its field holds."""
    await page.click(f"[data-col={column}]", text)
    if not await turns(page, "!!document.activeElement?.matches('td input')", 0.5):
        await page.key("Enter", 13)
        assert await turns(page, "!!document.activeElement?.matches('td input')")
    return str(await page.read("document.activeElement.value"))


async def test_a_column_of_decimals_is_one_of_numbers() -> None:
    app = mw.App("ledger", public=None, components=None, theme=Theme(locale="nl"))
    said: list[Any] = []
    rows = [
        {"id": n, "sum": Decimal(a), "rate": Decimal(b)}
        for n, (a, b) in enumerate([("3.00", "0.25"), ("-5.00", "0.5"), ("-10.50", "0.07")])
    ]
    plain = [{"id": r["id"], "sum": r["sum"]} for r in rows]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Table(
                rows=rows,
                columns=[
                    ui.Column(key="sum", format="number", editable=True),
                    ui.Column(key="rate", format="percent", editable=True),
                ],
                search=True,
                filters=True,
                on_edit=lambda s, e: said.append((e.column, e.value)),
            ),
            ui.Table(rows=plain, columns=["sum"], key="plain"),
        )

    async with Page(app) as page:
        for table in ("table", '[data-node$="/plain"] table'):
            await page.click(f"{table} thead button")
        shown = await page.read(CELLS)
        assert shown == ["-10,5", "-5", "3", "-10.50", "-5.00", "3.00"]
        # The field holds the number the way it is typed.
        assert await open_cell(page, "sum", "-10,5") == "-10,5"
        await page.key("Escape", 27)
        assert await open_cell(page, "rate", "25%") == "25"
        await page.read("document.activeElement.select()")
        await page.tab.call("Input.insertText", text="26")
        await page.key("Enter", 13)
        await page.rest()
        assert said == [("rate", 0.26)]
        # A search finds what is shown, and a percent is filtered as it reads.
        first = "document.querySelectorAll('table')[0]"
        await page.read("document.querySelector('input[placeholder=Search]').focus()")
        await page.tab.call("Input.insertText", text="10,5")
        assert await turns(page, f"{first}.querySelectorAll('tbody tr').length === 1")
        await page.read("document.activeElement.select()")
        await page.key("Backspace", 8)
        await page.read(f"[...{first}.querySelectorAll('thead input')].at(-2).focus()")
        await page.tab.call("Input.insertText", text="40")
        assert await turns(page, f"{first}.querySelectorAll('tbody tr').length === 1")


async def test_a_filter_in_use_stays_the_filter_it_is() -> None:
    app = mw.App("people", public=None, components=None)
    names = ["Ada", "Bo", "Cy"]
    states = ["open", "done", "done", "new", "new"]
    changed = mw.Signal()

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        rows = [{"id": n, "name": name} for n, name in enumerate(names)]
        jobs = [{"id": n, "state": state} for n, state in enumerate(states)]
        return ui.Page(
            ui.Table(rows=rows, columns=["name"], filters=True),
            ui.Table(rows=jobs, columns=["state"], filters=True, key="jobs"),
        )

    home.connect(lambda s: s.follow(changed))
    async with Page(app) as page:
        await page.read("document.querySelector('thead input').focus()")
        await page.tab.call("Input.insertText", text="Ad")
        first = "[...document.querySelector('tbody').rows].map((r) => r.innerText).join()"
        assert await turns(page, f"{first} === 'Ada'")
        names.append("Ada")
        changed.fire()
        assert await turns(page, f"{first} === 'Ada,Ada'")
        assert await page.read("document.activeElement.value") == "Ad"
        # And what was chosen stays there to read when the last row has gone.
        chosen = "document.querySelector('thead select')"
        await page.read(
            f"(() => {{ const s = {chosen}; s.value = 'open';"
            " s.dispatchEvent(new Event('change', { bubbles: true })); })()"
        )
        states[0] = "done"
        changed.fire()
        assert await turns(page, "document.body.innerText.includes('No rows')")
        assert await page.read(f"{chosen}.value") == "open"


@pytest.mark.parametrize("chart", [ui.LineChart, ui.AreaChart])
async def test_a_line_that_is_flat_but_for_its_rounding_is_drawn(chart: Any) -> None:
    app = mw.App("flat", public=None, components=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        rows = [{"day": "Mon", "rate": 0.3}, {"day": "Tue", "rate": 0.1 + 0.2}]
        gaps = [
            {"day": day, "site": "ab"[n % 2], "level": n + 1}
            for n, day in enumerate(["Mon", "Tue", "Wed", "Thu"])
        ]
        return ui.Page(
            chart(rows, x="day", y="rate", key="flat"),
            chart(gaps, x="day", y="level", by="site", emphasis="c", key="gaps"),
        )

    async with Page(app) as page:
        drawn = "document.querySelectorAll('[data-node$=\"/{}\"] {}').length"
        assert await turns(page, drawn.format("flat", "[class*=curve]") + " > 0")
        # A reading with nothing on either side is a dot.
        assert await turns(page, drawn.format("gaps", "circle.recharts-dot") + " === 4")


async def test_a_row_is_not_moved_to_where_it_cannot_be_seen() -> None:
    app = mw.App("lists", public=None, components=None)
    moves: list[str] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def row_of(name: str) -> ui.Component:
            return ui.Sortable(
                ui.Card(ui.Text(name), key=name),
                group="g",
                on_move=lambda s, move: moves.append(move.target),
                key=f"list-{name}",
            )

        return ui.Page(
            row_of("a"),
            ui.Tabs(
                ui.Tab(ui.Text("open"), id="one", label="One"),
                ui.Tab(row_of("b"), id="two", label="Two"),
            ),
            row_of("c"),
        )

    async with Page(app) as page:
        await page.read("document.querySelector('[data-sortable-grip]').focus()")
        await page.key("ArrowDown", 40, alt=True)
        for _ in range(100):
            if moves:
                break
            await asyncio.sleep(0.02)
        assert moves == ["list-c"]

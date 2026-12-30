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


async def test_typing_in_a_row_stays_with_that_row() -> None:
    app = mw.App("rows", public=None, components=None)
    changed = mw.Signal()
    rows = [{"id": n, "amount": 100.0 * n} for n in range(1, 5)]
    got: list[tuple[Any, Any]] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Table(
                rows=rows,
                columns=["id", ui.Column(key="amount", format="number", editable=True)],
                page_size=2,
                on_edit=lambda s, edit: got.append((edit.key, edit.value)),
            )
        )

    home.connect(lambda s: s.follow(changed))
    cell = "document.querySelectorAll('tbody [data-cell]')[{}]"
    async with Page(app) as page:
        # Another row comes before it, and it goes on to the next page.
        await page.read(f"void {cell.format(1)}.focus()")
        await page.key("F2", 113)
        await page.tab.call("Input.insertText", text="9")
        rows.insert(0, {"id": 0, "amount": 0.0})
        changed.fire()
        assert await turns(page, "document.body.innerText.includes('2 / 3')")
        await page.tab.call("Input.insertText", text="8.5")
        await page.key("Enter", 13)
        await page.rest()
        assert got == [(2, 98.5)]
        # The row itself goes.
        got.clear()
        await page.read(f"void {cell.format(0)}.focus()")
        await page.key("F2", 113)
        await page.tab.call("Input.insertText", text="7")
        del rows[2]
        changed.fire()
        assert await turns(page, "document.body.innerText.includes('is no longer here')")
        for key in "85":
            await page.tab.call("Input.dispatchKeyEvent", type="keyDown", key=key, text=key)
        await page.key("Enter", 13)
        await page.rest()
        assert got == []


async def test_a_row_is_dragged_from_within_a_marked_text() -> None:
    app = mw.App("marked", public=None, components=None)
    moves: list[tuple[Any, int]] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        rows = [ui.Card(ui.Text(f"Card {k}"), key=k) for k in "abc"]
        return ui.Page(
            ui.Sortable(*rows, key="list", on_move=lambda s, m: moves.append((m.key, m.to)))
        )

    async with Page(app) as page:

        async def pull(start: tuple[float, float], end: tuple[float, float]) -> None:
            mouse = "Input.dispatchMouseEvent"
            press = {"button": "left", "clickCount": 1}
            await page.tab.call(mouse, type="mousePressed", x=start[0], y=start[1], **press)
            for n in range(1, 9):
                x, y = (a + (b - a) * n / 8 for a, b in zip(start, end, strict=True))
                await page.tab.call(mouse, type="mouseMoved", x=x, y=y, button="left", buttons=1)
                await asyncio.sleep(0.02)
            await page.tab.call(mouse, type="mouseReleased", x=end[0], y=end[1], **press)
            await page.rest()

        row = "[data-sortable-row$='/{}']"
        grips = [await page.middle(f"{row.format(k)} [data-sortable-grip]") for k in "abc"]
        words = await page.read(
            "(() => { const r = [...document.querySelectorAll('[data-sortable-row] *')]"
            ".findLast((e) => e.textContent === 'Card a').getBoundingClientRect();"
            " return [r.x + 2, r.y + r.height / 2]; })()"
        )
        await pull((words[0], words[1]), (words[0] + 30, grips[2][1]))
        assert "Card b" in await page.read("getSelection().toString()")
        await pull(grips[1], (grips[1][0], grips[2][1] + 10))
        assert moves == [("b", 2)]


async def test_a_chart_fits_the_sheet_it_is_printed_on() -> None:
    app = mw.App("print", public=None, components=None)
    rows = [{"month": n, "kwh": n} for n in range(12)]
    charts = [chart(rows, x="month", y="kwh") for chart in (ui.BarChart, ui.LineChart)]
    pie = ui.PieChart(rows[1:4], x="month", y="kwh")
    app.page("/")(lambda s: ui.Page(*charts, pie))
    box = """(() => {
      const at = (e) => e.getBoundingClientRect();
      return [...document.querySelectorAll('.recharts-responsive-container')].map((c) => {
        const drawing = at(c.querySelector('.recharts-wrapper > .recharts-surface'));
        const fits = drawing.right <= at(c).right + 1 && drawing.bottom <= at(c).bottom + 1;
        return [drawing.width > 100 && drawing.height > 100, fits];
      });
    })()"""
    async with Page(app) as page:
        assert await turns(page, "document.querySelectorAll('.recharts-surface').length >= 3")
        await page.tab.call("Emulation.setEmulatedMedia", media="print")
        # It is still drawn for a window that is wider than the sheet, since
        # no script is told of the sheet.
        await page.read(
            "for (const e of document.querySelectorAll('.recharts-wrapper, .recharts-surface'))"
            " { e.style.width = '3000px'; e.setAttribute('width', 3000); }"
        )
        assert await page.read(box) == [[True, True]] * 3


async def test_a_new_row_is_filled_in_while_it_is_stored() -> None:
    app = mw.App("new", public=None, components=None)
    rows: list[dict[str, Any]] = [{"id": 1, "name": "Tea", "price": 2.0}, {"id": "a"}]
    changed = mw.Signal()
    got: list[Any] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        async def store(s: mw.Session, edit: ui.CellEdit) -> None:
            await asyncio.sleep(0.3)
            got.append((edit.key, edit.column, edit.value))
            row = next(r for r in rows if r["id"] == edit.key)
            row[edit.column] = edit.value
            if edit.key == "a":
                row["id"] = 2
                rows.append({"id": "b"})
            changed.fire()

        name = ui.Column(key="name", editable=True)
        price = ui.Column(key="price", format="number", editable=True)
        return ui.Page(ui.Table(rows=rows, columns=[name, price], on_edit=store))

    home.connect(lambda s: s.follow(changed))

    async def keys(text: str) -> None:
        for key in text:
            await page.tab.call("Input.dispatchKeyEvent", type="keyDown", key=key, text=key)
            await asyncio.sleep(0.12)

    cell = "document.querySelectorAll('tbody [data-cell]')[{}]"
    async with Page(app) as page:
        await page.read(f"void {cell.format(2)}.focus()")
        await keys("Jam")
        await page.key("Tab", 9)
        await keys("1250")
        await page.key("Enter", 13)
        for _ in range(100):
            if len(got) == 2:
                break
            await asyncio.sleep(0.02)
        assert got == [("a", "name", "Jam"), (2, "price", 1250)]
        # Someone else takes the row away as the keyboard is on it, and what
        # is typed for it goes to no other row.
        await page.rest()
        got.clear()
        await page.read(f"void {cell.format(1)}.focus()")
        del rows[0]
        changed.fire()
        assert await turns(page, "!document.body.innerText.includes('Tea')")
        await keys("1234567")
        await page.key("Enter", 13)
        assert await turns(page, "document.body.innerText.includes('is no longer here')")
        await page.rest()
        assert got == []


async def test_a_filter_takes_a_number_below_zero() -> None:
    app = mw.App("minus", public=None, components=None)
    rows = [{"id": n, "balance": b} for n, b in enumerate([-20, -5, 0, 12.5])]
    columns = [ui.Column(key="balance", format="number")]
    app.page("/")(lambda s: ui.Page(ui.Table(rows=rows, columns=columns, filters=True)))
    async with Page(app) as page:
        await page.read("void document.querySelectorAll('thead input')[1].focus()")
        for key in "-5":
            await page.tab.call("Input.insertText", text=key)
        assert await page.read("document.querySelectorAll('thead input')[1].value") == "-5"
        assert await turns(page, f"{CELLS}.join() === '-20,-5'")

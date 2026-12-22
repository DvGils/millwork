from typing import Any

import pytest
from pydantic import BaseModel

import millwork as mw
from millwork import ui
from millwork.nodes import build


class Q(BaseModel):
    id: int
    name: str
    type: str


def test_table_wire_shape() -> None:
    rows = [Q(id=1, name="q1", type="radiogroup"), Q(id=2, name="q2", type="unknown")]
    t = ui.Table(
        rows=rows,
        columns=["name", ui.Column(key="type", header="Type", format="badge")],
        tones=lambda q: "destructive" if q.type == "unknown" else None,
        selection="row",
        selected=[2],
        on_select=lambda s, keys: None,
    )
    node = build(t).nodes["root"]
    assert "tones" not in node.props and "rows" in node.props
    assert node.props["keys"] == [1, 2]
    assert node.props["columns"][1] == {
        "key": "type",
        "header": "Type",
        "group": None,
        "width": None,
        "align": "left",
        "format": "badge",
        "sortable": True,
        "filterable": True,
        "editable": False,
        "hidden": False,
        "wrap": False,
        "lines": None,
    }
    assert node.props["tone_rows"] == [None, "destructive"]
    assert node.props["selected"] == [2] and node.props["on_select"] is True


def test_a_model_row_is_what_the_model_dumps_and_other_rows_are_refused() -> None:
    import dataclasses
    import datetime as dt
    import types

    from pydantic import ConfigDict, Field

    class Sale(BaseModel):
        id: int
        when: dt.date
        amount: float = Field(alias="total")

    class ByAlias(Sale):
        model_config = ConfigDict(serialize_by_alias=True)

    @dataclasses.dataclass
    class Point:
        id: int
        when: dt.date

    sale = Sale(id=1, when=dt.date(2026, 1, 2), total=9.5)
    rows = [
        sale,
        {"id": 2, 7: dt.date(2026, 1, 3)},
        types.MappingProxyType({"id": 3, "when": dt.date(2026, 1, 4)}),
        Point(id=4, when=dt.date(2026, 1, 5)),
    ]
    props = build(ui.Table(rows=rows)).nodes["root"].props
    assert props["rows"] == [
        sale.model_dump(mode="json"),
        {"id": 2, "7": "2026-01-03"},
        {"id": 3, "when": "2026-01-04"},
        {"id": 4, "when": "2026-01-05"},
    ]
    assert props["keys"] == [1, 2, 3, 4]
    assert props["tone_rows"] == [] and props["tone_cells"] == []
    # A table of models alone is their dumps, under the names each model dumps by.
    aliased = ByAlias(id=5, when=dt.date(2026, 1, 6), total=1.0)
    props = build(ui.Table(rows=[sale, aliased])).nodes["root"].props
    assert props["rows"] == [sale.model_dump(mode="json"), aliased.model_dump(mode="json")]
    assert "amount" in props["rows"][0] and "total" in props["rows"][1]
    for bad in ([1, 2], object()):
        with pytest.raises(TypeError, match="a table row is a mapping, a model or a dataclass"):
            build(ui.Table(rows=[bad]))


async def test_a_changed_row_is_the_only_row_sent(tmp_path) -> None:
    from millwork.protocol import Patch
    from millwork.testing import TestApp

    class Rows(BaseModel):
        rows: list[dict] = [{"id": i, "n": i} for i in range(500)]

    app = mw.App("t", state=Rows, public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session[Rows]) -> ui.Component:
        return ui.Page(
            ui.Table(
                rows=s.state.rows,
                tones={"n": lambda row, v: "warning" if v < 0 else None},
                key="t",
            ),
            ui.Button("change", key="change", on_click=change),
            ui.Button("add", key="add", on_click=add),
        )

    def change(s: mw.Session[Rows], _: object) -> None:
        s.state.rows[7]["n"] = -1

    def add(s: mw.Session[Rows], _: object) -> None:
        s.state.rows.insert(0, {"id": 500, "n": 0})

    async with TestApp(app).open("/") as page:

        async def ops_of(button: str) -> dict[str, list]:
            await page.click(button)
            patch = page.messages[-1]
            assert isinstance(patch, Patch)
            return {op.prop: op.edits for op in patch.ops}  # type: ignore[union-attr]

        # One row and its tone, where the whole table and every tone used to go.
        assert await ops_of("change") == {
            "rows": [(7, 1, [{"id": 7, "n": -1}])],
            "tone_cells": [(7, 1, [{"n": "warning"}])],
        }
        # A row put in front moves the rest along: its key and its tone go with it.
        # The tone list grows by one empty place, wherever among the empty ones.
        assert await ops_of("add") == {
            "rows": [(0, 0, [{"id": 500, "n": 0}])],
            "keys": [(0, 0, [500])],
            "tone_cells": [(7, 0, [None])],
        }
        props = page.find("t").props
        assert props["rows"][8] == {"id": 7, "n": -1} and props["tone_cells"][8] == {"n": "warning"}


def test_table_cell_tones_and_default_columns() -> None:
    t = ui.Table(
        rows=[{"id": "a", "n": 3}, {"id": "b", "n": -1}],
        tones={"n": lambda row, v: "warning" if v < 0 else None},
    )
    props = build(t).nodes["root"].props
    assert [c["key"] for c in props["columns"]] == ["id", "n"]
    # A column is headed by its key as written until it is given a header:
    # the names in data the app does not own are not the app's to change.
    headed = build(ui.Table(rows=[], columns=["first_name", ui.Column(key="n", header="Count")]))
    assert [c["header"] for c in headed.nodes["root"].props["columns"]] == [None, "Count"]
    assert props["tone_cells"] == [None, {"n": "warning"}]


def test_a_tone_that_is_no_tone_is_refused() -> None:
    rows = [{"id": 1, "kind": "new"}]
    # The two arguments the wrong way round give the row for a tone.
    swapped = ui.Table(rows=rows, tones={"kind": lambda value, row: row})
    with pytest.raises(ValueError, match="the tone of a cell of 'kind' is one of"):
        build(swapped)
    with pytest.raises(ValueError, match="the tone of a row is one of .* returned 'green'"):
        build(ui.Table(rows=rows, tones=lambda row: "green"))
    assert build(ui.Table(rows=rows, tones=lambda row: "")).nodes["root"].props["tone_rows"] == [
        None
    ]


def test_rows_of_any_shape_become_json() -> None:
    import datetime as dt
    import enum
    import json
    from decimal import Decimal

    class Kind(enum.Enum):
        A = "a"

    rows = [
        {"id": 1, "when": dt.date(2026, 1, 2), "amount": Decimal("1.50"), "kind": Kind.A},
        Q(id=2, name="q", type="t"),
    ]
    props = build(ui.Table(rows=rows, default_sort=[("id", "desc")])).nodes["root"].props
    json.dumps(props)
    assert props["rows"][0] == {"id": 1, "when": "2026-01-02", "amount": "1.50", "kind": "a"}
    # Columns follow the first row.
    assert [c["key"] for c in props["columns"]] == ["id", "when", "amount", "kind"]
    assert props["keys"] == [1, 2]
    assert props["default_sort"] == [["id", "desc"]]
    assert build(ui.Table()).nodes["root"].props["columns"] == []
    # Keys come from ``row_key``; without that column every row keys by its index.
    props = build(ui.Table(rows=[Q(id=9, name="a", type="t")], row_key="name")).nodes["root"].props
    assert props["keys"] == ["a"]
    assert build(ui.Table(rows=[{"n": 1}, {"n": 2}])).nodes["root"].props["keys"] == [0, 1]
    assert (
        build(ui.Table(columns=[{"key": "n", "format": "number"}]))
        .nodes["root"]
        .props["columns"][0]["format"]
        == "number"
    )
    with pytest.raises(TypeError):
        ui.Table(columns=[1])
    with pytest.raises(TypeError):
        build(ui.Table(rows=[("a", 1)]))
    with pytest.raises(ValueError):
        ui.Column(key="k", format="emoji")
    # A tone function sees a missing column as None and may answer nothing.
    props = (
        build(
            ui.Table(
                rows=[{"id": 1}, {"id": 2, "n": 5}],
                tones={"n": lambda row, v: "muted" if v is None else None},
            )
        )
        .nodes["root"]
        .props
    )
    assert props["tone_cells"] == [{"n": "muted"}, None] and props["tone_rows"] == []


def test_row_keys_that_do_not_tell_rows_apart() -> None:
    rows = [{"id": 1, "name": "a"}, {"id": 1, "name": "b"}, {"id": None, "name": "c"}]

    def keys(*rows: dict[str, Any], **props: Any) -> Any:
        return build(ui.Table(rows=list(rows), **props)).nodes["root"].props["keys"]

    # A table that only shows its rows goes by their position, as it does
    # without the key column: a query's result need not have a key at all.
    assert keys(*rows) == [0, 1, 2]
    assert keys(rows[0], rows[2]) == [0, 1]
    assert keys(rows[0], {"name": "no id at all"}) == [0, 1]
    assert keys(rows[0], {"id": 2}) == [1, 2]
    # One that names its rows by key could not tell such rows apart: ticking
    # one would tick both, and a highlight would land on another row.
    uses: list[dict[str, Any]] = [
        {"selection": "rows"},
        {"selection": "row"},
        {"on_row_click": lambda s, key: None},
        {"row_actions": [ui.MenuItem(id="open", label="Open")]},
        {"selected": [1]},
    ]
    for use in uses:
        with pytest.raises(ValueError, match="rows 0 and 1 share the 'id' 1; a table that"):
            keys(rows[0], rows[1], **use)
        with pytest.raises(ValueError, match="row 1 has no 'id'"):
            keys(rows[0], rows[2], **use)
        with pytest.raises(ValueError, match="row 1 has no 'id'"):
            keys(rows[0], {"name": "no id at all"}, **use)
        assert keys(rows[0], {"id": 2}, **use) == [1, 2]
        assert keys(**use) == []

    def told_apart(a: Any, b: Any) -> bool:
        try:
            keys({"id": a}, {"id": b}, selection="rows")
        except ValueError:
            return False
        return True

    # Keys are compared as the tab holds them once they have crossed the wire.
    assert told_apart(1, True) and told_apart(1, "1") and told_apart("a", "A")
    assert told_apart({"a": 1, "b": 2}, {"b": 2, "a": 1}) and told_apart([1], "[1.0]")
    assert not told_apart(1, 1.0) and not told_apart([1], [1.0]) and not told_apart(0, -0.0)
    # A number that is none arrives as nothing, and two whole numbers past
    # what a browser's number holds arrive as one.
    assert not told_apart(1, float("nan")) and not told_apart(float("nan"), float("nan"))
    big = 1234567890123456789
    assert told_apart(2**53 - 1, 2**53 - 2) and not told_apart(big, big + 1)
    with pytest.raises(ValueError, match=f"share the 'id' {big} and {big + 1}, which are one"):
        keys({"id": big}, {"id": big + 1}, selection="rows")
    # The words name the column and leave the value as it is.
    with pytest.raises(ValueError, match="rows 0 and 1 share the 'KEY' 'KEY-17'"):
        keys({"KEY": "KEY-17"}, {"KEY": "KEY-17"}, selection="rows", row_key="KEY")


async def test_table_events_reach_handlers_as_sent(tmp_path) -> None:
    from typing import Any

    from millwork.testing import TestApp

    seen: list[Any] = []
    app = mw.App("tb", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Table(
                rows=[{"id": "a"}, {"id": "b"}],
                key="t",
                selection="rows",
                row_actions=[
                    ui.MenuItem(id="open", label="Open"),
                    ui.MenuItem(id="rm", label="Remove", destructive=True, confirm="Remove?"),
                ],
                on_select=lambda s, keys: seen.append(("select", keys)),
                on_row_click=lambda s, key: seen.append(("row", key)),
                on_action=lambda s, p: seen.append(("action", p)),
                on_sort=lambda s, p: seen.append(("sort", p)),
                on_filter=lambda s, p: seen.append(("filter", p)),
            )
        )

    async with TestApp(app).open("/") as page:
        t = page.find("t")
        # A key is the tab's claim. One that names no row is left out, as a
        # tab still holds a row that the table has no more.
        await page.event(t, "select", ["b", "zzz"])
        await page.event(t, "row_click", "a")
        await page.action(t, "open", "a")
        await page.event(t, "sort", [["id", "asc"]])
        await page.event(t, "filter", {"columns": {"id": "a"}, "search": ""})
        # An action with a confirm asks first; cancelling keeps it from the handler.
        await page.action(t, "rm", "b")
        assert page.find(ui.Dialog).props["title"] == "Remove?"
        await page.answer(False)
        assert seen == [
            ("select", ["b"]),
            ("row", "a"),
            ("action", ui.RowAction(action="open", key="a")),
            ("sort", [ui.ColumnSort(column="id", direction="asc")]),
            ("filter", ui.TableFilter(columns={"id": "a"}, search="")),
        ]
        await page.action(t, "rm", "b")
        await page.answer(True)
        assert seen[-1] == ("action", ui.RowAction("rm", "b"))


def test_a_column_is_cut_to_whole_lines_and_a_table_fills_or_has_a_height() -> None:
    table = ui.Table(rows=[], columns=[ui.Column(key="text", lines=2)], fill=True)
    node = build(table).nodes["root"]
    assert node.props["columns"][0]["lines"] == 2 and node.props["fill"] is True
    with pytest.raises(ValueError, match="greater than or equal to 1"):
        ui.Column(key="text", lines=0)
    with pytest.raises(ValueError, match="a height or fills"):
        ui.Table(rows=[], fill=True, height=300)


async def test_columns_of_one_group_share_a_heading_and_the_outline_names_it() -> None:
    from millwork.testing import TestApp

    table = ui.Table(
        rows=[{"region": "North", "q3": 1, "q4": 2, "q1": 3}],
        columns=[
            "region",
            ui.Column(key="q3", header="Q3", group="2023"),
            ui.Column(key="q4", header="Q4", group="2023"),
            ui.Column(key="q1", header="Q3", group="2024"),
        ],
        default_sort=[("q1", "asc")],
        key="sales",
    )
    sent = table.wire_extra()["columns"]
    assert [c["group"] for c in sent] == [None, "2023", "2023", "2024"]
    # A group of nothing but spaces is no group.
    assert ui.Column(key="a", group="  ").group is None
    assert ui.Column(key="a", group=" 2023 ").group == "2023"

    app = mw.App("sales", public=None)
    app.page("/")(lambda s: ui.Page(table))

    def find(entry: dict[str, Any], name: str) -> dict[str, Any]:
        if entry.get("key") == name:
            return entry
        for child in entry.get("children", []):
            if found := find(child, name):
                return found
        return {}

    async with TestApp(app).open("/") as page:
        said = find(page.outline(), "sales")
        # Two columns may have one header under different groups, and are
        # told apart by the group.
        assert said["columns"] == ["region", "2023 / Q3", "2023 / Q4", "2024 / Q3"]
        assert said["state"] == ['shown sorted by "2024 / Q3" asc']


class Setlist(BaseModel):
    songs: list[dict[str, Any]] = [
        {"id": "a", "title": "Opening theme"},
        {"id": "b", "title": "Slow one"},
        {"id": "c", "title": "Encore"},
    ]
    moves: list[tuple[Any, int]] = []


async def test_a_row_that_is_dragged_reaches_the_handler_as_a_key_and_a_place() -> None:
    from millwork.testing import TestApp

    app = mw.App("setlist", state=Setlist, public=None)

    def move(s: mw.Session[Setlist], moved: ui.RowMove) -> None:
        songs = s.state.songs
        s.state.moves.append((moved.key, moved.to))
        at = next(i for i, song in enumerate(songs) if song["id"] == moved.key)
        songs.insert(moved.to, songs.pop(at))

    @app.page("/")
    def home(s: mw.Session[Setlist]) -> ui.Component:
        return ui.Page(ui.Table(rows=s.state.songs, on_move=move, key="songs"))

    async with TestApp(app).open("/") as page:
        await page.move_row("songs", "a", 2)
        assert [song["id"] for song in page.state.songs] == ["b", "c", "a"]
        assert page.state.moves == [("a", 2)]
        assert "rows can be dragged into another order" in page.outline(as_text=True)
        # What is no row of the table, or no place in it, is not sent on.
        for key, to in (("z", 0), ("a", 3), ("a", -1), ("a", "1"), ("a", True), (None, 0)):
            with pytest.raises(LookupError):
                await page.move_row("songs", key, to)
        with pytest.raises(LookupError):
            await page.event("songs", "move", ["a", 0])
        assert page.state.moves == [("a", 2)]


def test_a_table_whose_rows_are_dragged_shows_them_in_their_own_order() -> None:
    def move(s: Any, moved: ui.RowMove) -> None:
        return None

    rows = [{"id": i, "name": f"n{i}"} for i in range(3)]
    for other in (
        {"filters": True},
        {"search": True},
        {"page_size": 10},
        {"default_sort": [("name", "asc")]},
        {"on_sort": move},
        {"on_filter": move},
    ):
        with pytest.raises(ValueError, match=f"on_move does not go with {next(iter(other))}"):
            ui.Table(rows=rows, on_move=move, **other)
    # Each row has a key, the keys tell the rows apart, and there are no
    # more rows than a table draws all of.
    with pytest.raises(ValueError, match="names each row by its 'id'"):
        build(ui.Table(rows=[{"name": "a"}, {"name": "b"}], on_move=move))
    with pytest.raises(ValueError, match="rows 0 and 1 share the 'id' 1"):
        build(ui.Table(rows=[{"id": 1}, {"id": 1}], on_move=move))
    with pytest.raises(ValueError, match="at most 200 rows, and this one has 201"):
        build(ui.Table(rows=[{"id": i} for i in range(201)], on_move=move))
    node = build(ui.Table(rows=[{"id": i} for i in range(200)], on_move=move)).nodes["root"]
    assert node.props["on_move"] is True and len(node.props["keys"]) == 200
    # An empty table can be one whose rows will be dragged.
    build(ui.Table(rows=[], on_move=move))


class Route(BaseModel):
    stages: list[dict[str, Any]] = [
        {"id": 1, "stage": "Ford", "hours": 2.5, "climb": 300, "shade": 0.1, "open": True},
        {"id": 2, "stage": "Saddle", "hours": 3.0, "climb": 420, "shade": 0.2, "open": False},
    ]
    edits: list[tuple[Any, str, Any]] = []


ROUTE = [
    ui.Column(key="stage", editable=True),
    ui.Column(key="hours", format="number", editable=True),
    ui.Column(key="climb", format="integer", editable=True),
    ui.Column(key="shade", format="percent", editable=True),
    ui.Column(key="open", format="bool", editable=True),
    ui.Column(key="id"),
    ui.Column(key="note", editable=True, hidden=True),
]


async def test_a_cell_that_is_typed_over_reaches_the_handler_in_its_columns_type() -> None:
    from millwork.testing import TestApp

    app = mw.App("route", state=Route, public=None)

    def edit(s: mw.Session[Route], typed: ui.CellEdit) -> None:
        s.state.edits.append((typed.key, typed.column, typed.value))
        row = next(r for r in s.state.stages if r["id"] == typed.key)
        row[typed.column] = typed.value

    @app.page("/")
    def home(s: mw.Session[Route]) -> ui.Component:
        return ui.Page(ui.Table(rows=s.state.stages, columns=ROUTE, on_edit=edit, key="route"))

    async with TestApp(app).open("/") as page:
        await page.edit("route", 1, "stage", "Ford to the pass")
        await page.edit("route", 2, "hours", 4)
        await page.edit("route", 2, "climb", 500.0)
        await page.edit("route", 1, "shade", 0.4)
        await page.edit("route", 2, "open", True)
        await page.edit("route", 1, "hours", None)
        took = page.state.edits
        assert took == [
            (1, "stage", "Ford to the pass"),
            (2, "hours", 4.0),
            (2, "climb", 500),
            (1, "shade", 0.4),
            (2, "open", True),
            (1, "hours", None),
        ]
        # A number is a float and a whole number an int, whichever came.
        assert [type(value) for _, _, value in took[1:3]] == [float, int]
        assert page.state.stages[0]["stage"] == "Ford to the pass"
        said = page.outline(as_text=True)
        assert 'cells of "stage", "hours", "climb", "shade", "open" can be typed over' in said
        # What is no cell that is typed over, or no value of its column, is
        # not sent on.
        refused: list[tuple[Any, Any, Any]] = [
            (9, "stage", "x"),
            (1, "id", 5),
            (1, "note", "hidden"),
            (1, "nowhere", "x"),
            (1, "stage", 5),
            (1, "stage", None),
            (1, "stage", "x" * 10_001),
            (1, "hours", "3"),
            (1, "hours", True),
            (1, "hours", float("inf")),
            (1, "hours", float("nan")),
            (1, "hours", 10**400),
            (1, "climb", 10**400),
            (1, "climb", 2.5),
            (1, "open", 1),
            (1, "open", None),
        ]
        for key, column, value in refused:
            with pytest.raises(LookupError):
                await page.edit("route", key, column, value)
        with pytest.raises(LookupError):
            await page.event("route", "edit", [1, "stage", "x"])
        assert len(page.state.edits) == 6


def test_a_table_whose_cells_are_typed_over_says_who_to_tell_and_is_not_pressed() -> None:
    def edit(s: Any, typed: ui.CellEdit) -> None:
        return None

    rows = [{"id": 1, "name": "a", "since": "2024-01-01"}]
    typed = [ui.Column(key="name", editable=True)]
    # A column that is editable in a table that tells nobody is shown as
    # any other, which is how a page lets only some people type.
    assert build(ui.Table(rows=rows, columns=typed)).nodes["root"].props.get("on_edit") is None
    for columns in (["name"], None, [ui.Column(key="name", editable=True, hidden=True)]):
        with pytest.raises(ValueError, match="a column that is editable and shown, and none is"):
            ui.Table(rows=rows, columns=columns, on_edit=edit)
    with pytest.raises(ValueError, match="on_edit does not go with on_row_click"):
        ui.Table(rows=rows, columns=typed, on_edit=edit, on_row_click=edit)
    with pytest.raises(ValueError, match='on_edit does not go with selection="row"'):
        ui.Table(rows=rows, columns=typed, on_edit=edit, selection="row")
    # A text, a number or a yes or no, and no date, badge, link or code.
    for format in ("date", "datetime", "badge", "link", "code"):
        with pytest.raises(ValueError, match=f"'since' is {format}"):
            ui.Column(key="since", format=format, editable=True)
    # Its cell is one line.
    for more in ({"wrap": True}, {"lines": 2}):
        with pytest.raises(ValueError, match="a cell that is typed over is one line"):
            ui.Column(key="name", editable=True, **more)
    assert ui.Column(key="name", editable=True, lines=1).lines == 1
    with pytest.raises(ValueError, match="cells are typed over names each row by its 'id'"):
        build(ui.Table(rows=[{"name": "a"}], columns=typed, on_edit=edit))
    # It goes with rows that are selected by a checkbox, and with rows that are dragged.
    table = ui.Table(rows=rows, columns=typed, on_edit=edit, on_move=edit, selection="rows")
    node = build(table).nodes["root"]
    assert node.props["on_edit"] is True and node.props["columns"][0]["editable"] is True

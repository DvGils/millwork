from typing import Any, ClassVar

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from millwork import ui
from millwork.nodes import Component, Text, apply, build, diff
from millwork.protocol import AddOp, RemoveOp, SetOp, SpliceOp, UnsetOp


class Box(Component):
    type: ClassVar[str] = "Box"
    label: str | None = None
    on_click: Any = None
    footer: Component | None = None


def test_what_is_put_in_a_component_that_draws_no_children_is_noted() -> None:
    class Chip(ui.Badge):
        type: ClassVar[str] = "Chip"

    tree = build(
        ui.Stack(
            ui.Input("Name", key="a"),
            ui.Input(None, [], key="b"),
            ui.Input(ui.Icon("star"), key="c"),
            # One an app draws itself may show what it holds.
            Chip("x", children=[ui.Text("y")], key="d"),
            ui.Badge("x", children=["y"], key="e"),
        )
    )
    assert tree.undrawn == {
        "root/a": ("ui.Input", "'Name'"),
        "root/c": ("ui.Input", "ui.Icon(...)"),
        "root/e": ("ui.Badge", "'y'"),
    }


def test_a_label_comes_first_where_it_is_the_whole_of_a_component() -> None:
    for kind in (ui.Checkbox, ui.Switch, ui.Spinner, ui.Separator):
        assert kind("Agree") == kind(label="Agree")
        assert kind().label is None and "label" not in kind().model_fields_set
        with pytest.raises(TypeError):
            kind("Agree", "and more")


def test_build_assigns_positional_and_keyed_ids() -> None:
    tree = build(Box(Text("a"), None, Text("b"), Box(key="k")))
    assert tree.nodes["root"].children == ["root/0:Text", "root/2:Text", "root/k"]
    assert tree.nodes["root/2:Text"].props["content"] == "b"


def test_handlers_leave_the_wire_as_true() -> None:
    called: list[Any] = []
    tree = build(Box(on_click=lambda s, p: called.append(p)))
    assert tree.nodes["root"].props["on_click"] is True
    assert tree.handler("root", "click") is not None


def test_slot_props_become_nodes() -> None:
    tree = build(Box(footer=Box(label="f")))
    assert tree.nodes["root"].props["footer"] == {"$node": "root/@footer"}
    assert tree.nodes["root/@footer"].props["label"] == "f"


def test_diff_orders_adds_before_removes_and_detects_type_change() -> None:
    before = build(Box(Text("a")))
    after = build(Box(Box(key="x")))
    ops = diff(before, after)
    assert isinstance(ops[0], AddOp)
    assert any(isinstance(o, RemoveOp) and o.id == "root/0:Text" for o in ops)
    assert apply(before.nodes, ops) == after.nodes


labels = st.one_of(st.none(), st.text(max_size=5))


@st.composite
def components(draw: Any, depth: int = 0) -> Component:
    children: list[Any] = []
    if depth < 3:
        n = draw(st.integers(0, 3))
        for _ in range(n):
            kind = draw(st.sampled_from(["text", "box", "none"]))
            if kind == "text":
                children.append(Text(draw(st.text(max_size=4))))
            elif kind == "box":
                children.append(draw(components(depth + 1)))
            else:
                children.append(None)
    return Box(*children, label=draw(labels), hidden=draw(st.booleans()))


@settings(max_examples=200, deadline=None)
@given(components(), components())
def test_patch_reproduces_the_new_tree(a: Component, b: Component) -> None:
    before, after = build(a), build(b)
    assert apply(before.nodes, diff(before, after)) == after.nodes


def test_list_children_are_flattened() -> None:
    tree = build(Box([Text("a"), None, [Text("b")]], Text("c")))
    assert tree.nodes["root"].children == ["root/0:Text", "root/2:Text", "root/3:Text"]


def test_custom_component_names_its_type_and_binds_events() -> None:
    from millwork import ui

    tree = build(
        ui.Page(
            ui.Custom("Hello", key="h", props={"who": "Ada"}, events={"wave": lambda s, p: None})
        )
    )
    node = tree.nodes["root/h"]
    assert node.type == "Hello" and node.props["who"] == "Ada" and node.props["on_wave"] is True
    assert "name" not in node.props and "props" not in node.props
    assert tree.handler("root/h", "wave") is not None


class Rich(Component):
    """A component with every kind of prop the diff has to carry."""

    type: ClassVar[str] = "Rich"
    label: str | None = None
    count: int = 0
    tags: list[str] = []
    meta: dict[str, Any] | None = None
    footer: Component | None = None
    items: list[Component] = []
    on_click: Any = None


keys = st.sampled_from([None, "a", "b", "c"])
leaves = st.one_of(
    st.builds(Text, st.text(max_size=3), key=keys),
    st.builds(Box, label=labels, key=keys),
)


@st.composite
def rich(draw: Any, depth: int = 0) -> Component:
    children: list[Any] = []
    used: set[str] = set()
    n = draw(st.integers(0, 3))
    for _ in range(n):
        kind = draw(st.sampled_from(["leaf", "rich", "none"]))
        if kind == "none":
            children.append(None)
            continue
        child = draw(rich(depth + 1)) if kind == "rich" and depth < 2 else draw(leaves)
        if child.key in used:
            child = child.model_copy(update={"key": None})
        if child.key:
            used.add(child.key)
        children.append(child)
    items = draw(st.lists(leaves, max_size=2, unique_by=lambda c: c.key or id(c)))
    # Optional props are sometimes left unset, so the diff also covers props that
    # are absent on the wire rather than null.
    optional: dict[str, Any] = {
        "label": labels,
        "meta": st.one_of(st.none(), st.fixed_dictionaries({"k": st.integers(0, 1)})),
        "footer": st.one_of(st.none(), leaves),
        "on_click": st.one_of(st.none(), st.just(lambda s, p: None)),
        "hidden": st.booleans(),
    }
    props = {name: draw(strategy) for name, strategy in optional.items() if draw(st.booleans())}
    return Rich(
        *children,
        key=draw(keys),
        count=draw(st.integers(0, 2)),
        tags=draw(st.lists(st.sampled_from(["x", "y"]), max_size=2)),
        items=items,
        **props,
    )


@settings(max_examples=300, deadline=None)
@given(rich(), rich())
def test_patch_carries_every_prop_kind_and_keeps_the_table_consistent(
    a: Component, b: Component
) -> None:
    from millwork.protocol import AddOp as Add
    from millwork.protocol import ChildrenOp, Patch, RemoveOp, SetOp, UnsetOp

    before, after = build(a), build(b)
    ops = diff(before, after)
    assert apply(before.nodes, ops) == after.nodes
    assert diff(after, after) == []
    # New nodes are added before any update refers to them; a node whose type
    # changed is removed before its replacement is added; plain removes come last.
    first_update = next(
        (i for i, op in enumerate(ops) if isinstance(op, SetOp | UnsetOp | ChildrenOp)), len(ops)
    )
    replaced = {op.id for op in ops if isinstance(op, RemoveOp)} & {
        op.node.id for op in ops if isinstance(op, Add)
    }
    for i, op in enumerate(ops):
        if isinstance(op, Add) and op.node.id not in replaced:
            assert i < first_update
        if isinstance(op, Add) and op.node.id in replaced:
            assert isinstance(ops[i - 1], RemoveOp) and ops[i - 1].id == op.node.id
        if isinstance(op, RemoveOp) and op.id not in replaced:
            assert all(isinstance(later, RemoveOp) for later in ops[i:])
    # ``build`` keeps its own table consistent, and the patch is plain JSON.
    for node in after.nodes.values():
        for child in node.children:
            assert child in after.nodes
        for value in node.props.values():
            if isinstance(value, dict) and "$node" in value:
                assert value["$node"] in after.nodes
    text = Patch(ops=ops).model_dump_json()
    assert Patch.model_validate_json(text).ops == ops
    # A handler never reaches the wire, and ``hidden`` only appears when set.
    for node in after.nodes.values():
        assert node.props.get("on_click") in (None, True)
        assert node.props.get("hidden") in (None, True)


def test_duplicate_keys_in_a_list_prop_are_refused() -> None:
    import pytest

    build(Rich(items=[Text("a", key="a"), Text("b", key="b"), Text("c")]))
    with pytest.raises(ValueError, match="duplicate key 'a' in items"):
        build(Rich(items=[Text("a", key="a"), Text("b", key="a")]))


def test_a_handler_must_take_session_and_payload() -> None:
    import pytest

    def fine(s: Any, payload: Any) -> None: ...
    def loose(*args: Any) -> None: ...
    def one(s: Any) -> None: ...

    build(Box(on_click=fine))
    build(Box(on_click=loose))
    build(Box(on_click=lambda s, v=None: None))
    with pytest.raises(
        TypeError, match=r"on_click takes a handler of \(session, payload\); one\(s"
    ):
        build(Box(on_click=one))
    with pytest.raises(TypeError, match="does not take 2 positional arguments"):
        build(Box(on_click=lambda: None))


def test_text_refuses_a_variant_tone_or_alignment_it_does_not_have() -> None:
    import pytest

    Text("fine", variant="subheading", tone="success", align="right")
    for props in ({"variant": "h2"}, {"tone": "quiet"}, {"align": "end"}):
        with pytest.raises(ValueError):
            Text("nope", **props)


class Listing(Component):
    type: ClassVar[str] = "Listing"
    items: list[Any] = []


def list_patch(old: list[Any], new: list[Any]) -> list[Any]:
    """The ops for one list prop going from ``old`` to ``new``, checked to give ``new``."""
    before, after = build(Listing(items=old)), build(Listing(items=new))
    ops = diff(before, after)
    assert apply(before.nodes, ops) == after.nodes
    return ops


def test_a_long_list_is_patched_by_what_changed() -> None:
    rows = [{"id": i, "n": i} for i in range(100)]
    new = {"id": 100, "n": 0}

    (op,) = list_patch(rows, [*rows, new])
    assert isinstance(op, SpliceOp) and op.prop == "items" and op.edits == [(100, 0, [new])]
    (op,) = list_patch(rows, [new, *rows])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 0, [new])]
    (op,) = list_patch(rows, rows[:40] + rows[42:])
    assert isinstance(op, SpliceOp) and op.edits == [(40, 2, [])]

    # Cells changed here and there are an edit each, and nothing between them is sent.
    changed = [dict(r) for r in rows]
    changed[3]["n"] = changed[4]["n"] = changed[90]["n"] = -1
    (op,) = list_patch(rows, changed)
    assert isinstance(op, SpliceOp)
    assert op.edits == [(3, 2, [changed[3], changed[4]]), (90, 1, [changed[90]])]

    # A list that mostly changed, or a short one, goes whole.
    (op,) = list_patch(rows, [{"id": i, "n": -i} for i in range(100)])
    assert isinstance(op, SetOp)
    (op,) = list_patch(rows[:8], [*rows[:8], new])
    assert isinstance(op, SetOp)
    assert list_patch(rows, [dict(r) for r in rows]) == []


def test_a_long_list_that_slid_is_patched_by_its_ends() -> None:
    rows = [{"id": i, "n": i} for i in range(100)]
    more = [{"id": i, "n": i} for i in range(100, 103)]

    # A row off the front and one onto the end, as the last lines of a log.
    (op,) = list_patch(rows, [*rows[1:], more[0]])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 1, []), (100, 0, [more[0]])]
    # More came on than left, and fewer.
    (op,) = list_patch(rows, [*rows[2:], *more])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 2, []), (100, 0, more)]
    (op,) = list_patch(rows, [*rows[3:], more[0]])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 3, []), (100, 0, [more[0]])]
    # The newest first: rows come on at the front and leave the end.
    (op,) = list_patch(rows, [more[0], *rows[:-1]])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 0, [more[0]]), (99, 1, [])]
    (op,) = list_patch(rows, [*more, *rows[:-1]])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 0, more), (99, 1, [])]

    # A row that changed on the way is an edit of its own, as the last point
    # of a chart that counts on while the chart moves.
    counted = [dict(r) for r in rows[1:]]
    counted[-1]["n"] = -1
    (op,) = list_patch(rows, [*counted, more[0]])
    assert isinstance(op, SpliceOp)
    assert op.edits == [(0, 1, []), (99, 1, [counted[-1]]), (100, 0, [more[0]])]

    # So is the first row of a list with the newest on top.
    counted = [dict(r) for r in rows[:-1]]
    counted[0]["n"] = -1
    (op,) = list_patch(rows, [more[0], *counted])
    assert isinstance(op, SpliceOp)
    assert op.edits == [(0, 0, [more[0]]), (0, 1, [counted[0]]), (99, 1, [])]

    # A row changed and another came on at the end, as a job that is done
    # while the next is added.
    done = [dict(r) for r in rows]
    done[10]["n"] = -1
    (op,) = list_patch(rows, [*done, more[0]])
    assert isinstance(op, SpliceOp) and op.edits == [(10, 1, [done[10]]), (100, 0, [more[0]])]
    (op,) = list_patch(rows, done[:-2])
    assert isinstance(op, SpliceOp) and op.edits == [(10, 1, [done[10]]), (98, 2, [])]

    # Rows that say the same do not hide where the list slid to.
    lines = [{"line": "ok" if i % 2 == 0 else f"line {i}"} for i in range(100)]
    (op,) = list_patch(lines, [*lines[20:], *more])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 20, []), (100, 0, more)]
    (op,) = list_patch(lines, [*more, *lines[:-20]])
    assert isinstance(op, SpliceOp) and op.edits == [(0, 0, more), (80, 20, [])]

    # A list that slid by more than half of itself goes whole.
    (op,) = list_patch(rows, [*rows[60:], *({"id": i} for i in range(200, 260))])
    assert isinstance(op, SetOp)


@st.composite
def slid(draw: st.DrawFn) -> tuple[list[int], list[int]]:
    """A list, and the list after rows left one end, rows came on at the
    other and a few between changed."""
    old = draw(st.lists(st.integers(0, 5), min_size=16, max_size=60))
    left = draw(st.integers(0, len(old)))
    came = draw(st.lists(st.integers(0, 5), max_size=30))
    kept = old[left:] if draw(st.booleans()) else old[: len(old) - left]
    for at in draw(st.lists(st.integers(0, 59), max_size=3)):
        if at < len(kept):
            kept[at] = -1
    return old, [*kept, *came] if draw(st.booleans()) else [*came, *kept]


@settings(max_examples=300, deadline=None)
@given(slid())
def test_a_patch_for_a_list_that_slid_reproduces_the_new_list(
    lists: tuple[list[int], list[int]],
) -> None:
    old, new = lists
    for op in list_patch(old, new):
        if isinstance(op, SpliceOp):
            assert sum(len(items) for _, _, items in op.edits) * 2 <= len(new)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.integers(0, 3), max_size=60), st.lists(st.integers(0, 3), max_size=60))
def test_a_list_patch_reproduces_the_new_list(old: list[int], new: list[int]) -> None:
    list_patch(old, new)


def test_plain_values_go_to_the_wire_as_they_are() -> None:
    import datetime as dt

    from millwork.nodes import wire_value

    value = {1: (1, 2.5, None), "when": dt.date(2026, 1, 2), "deep": [{"ok": True, 3: "x"}]}
    assert wire_value(value) == {
        "1": [1, 2.5, None],
        "when": "2026-01-02",
        "deep": [{"ok": True, "3": "x"}],
    }


def test_a_grid_takes_the_widths_it_knows_and_counts_it_can_draw() -> None:
    import pytest
    from pydantic import ValidationError

    from millwork import ui

    props = build(ui.Grid(columns={"sm": 1, "md": 2, "xl": 7})).nodes["root"].props
    assert props["columns"] == {"sm": 1, "md": 2, "xl": 7}
    assert build(ui.Grid(columns=12)).nodes["root"].props["columns"] == 12
    # What makes a frame of a page is there only where it is asked for.
    assert build(ui.Stack()).nodes["root"].props["fill"] is False
    assert build(ui.Stack(fill=True)).nodes["root"].props["fill"] is True
    area = build(ui.ScrollArea(height="8rem")).nodes["root"].props
    assert area["fill"] is False and area["stick_to_end"] is False
    area = build(ui.ScrollArea(fill=True, stick_to_end=True)).nodes["root"].props
    assert area["fill"] is True and area["stick_to_end"] is True
    for bad in ({"xxl": 2}, {"md": 0}, 13):
        with pytest.raises(ValidationError):
            ui.Grid(columns=bad)  # type: ignore[arg-type]
    assert build(ui.Sheet(size="lg")).nodes["root"].props["size"] == "lg"
    link = build(ui.Link(label="General", href="/c/general", badge="3")).nodes["root"].props
    assert link["badge"] == "3"


def test_a_button_with_an_href_is_a_link_and_takes_no_handler() -> None:
    from millwork import ui

    tree = build(
        Box(
            ui.Button("New", href="/orders/new", key="go"),
            ui.Button("Docs", href="https://example.com/docs", target="_blank", key="out"),
            ui.Button("Plain", key="plain"),
        )
    )
    assert tree.nodes["root/go"].props["href"] == "/orders/new"
    assert tree.nodes["root/go"].props["target"] == "_self"
    assert tree.nodes["root/out"].props["target"] == "_blank"
    assert "href" not in tree.nodes["root/plain"].props
    assert not tree.handlers
    for bad in ("", "javascript:alert(1)", "//evil.example", "/\\evil.example", "data:text/html,x"):
        with pytest.raises(ValueError, match="unsafe href"):
            ui.Button("x", href=bad)
        with pytest.raises(ValueError, match="unsafe href"):
            ui.Link(label="x", href=bad)
    # A heading of the page the link is on.
    assert build(ui.Link(label="Setup", href="#setup")).nodes["root"].props["href"] == "#setup"
    assert build(ui.Button("Setup", href="#setup")).nodes["root"].props["href"] == "#setup"
    with pytest.raises(ValueError, match="unsafe href"):
        ui.Image(src="#setup")
    for extra in ({"on_click": lambda s, _: None}, {"confirm": "Sure?"}, {"form": "f"}):
        with pytest.raises(ValueError, match="a Button with href goes somewhere"):
            ui.Button("x", href="/a", **extra)
    # A menu's trigger opens the menu: it cannot also be a link.
    with pytest.raises(ValueError, match="takes no href"):
        ui.DropdownMenu(trigger=ui.Button("More", href="/a"), items=[])


class Shelf(Component):
    type: ClassVar[str] = "Shelf"
    size: str = "md"
    note: str | None = None
    tags: list[str] = []


def test_a_component_given_nothing_sends_its_class_defaults() -> None:
    props = build(Shelf()).nodes["root"].props
    assert props == {"size": "md", "tags": []}


def test_what_a_component_was_given_goes_over_its_defaults() -> None:
    props = build(Shelf(size="lg", note=None, hidden=True)).nodes["root"].props
    # An explicit None is sent as null, where an unset one is left out.
    assert props == {"size": "lg", "note": None, "tags": [], "hidden": True}

    class Wide(Shelf):
        size: str = "xl"

    assert build(Wide()).nodes["root"].props["size"] == "xl"
    assert build(Shelf()).nodes["root"].props["size"] == "md"


def test_a_prop_changed_after_the_component_was_made_is_the_one_sent() -> None:
    shelf = Shelf()
    shelf.tags.append("new")
    shelf.size = "sm"
    assert build(shelf).nodes["root"].props == {"size": "sm", "tags": ["new"]}
    # The next one starts from the class again.
    assert build(Shelf()).nodes["root"].props == {"size": "md", "tags": []}


def test_two_nodes_do_not_share_a_props_table() -> None:
    tree = build(Box(Shelf(), Shelf()))
    first, second = tree.nodes["root/0:Shelf"], tree.nodes["root/1:Shelf"]
    first.props["size"] = "changed"
    assert second.props["size"] == "md"
    assert build(Shelf()).nodes["root"].props["size"] == "md"


def test_a_field_filled_in_behind_the_instances_back_is_still_sent() -> None:
    from pydantic import ConfigDict, Field, field_validator, model_validator

    class Loud(Component):
        type: ClassVar[str] = "Loud"
        tone: str = Field(default="quiet", validate_default=True)
        px: int = 16
        stamp: str = ""

        @field_validator("tone")
        @classmethod
        def _upper(cls, value: str) -> str:
            return value.upper()

        @model_validator(mode="after")
        def _size(self) -> "Loud":
            self.__dict__["px"] = 24
            return self

        def model_post_init(self, _: Any) -> None:
            object.__setattr__(self, "stamp", "v1")

    props = build(Loud()).nodes["root"].props
    assert props == {"tone": "QUIET", "px": 24, "stamp": "v1"}

    made = Shelf.model_construct(_fields_set=set(), size="xs", note=None, tags=["a"])
    assert build(made).nodes["root"].props == {"size": "xs", "tags": ["a"]}
    assert build(Shelf.model_construct()).nodes["root"].props == {"size": "md", "tags": []}

    class Open(Component):
        model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
        type: ClassVar[str] = "Open"
        label: str = "x"

    assert build(Open(anything=3)).nodes["root"].props == {"label": "x", "anything": 3}

    class Rings(Component):
        type: ClassVar[str] = "Rings"

        @property
        def events(self) -> dict[str, Any]:
            return {"ping": lambda s, p: None}

    tree = build(Rings())
    assert tree.nodes["root"].props == {"on_ping": True}
    assert tree.handler("root", "ping") is not None


def test_props_go_out_in_the_order_the_class_declares_them() -> None:
    class Many(Component):
        type: ClassVar[str] = "Many"
        zeta: str = "z"
        alpha: str | None = None
        mid: list[int] = []
        beta: int = 1

    assert list(build(Many(beta=2, alpha="a")).nodes["root"].props) == [
        "zeta",
        "alpha",
        "mid",
        "beta",
    ]


def test_a_row_of_texts_and_controls_wraps_when_it_is_full() -> None:
    def pair(key: str, **more: Any) -> ui.Row:
        return ui.Row(ui.Button("A"), ui.Button("B"), key=key, **more)

    @ui.lazy
    def part() -> ui.Component:
        return ui.Badge("late")

    page = ui.Page(
        pair("buttons"),
        ui.Row(ui.Field(ui.Input(), label="From"), ui.Tooltip(ui.Badge("b"), content="t"), key="f"),
        ui.Row(pair("inner"), ui.Select(options=["a"]), part(), key="nested"),
        ui.Row(ui.Button("Open"), ui.Dialog(ui.Table(rows=[]), open=False), key="dialog"),
        ui.Row("words", ui.Button("A"), key="words"),
        ui.Row(ui.Text("t"), ui.Stack(cls="grow"), ui.Button("A"), key="spacer"),
        ui.Row(ui.Stack(ui.Text("t"), ui.Text("u")), pair("beside"), key="title"),
        ui.Card(ui.Text("t"), footer=pair("footer")),
        # What a row says itself goes before what is in it.
        pair("off", wrap=False),
        ui.Row(ui.Text("t"), key="on", wrap=True),
        # One line, for the box in it. The row in that box is one of its own.
        ui.Row(ui.Text("t"), ui.Card(pair("in a box")), key="box"),
        ui.Row(ui.Stack(ui.Text("t"), ui.Table(rows=[])), ui.Button("A"), key="deeper"),
        ui.Row(ui.Field(ui.Table(rows=[]), label="t"), key="field"),
        ui.Row(key="empty"),
    )
    nodes = build(page).nodes.values()
    says = {n.id.rsplit("/", 1)[-1]: n.props.get("wrap") for n in nodes if n.type == "Row"}
    loose = (
        "buttons",
        "f",
        "nested",
        "inner",
        "dialog",
        "words",
        "spacer",
        "title",
        "beside",
        "@footer",
    )
    assert says == {
        **dict.fromkeys((*loose, "in a box"), "auto"),
        **{"off": False, "on": True},
        **dict.fromkeys(("box", "deeper", "field", "empty")),
    }


def test_a_row_that_gets_a_box_says_so_in_a_patch() -> None:
    def page(*more: Any) -> ui.Component:
        return ui.Page(ui.Row(ui.Button("A", key="a"), *more, key="row"))

    ops = diff(build(page()), build(page(ui.Card(key="t"))))
    assert [(op.id, op.keys) for op in ops if isinstance(op, UnsetOp)] == [("root/row", ["wrap"])]

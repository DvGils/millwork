import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, Field, SecretStr
from starlette.testclient import TestClient

import millwork as mw
from millwork import forms, ui
from millwork.forms import (
    ROW,
    START,
    field_spec,
    file_fields,
    marked,
    offered,
    pointer_of,
    resolve_files,
    started,
    unmarked,
    validate,
)
from millwork.testing import TestApp


class Recode(BaseModel):
    type: Literal["recode"] = "recode"
    source: str
    mapping: dict[str, str] = {}


class Bucket(BaseModel):
    type: Literal["bucket"] = "bucket"
    source: str
    edges: list[float] = Field(default_factory=list, title="Grenzen")


Operation = Annotated[Recode | Bucket, Field(discriminator="type")]


class Target(BaseModel):
    name: str = Field(title="Naam", description="Hoe de kolom gaat heten")
    weight: float = Field(1.0, ge=0, le=10, json_schema_extra={"widget": "slider"})


class Plan(BaseModel):
    title: str = Field(examples=["Q1 report"])
    language: Literal["nl", "en"] = "nl"
    tags: list[Literal["a", "b", "c"]] = []
    notes: str | None = Field(None, max_length=500)
    starts: date | None = None
    secret: SecretStr | None = None
    count: int = Field(3, ge=1, le=10)
    enabled: bool = True
    target: Target
    operations: list[Operation] = []


def by_name(fields: list[dict]) -> dict[str, dict]:
    return {f["name"]: f for f in fields}


def test_field_spec_covers_the_type_table() -> None:
    spec = by_name(field_spec(Plan)["fields"])
    assert spec["title"]["widget"] == "input" and spec["title"]["placeholder"] == "Q1 report"
    assert spec["title"]["required"] is True
    assert spec["language"]["widget"] == "select" and [
        o["value"] for o in spec["language"]["options"]
    ] == ["nl", "en"]
    assert spec["tags"]["widget"] == "checkboxes"
    assert spec["notes"]["widget"] == "textarea" and spec["notes"]["clearable"] is True
    assert spec["starts"]["widget"] == "date"
    assert spec["secret"]["widget"] == "password"
    assert spec["count"] == {
        **spec["count"],
        "widget": "number",
        "integer": True,
        "min": 1,
        "max": 10,
    }
    assert spec["enabled"]["widget"] == "switch"
    assert spec["target"]["widget"] == "fieldset"
    target = by_name(spec["target"]["fields"])
    assert target["name"]["label"] == "Naam" and target["name"]["help"] == "Hoe de kolom gaat heten"
    assert target["name"]["pointer"] == "/target/name"
    assert target["weight"]["widget"] == "slider" and target["weight"]["max"] == 10
    ops = spec["operations"]
    assert ops["widget"] == "list" and ops["item"]["widget"] == "union"
    assert ops["item"]["discriminator"] == "type"
    assert [v["tag"] for v in ops["item"]["variants"]] == ["recode", "bucket"]
    bucket = by_name(ops["item"]["variants"][1]["fields"])
    assert bucket["edges"]["label"] == "Grenzen" and "type" not in bucket
    json.dumps(field_spec(Plan))  # the whole thing is JSON


def test_validate_maps_errors_to_pointers() -> None:
    instance, issues = validate(
        Plan,
        {"title": "x", "count": 99, "target": {"weight": 3}, "operations": [{"type": "bucket"}]},
    )
    assert instance is None
    assert {i.pointer for i in issues} == {"/count", "/target/name", "/operations/0/source"}
    ok, issues = validate(Plan, {"title": "x", "target": {"name": "n"}})
    assert ok is not None and ok.target.weight == 1.0 and issues == []
    assert pointer_of(("a", 0, "b/c")) == "/a/0/b~1c"


class Settings(BaseModel):
    project_name: str = Field(min_length=2)
    trap: bool = True


def make_app(tmp_path) -> tuple[mw.App, list]:
    got: list = []
    app = mw.App("f", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                model=Settings,
                key="f",
                initial={"project_name": "Ab"},
                on_submit=submit,
                labels={"/project_name": {"label": "Naam"}},
            )
        )

    async def submit(s: mw.Session, value: Settings) -> None:
        got.append(value)
        if value.project_name == "taken":
            raise ui.FormIssues([("/project_name", "already used")])

    return app, got


def send(ws, msg, seq=1):
    ws.send_text(json.dumps({"seq": seq, "msg": msg}))


def recv(ws):
    return json.loads(ws.receive_text())["msg"]


def test_form_submit_validates_before_the_handler(tmp_path) -> None:
    app, got = make_app(tmp_path)
    with TestClient(app.asgi) as client, client.websocket_connect("/_mw/ws") as ws:
        send(ws, {"type": "hello", "path": "/"})
        assert recv(ws)["type"] == "session"
        mount = recv(ws)
        form = mount["nodes"]["root/f"]
        assert "model" not in form["props"]
        assert unmarked(form["props"]["initial"]) == {"project_name": "Ab"}
        assert form["props"]["schema"]["fields"][0]["label"] == "Naam"
        send(
            ws,
            {"type": "event", "node": "root/f", "name": "submit", "payload": {"project_name": "x"}},
        )
        msg = recv(ws)
        assert msg["type"] == "command" and msg["name"] == "form_issues"
        assert msg["args"]["issues"][0]["pointer"] == "/project_name"
        assert got == []
        send(
            ws,
            {
                "type": "event",
                "node": "root/f",
                "name": "submit",
                "payload": {"project_name": "fine", "trap": False},
            },
        )
        msg = recv(ws)
        assert msg == {
            "type": "command",
            "name": "form_issues",
            "args": {"node": "root/f", "issues": []},
        }
        assert got[0].project_name == "fine" and got[0].trap is False
        send(
            ws,
            {
                "type": "event",
                "node": "root/f",
                "name": "submit",
                "payload": {"project_name": "taken"},
            },
        )
        msg = recv(ws)
        assert msg["args"]["issues"] == [
            {"pointer": "/project_name", "message": "already used", "code": None}
        ]


class Attach(BaseModel):
    file: mw.FileRef | None = Field(None, json_schema_extra={"accept": [".pdf"]})
    extras: list[mw.FileRef] = Field(default_factory=list, json_schema_extra={"max_files": 2})
    note: str = ""


def test_file_fields_and_draft_resolution() -> None:
    spec = field_spec(Attach)
    fields = by_name(spec["fields"])
    assert fields["file"]["widget"] == "file" and fields["file"]["clearable"] is True
    assert fields["file"]["accept"] == [".pdf"]
    assert fields["extras"]["widget"] == "files" and fields["extras"]["max_files"] == 2
    assert set(file_fields(spec)) == {"/file", "/extras"}
    # The tab echoes file dicts; the session's own records take their place, or None.
    known = {"a": "REF-A"}
    draft = resolve_files(
        {
            "file": {"id": "a", "name": "x.pdf", "size": 1, "mime": "application/pdf", "url": "/u"},
            "extras": [{"id": "zz", "name": "y", "size": 1, "mime": "text/plain"}],
            "note": {"id": "not a file"},
        },
        known.get,
    )
    assert draft == {"file": "REF-A", "extras": [None], "note": {"id": "not a file"}}


class Strict(BaseModel):
    model_config = {"extra": "forbid"}
    name: str


async def test_forms_over_the_wire_nested_lists_unions_and_rejections(tmp_path) -> None:
    from millwork.testing import TestApp

    got: list = []
    app = mw.App("fw", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                Plan,
                key="plan",
                initial=Plan(title="Init", target=Target(name="t")),
                fields=["title", "target", "operations"],
                labels={"language": {"choices": [("nl", "Dutch")]}},
                on_submit=submit,
                cancel="Cancel",
                on_cancel=lambda s, _: got.append("cancelled"),
            ),
            ui.Form(Strict, key="strict", on_submit=lambda s, v: got.append(v)),
            ui.Form(Strict, key="ro", read_only=True, on_submit=lambda s, v: got.append(v)),
            ui.Form(Strict, key="off", disabled=True, on_submit=lambda s, v: got.append(v)),
        )

    async def submit(s: mw.Session, value: Plan) -> None:
        got.append(value)
        if value.target.name == "dup":
            raise ui.FormIssues([("/target/name", "exists"), ("/operations/0/source", "unknown")])

    async with TestApp(app).open("/") as page:
        form = page.find("plan")
        # ``fields`` narrows and orders the spec; ``initial`` as a model lands as JSON.
        assert [f["name"] for f in form.props["schema"]["fields"]] == [
            "title",
            "target",
            "operations",
        ]
        assert form.props["initial"]["title"] == "Init" and "model" not in form.props

        # Nested and list errors come back at their pointers, with pydantic's codes.
        await page.submit(form, {"title": "x", "target": {}, "operations": [{"type": "bucket"}]})
        issues = page.commands[-1].args["issues"]
        assert {i["pointer"]: i["code"] for i in issues} == {
            "/target/name": "missing",
            "/operations/0/source": "missing",
        }
        # A draft that is not even an object is an issue at the root, not a crash.
        await page.submit(form, "not a form")
        assert page.commands[-1].args["issues"][0]["pointer"] == "/"
        assert got == []

        # A valid union list reaches the handler as model instances.
        await page.submit(
            form,
            {
                "title": "ok",
                "target": {"name": "n"},
                "operations": [
                    {"type": "recode", "source": "q1", "mapping": {"1": "a"}},
                    {"type": "bucket", "source": "q2", "edges": [1, 2.5]},
                ],
            },
        )
        plan = got[-1]
        assert isinstance(plan.operations[0], Recode) and isinstance(plan.operations[1], Bucket)
        assert plan.operations[1].edges == [1.0, 2.5]
        assert page.commands[-1].name == "form_issues" and page.commands[-1].args["issues"] == []

        # The handler's own issues land at nested pointers, and no acknowledgement follows.
        await page.submit(form, {"title": "ok", "target": {"name": "dup"}, "operations": []})
        assert [i["pointer"] for i in page.commands[-1].args["issues"]] == [
            "/target/name",
            "/operations/0/source",
        ]
        await page.event(form, "cancel")
        assert got[-1] == "cancelled"

        # A key the form has no field for never reaches the model, so a strict
        # one takes the rest. Read-only and disabled forms take no submit.
        await page.submit("strict", {"name": "a", "extra": 1})
        assert got.pop() == Strict(name="a")
        before = len(page.commands)
        with pytest.raises(LookupError, match="is read-only"):
            await page.submit("ro", {"name": "a"})
        with pytest.raises(LookupError, match="is disabled"):
            await page.submit("off", {"name": "a"})
        # Each form hears that its submit went nowhere, so it can be sent again.
        assert [c.name for c in page.commands[before:]] == ["unheard"] * 2
        assert not any(isinstance(v, Strict) for v in got)


def test_a_form_has_one_to_twelve_columns() -> None:
    from millwork.nodes import build

    for columns in (1, 5, 12):
        assert (
            build(ui.Form(Strict, key="f", layout=columns)).nodes["root"].props["layout"] == columns
        )
    for columns in (0, -2, 13):
        with pytest.raises(ValueError, match=f"a form has 1 to 12 columns, not {columns}"):
            ui.Form(Strict, key="f", layout=columns)
    assert build(ui.Form(Strict, key="f", layout="horizontal")).nodes["root"].props["layout"] == (
        "horizontal"
    )


def test_form_initial_must_be_a_model_or_a_mapping() -> None:
    from millwork.nodes import build

    with pytest.raises(TypeError):
        build(ui.Form(Strict, key="f", initial=["nope"]))
    node = build(ui.Form(Strict, key="f", initial=Strict(name="n"))).nodes["root"]
    # With the name of the start it is, for a draft to say what it is of.
    assert node.props["initial"] == {"name": "n", START: started({"name": "n"})}
    assert node.props["schema"]["fields"][0]["name"] == "name"


def test_overrides_merge_into_the_spec_and_the_key_names_the_form_element() -> None:
    from millwork.nodes import build

    class Inner(BaseModel):
        level: int = 1

    class Model(BaseModel):
        name: str = ""
        mood: str = "ok"
        inner: Inner = Inner()

    form = ui.Form(
        Model,
        key="settings",
        overrides={
            "name": {"placeholder": "Who?", "help": "Full name"},
            "/mood": {"choices": [("ok", "Fine"), ("bad", "Not fine")]},
            "/inner/level": {"widget": "slider", "min": 0, "max": 5},
        },
    )
    props = build(form).nodes["root"].props
    by_name = {f["name"]: f for f in props["schema"]["fields"]}
    assert by_name["name"]["placeholder"] == "Who?" and by_name["name"]["help"] == "Full name"
    assert by_name["mood"]["widget"] == "select"
    assert by_name["mood"]["options"] == [
        {"value": "ok", "label": "Fine"},
        {"value": "bad", "label": "Not fine"},
    ]
    level = by_name["inner"]["fields"][0]
    assert level["widget"] == "slider" and level["min"] == 0 and level["max"] == 5
    assert props["form_id"] == "settings"
    assert build(ui.Button("Save", form="settings")).nodes["root"].props["form"] == "settings"


def test_a_field_in_a_row_is_reached_by_its_pointer_without_the_rows_number() -> None:
    from millwork.files import FileRef
    from millwork.nodes import build

    class Sheet(BaseModel):
        type: Literal["sheet"] = "sheet"
        file: FileRef | None = None

    class Note(BaseModel):
        type: Literal["note"] = "note"
        text: str = ""

    class Row(BaseModel):
        label: str = ""

    class Model(BaseModel):
        rows: list[Row] = []
        # A row that is one of several models has its fields per variant.
        parts: list[Annotated[Sheet | Note, Field(discriminator="type")]] = []

    form = ui.Form(
        Model,
        labels={"/parts/text": {"label": "Remark"}},
        overrides={"/rows/label": {"widget": "textarea"}, "/parts/file": {"accept": [".csv"]}},
    )
    fields = {f["name"]: f for f in build(form).nodes["root"].props["schema"]["fields"]}
    assert fields["rows"]["item"]["fields"][0]["widget"] == "textarea"
    sheet, note = fields["parts"]["item"]["variants"]
    assert sheet["fields"][0]["accept"] == [".csv"]
    assert note["fields"][0]["label"] == "Remark"
    assert set(file_fields(field_spec(Model))) == {"/parts/file"}


def test_dates_and_multiselect_hints_reach_the_spec() -> None:
    import datetime as dt
    from typing import Literal

    class Model(BaseModel):
        when: dt.date = Field(json_schema_extra={"min_date": "2025-01-01"})
        tags: list[Literal["a", "b", "c"]] = Field(
            default=[], max_length=2, json_schema_extra={"widget": "multiselect", "sortable": True}
        )
        plain: list[Literal["a", "b"]] = []

    by_name = {f["name"]: f for f in field_spec(Model)["fields"]}
    assert by_name["when"]["widget"] == "date" and by_name["when"]["min_date"] == "2025-01-01"
    assert by_name["tags"]["widget"] == "multiselect" and by_name["tags"]["max_items"] == 2
    assert by_name["tags"]["sortable"] is True and "sortable" not in by_name["plain"]


def test_factory_defaults_reach_the_spec() -> None:
    class Inner(BaseModel):
        tags: list[str] = Field(default_factory=lambda: ["a"])

    class Model(BaseModel):
        when: date = Field(default_factory=lambda: date(2026, 1, 2))
        inner: Inner = Field(default_factory=Inner)
        maybe: Inner | None = None
        plain: int

    by_name = {f["name"]: f for f in field_spec(Model)["fields"]}
    assert by_name["when"]["default"] == "2026-01-02" and not by_name["when"]["required"]
    assert by_name["plain"]["required"]
    inner = {f["name"]: f for f in by_name["inner"]["fields"]}
    assert inner["tags"]["default"] == ["a"]
    maybe = {f["name"]: f for f in by_name["maybe"]["fields"]}
    assert maybe["tags"]["default"] == ["a"]


def test_an_unstable_factory_gives_the_form_no_default() -> None:
    from itertools import count
    from uuid import uuid4

    class Variant(BaseModel):
        kind: Literal["v"] = "v"
        tags: list[str] = Field(default_factory=lambda: ["x"])

    ticks = count()

    class Model(BaseModel):
        id: str = Field(default_factory=lambda: uuid4().hex)
        n: int = Field(default_factory=lambda: next(ticks))
        v: Variant | int = Field(default_factory=Variant)

    by_name = {f["name"]: f for f in field_spec(Model)["fields"]}
    assert "default" not in by_name["id"] and not by_name["id"]["required"]
    assert "default" not in by_name["n"]
    assert field_spec(Model)["fields"] == field_spec(Model)["fields"]
    assert by_name["v"]["default"] == {"kind": "v", "tags": ["x"]}


def test_a_choice_keeps_what_an_option_carries() -> None:
    from millwork.nodes import build

    class Model(BaseModel):
        plan: Literal["free", "pro", "team"] = "free"
        size: int = Field(
            1, json_schema_extra={"choices": [{"value": 1, "icon": "star"}, (2, "Two")]}
        )
        tone: str = "a"

    form = ui.Form(
        Model,
        labels={
            "plan": {
                "choices": [
                    ui.Option(value="free", label="Free", icon="heart", group="Open"),
                    ui.Option(value="pro", description="For a few"),
                    ui.Option(value="team", label="Team (sold out)", disabled=True),
                ]
            },
            "tone": {"choices": ["a", "b"]},
        },
    )
    fields = {f["name"]: f for f in build(form).nodes["root"].props["schema"]["fields"]}
    assert fields["plan"]["options"] == [
        {"value": "free", "label": "Free", "group": "Open", "icon": "heart"},
        {"value": "pro", "label": "pro", "description": "For a few"},
        {"value": "team", "label": "Team (sold out)", "disabled": True},
    ]
    # The value of a dict or a pair keeps its type, since the field holds it
    # when the choice is made.
    assert fields["size"]["options"] == [
        {"value": 1, "label": "1", "icon": "star"},
        {"value": 2, "label": "Two"},
    ]
    assert fields["tone"]["options"] == [{"value": "a", "label": "a"}, {"value": "b", "label": "b"}]
    assert fields["tone"]["widget"] == "select"
    # A number is picked from its choices like a text is.
    assert fields["size"]["widget"] == "select"
    with pytest.raises(ValueError, match="names its value"):
        build(ui.Form(Model, labels={"tone": {"choices": [{"label": "A"}]}}))
    # An icon the bundle does not draw fails here, as it does on an Option.
    with pytest.raises(ValueError, match="no icon named"):
        build(ui.Form(Model, labels={"tone": {"choices": [{"value": "a", "icon": "nope"}]}}))


def test_a_number_with_choices_is_a_select_unless_a_widget_is_named() -> None:
    from millwork.nodes import build

    class Model(BaseModel):
        size: int = 1
        ratio: float | None = None
        typed: int = Field(1, json_schema_extra={"widget": "number", "choices": [1, 2]})
        level: int = Field(1, json_schema_extra={"widget": "slider"})

    def widgets(**how: dict[str, dict[str, object]]) -> dict[str, str]:
        spec = build(ui.Form(Model, **how)).nodes["root"].props["schema"]
        return {f["name"]: f["widget"] for f in spec["fields"]}

    two = {"choices": [(1, "One"), (2, "Two")]}
    assert widgets() == {"size": "number", "ratio": "number", "typed": "number", "level": "slider"}
    given = {"size": two, "ratio": two, "level": two}
    chosen = {"size": "select", "ratio": "select", "typed": "number", "level": "slider"}
    assert widgets(labels=given) == widgets(overrides=given) == chosen
    # A widget that is named wins, on either side of the choices.
    for name in ("number", "input", "radio"):
        for how in ({"widget": name, **two}, {**two, "widget": name}):
            assert widgets(overrides={"size": how})["size"] == name
    # ``labels`` takes no widget, so one given there names none.
    assert widgets(labels={"size": {"widget": "number", **two}})["size"] == "select"


async def test_a_misspelled_field_or_key_of_a_form_is_said_once(caplog) -> None:
    class Line(BaseModel):
        what: str = ""

    class Card(BaseModel):
        kind: Literal["card"] = "card"
        number: str = ""

    class Cash(BaseModel):
        kind: Literal["cash"] = "cash"

    class Order(BaseModel):
        id: str = Field("", json_schema_extra={"hidden": True})
        amount: int = 1
        note: str = ""
        lines: list[Line] = []
        pay: Annotated[Card | Cash, Field(discriminator="kind")] = Card()
        by: str = Field("", alias="orderedBy")

    app = mw.App("strays", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        # The same mistakes in every form of a list are said once.
        wrong = [
            ui.Form(
                Order,
                key=f"wrong-{n}",
                fields=["amount", "/note"],
                labels={"/amuont": {"label": "Sum"}, "note": {"widget": "textarea", "hint": "x"}},
                overrides={"/amount": {"widgit": "slider"}, "orderdBy": {"rows": 2}},
            )
            for n in range(3)
        ]
        # A table of labels may name what the form leaves out, what the model
        # hides, and the fields of another form.
        right = ui.Form(
            Order,
            key="right",
            fields=["amount"],
            labels={
                **{name: {"label": name} for name in ("id", "note", "/pay/kind", "kind")},
                "/lines/what": {"label": "What"},
                "/customer": {"label": "Of another form"},
            },
            overrides={
                "/amount": {"step": 5},
                "/note": {"options": []},
                "/pay/number": {"rows": 3},
            },
        )
        return ui.Page(*wrong, right)

    async with TestApp(app).open("/") as page:
        page.session.refresh()
        await page.settle()
    said = [r.getMessage() for r in caplog.records if "in the form" in r.getMessage()]
    where = "/: in the form of Order at root/wrong-0, "
    assert said == [
        where + "fields= names '/note', which is no field of it. Did you mean 'note'?",
        where + "labels= names '/amuont', which is no field of it. Did you mean '/amount'?",
        where + "labels= gives 'note' a 'widget', which only overrides= takes",
        where + "labels= gives 'note' a 'hint', which no field has",
        where + "overrides= gives '/amount' a 'widgit', which no field has. Did you mean 'widget'?",
        where + "overrides= names 'orderdBy', which is no field of it. Did you mean 'orderedBy'?",
    ]


async def test_one_table_of_labels_serves_several_forms_without_a_word(caplog) -> None:
    class Create(BaseModel):
        name: str = ""
        tag: str = ""
        start_date: str = ""
        address1: str = ""

    class Edit(Create):
        tags: str = ""
        state_date: str = ""
        address2: str = ""

    labels = {f"/{name}": {"label": name.title()} for name in Edit.model_fields}
    app = mw.App("shared", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(Create, key="create", labels=labels),
            ui.Form(Edit, key="edit", labels=labels),
            ui.Form(Create, key="some", fields=["name", "summary"]),
        )

    async with TestApp(app).open("/"):
        pass
    said = [r.getMessage() for r in caplog.records if "in the form" in r.getMessage()]
    # What ``fields`` picks is of the one form, so a stranger there is said.
    assert said == [
        "/: in the form of Create at root/some, fields= names 'summary', which is no field of it"
    ]


def test_overrides_know_every_hint_the_browser_draws_a_field_from() -> None:
    import re

    from millwork.forms import FIELD_KEYS

    source = Path(__file__).parents[1] / "bundle" / "src" / "components" / "form.tsx"
    spec = re.search(r"interface FieldSpec \{(.*?)\n\}", source.read_text("utf-8"), re.DOTALL)
    assert spec is not None
    drawn = set(re.findall(r"^  (\w+)\??:", spec[1], re.MULTILINE))
    # What the model makes of a field, and no hint.
    made = {"name", "pointer", "item", "fields", "discriminator", "variants", "fixed", "exact"}
    assert drawn - made <= set(FIELD_KEYS)
    # Read by the server alone.
    assert set(FIELD_KEYS) - drawn == {"choices", "max_size_mb"}


class Folder(BaseModel):
    name: str = ""
    folders: list["Folder"] = []


class Reply(BaseModel):
    text: str = ""
    to: "Reply | None" = None


class Shelf(BaseModel):
    boxes: list["Box"] = []


class Box(BaseModel):
    shelf: Shelf | None = None


class Pruned(BaseModel):
    name: str = ""
    folders: list["Pruned"] = Field(default=[], json_schema_extra={"hidden": True})


class Pair(BaseModel):
    left: Target
    right: Target
    more: list[Target] = []


@pytest.mark.parametrize(
    ("model", "place"),
    [
        (Folder, "Folder comes back at /folders"),
        (Reply, "Reply comes back at /to"),
        (Shelf, "Shelf comes back at /boxes/shelf"),
    ],
)
def test_a_model_inside_itself_is_refused_with_the_place_it_comes_back(
    model: type[BaseModel], place: str
) -> None:
    with pytest.raises(ValueError, match="a form cannot show a model inside itself") as refused:
        field_spec(model)
    assert place in str(refused.value)


def test_a_model_inside_itself_is_a_form_once_the_field_is_left_out() -> None:
    spec = field_spec(Pruned)
    assert spec["title"] == "Pruned"
    assert [f["name"] for f in spec["fields"]] == ["name"]
    # The same model twice, side by side, is not a model inside itself.
    assert [f["name"] for f in field_spec(Pair)["fields"]] == ["left", "right", "more"]


class Counted(BaseModel):
    kind: Literal["counted"] = "counted"
    id: int | None = Field(default=None, json_schema_extra={"hidden": True})
    title: str = ""
    goal: float = 100


class Reached(BaseModel):
    kind: Literal["reached"] = "reached"
    id: int | None = Field(default=None, json_schema_extra={"hidden": True})
    title: str = ""


class Stamped(BaseModel):
    version: Literal[2] = 2


class Aim(BaseModel):
    result: Annotated[Counted | Reached, Field(discriminator="kind")]


def test_a_variant_names_what_its_rows_hold_unseen() -> None:
    (result,) = field_spec(Aim)["fields"]
    assert [v["unseen"] for v in result["variants"]] == [["id"], ["id"]]
    assert [[f["name"] for f in v["fields"]] for v in result["variants"]] == [
        ["title", "goal"],
        ["title"],
    ]
    # A field that holds one value says so, and the tag is no field at all.
    (version,) = field_spec(Stamped)["fields"]
    assert version["widget"] == "hidden" and version["fixed"] is True and version["default"] == 2
    # A variant with nothing unseen says nothing of it.
    (op,) = (f for f in field_spec(Plan)["fields"] if f["name"] == "operations")
    assert all("unseen" not in v for v in op["item"]["variants"])


def test_a_fields_tooltip_comes_from_the_model_the_labels_or_the_overrides() -> None:
    from millwork.nodes import build

    class Booking(BaseModel):
        name: str = ""
        nights: int | None = Field(None, json_schema_extra={"tooltip": "From the day you arrive."})
        breakfast: bool = True

    def tips(**how: object) -> dict[str, object]:
        form = ui.Form(Booking, on_submit=lambda s, doc: None, **how)
        fields = build(form).nodes["root"].props["schema"]["fields"]
        return {f["name"]: f.get("tooltip") for f in fields}

    assert tips() == {"name": None, "nights": "From the day you arrive.", "breakfast": None}
    assert tips(labels={"name": {"tooltip": "As on the card."}})["name"] == "As on the card."
    told = tips(overrides={"/nights": {"tooltip": "At least one."}})
    assert told["nights"] == "At least one."


def test_a_cards_tooltip_needs_a_title_to_stand_beside() -> None:
    assert ui.Card(title="Booking", tooltip="For one room.").tooltip
    with pytest.raises(ValueError, match="beside its title"):
        ui.Card(tooltip="For one room.")


class Line(BaseModel):
    id: int = Field(0, json_schema_extra={"hidden": True})
    title: str = ""


class Account(BaseModel):
    id: int = Field(0, json_schema_extra={"hidden": True})
    name: str
    plan: str = "free"
    is_admin: bool = False
    seats: int = 1
    since: date = Field(date(2026, 1, 1), json_schema_extra={"min_date": "2026-01-01"})
    note: str = ""
    lines: list[Line] = []


def account_form(**props: object) -> ui.Form:
    return ui.Form(
        Account,
        key="f",
        initial={
            "id": 7,
            "name": "Ada",
            "note": "kept",
            "lines": [{"id": 3, "title": "a"}, {"id": 4, "title": "b"}],
        },
        fields=["name", "plan", "seats", "since", "note", "lines"],
        overrides={
            "/plan": {"choices": ["free", "team", {"value": "old", "disabled": True}]},
            "/seats": {"widget": "slider", "min": 1, "max": 5},
            "/note": {"widget": "hidden"},
        },
        **props,
    )


def spec_of(form: ui.Form) -> dict:
    return form.wire_extra()["schema"]


def test_a_draft_holds_what_the_form_does_not_show_as_initial_held_it() -> None:
    form = account_form()
    draft, issues = offered(
        spec_of(form),
        {"id": 1, "name": "Mallory", "is_admin": True, "note": "mine", "stray": 1},
        form.initial,
    )
    assert issues == []
    # The id is hidden in the model, the flag is left out with ``fields`` and
    # the note has the hidden widget: none of them is the tab's to say.
    assert draft["id"] == 7 and draft["note"] == "kept" and draft["name"] == "Mallory"
    assert "is_admin" not in draft and "stray" not in draft
    # With nothing held, the model's own default is what is left.
    bare, _ = offered(spec_of(form), {"id": 1, "name": "x", "is_admin": True}, None)
    assert Account.model_validate(bare) == Account(name="x")
    # An instance as ``initial`` is held the same way.
    kept, _ = offered(spec_of(form), {"id": 1, "name": "x"}, Account(id=9, name="Ada"))
    assert kept["id"] == 9


@pytest.mark.parametrize(
    ("field", "value", "pointer"),
    [
        ("plan", "enterprise", "/plan"),
        ("plan", "old", "/plan"),
        ("plan", ["free"], "/plan"),
        ("seats", 5000, "/seats"),
        ("seats", 0, "/seats"),
        ("seats", "5000", "/seats"),
        ("seats", "nan", "/seats"),
        ("since", "2025-12-31", "/since"),
        ("since", 1700000000, "/since"),
    ],
)
def test_a_value_the_form_did_not_offer_is_an_issue(
    field: str, value: object, pointer: str
) -> None:
    form = account_form()
    _, issues = offered(spec_of(form), {"name": "Ada", field: value}, form.initial)
    assert [i.pointer for i in issues] == [pointer]
    assert issues[0].code == "not_offered"


def test_what_the_form_offered_passes() -> None:
    form = account_form()
    sent = {"name": "Ada", "plan": "team", "seats": 5, "since": "2026-01-01"}
    draft, issues = offered(spec_of(form), sent, form.initial)
    assert issues == [] and {k: draft[k] for k in sent} == sent
    # Nothing chosen is the model's to judge, not a wrong choice.
    assert offered(spec_of(form), {"name": "Ada", "plan": None, "seats": ""}, None)[1] == []
    # A choice that can no longer be picked stays where the field held it.
    held = {"name": "Ada", "plan": "old"}
    assert offered(spec_of(form), dict(held), held)[1] == []


def test_a_widget_that_writes_its_choices_as_text_is_understood() -> None:
    class Pick(BaseModel):
        sizes: list[int] = []
        on: bool = False

    form = ui.Form(
        Pick,
        overrides={
            "/sizes": {"widget": "multiselect", "choices": [1, 2, 3], "max_items": 2},
            "/on": {"widget": "toggle", "choices": [(True, "On"), (False, "Off")]},
        },
    )
    assert offered(spec_of(form), {"sizes": ["1", "3"], "on": "true"}, None)[1] == []
    assert [i.pointer for i in offered(spec_of(form), {"sizes": ["1", "4"]}, None)[1]] == ["/sizes"]
    assert [i.pointer for i in offered(spec_of(form), {"sizes": [1, 2, 3]}, None)[1]] == ["/sizes"]


def test_a_row_keeps_what_the_row_it_was_held_unshown() -> None:
    form = account_form()
    # The form opens with each row saying which row it is.
    assert [r[ROW] for r in form.wire_extra()["initial"]["lines"]] == [0, 1]
    sent = {
        "name": "Ada",
        "lines": [
            {ROW: 1, "id": 3, "title": "B"},
            {"id": 3, "title": "made up"},
            {ROW: 1, "title": "claimed twice"},
            {ROW: 7, "title": "no such row"},
            {ROW: True, "title": "nor this"},
            {ROW: 0, "title": "A"},
        ],
    }
    draft, issues = offered(spec_of(form), sent, form.initial)
    assert issues == []
    assert draft["lines"] == [
        {"id": 4, "title": "B"},
        {"title": "made up"},
        {"title": "claimed twice"},
        {"title": "no such row"},
        {"title": "nor this"},
        {"id": 3, "title": "A"},
    ]


def test_rows_inside_rows_go_by_the_row_they_were_in() -> None:
    class Meta(BaseModel):
        id: int = Field(0, json_schema_extra={"hidden": True})
        note: str = ""

    class Step(BaseModel):
        id: int = Field(0, json_schema_extra={"hidden": True})
        text: str = ""

    class Phase(BaseModel):
        name: str = ""
        meta: Meta = Meta()
        steps: list[Step] = []

    class Plan(BaseModel):
        phases: list[Phase] = []

    # Rows that hold nothing unshown themselves, as models and as mappings.
    initial = Plan(
        phases=[
            Phase(name="a", meta=Meta(id=1), steps=[Step(id=11)]),
            Phase(name="b", meta=Meta(id=2), steps=[Step(id=21), Step(id=22)]),
        ]
    )
    spec = field_spec(Plan)
    opened = marked(spec["fields"], initial.model_dump(mode="json"))
    assert [[s[ROW] for s in p["steps"]] for p in opened["phases"]] == [[0], [0, 1]]
    sent = {
        "phases": [
            # The second phase, first now, with its steps the other way round
            # and one that claims to be a step of the other phase.
            {
                ROW: 1,
                "name": "b",
                "meta": {"id": 9, "note": "n"},
                "steps": [{ROW: 1, "text": "x"}, {ROW: 0}, {ROW: 0, "id": 11}],
            },
            {"name": "new", "meta": {"id": 1}, "steps": [{ROW: 0, "id": 11}]},
        ]
    }
    for held in (initial, initial.model_dump()):
        draft, issues = offered(spec, sent, held)
        assert issues == []
        assert Plan.model_validate(draft) == Plan(
            phases=[
                Phase(
                    name="b",
                    meta=Meta(id=2, note="n"),
                    steps=[Step(id=22, text="x"), Step(id=21), Step()],
                ),
                Phase(name="new", steps=[Step()]),
            ]
        )


def test_a_row_is_the_row_it_says_whatever_its_unshown_values_are() -> None:
    from datetime import UTC, datetime
    from uuid import UUID

    class Entry(BaseModel):
        id: UUID | None = Field(None, json_schema_extra={"hidden": True})
        seen: datetime | None = Field(None, json_schema_extra={"hidden": True})
        ratio: float = Field(0, json_schema_extra={"hidden": True})
        title: str = ""

    class Log(BaseModel):
        entries: list[Entry] = []

    entry = Entry(id=UUID(int=7), seen=datetime(2026, 1, 2, 3, 4, tzinfo=UTC), ratio=2.0, title="a")
    form = ui.Form(Log, initial={"entries": [entry.model_dump()]})
    # What the tab was sent, sent back as it came.
    echoed = json.loads(json.dumps(mw.nodes.wire_value(form.wire_extra()["initial"])))
    draft, issues = offered(spec_of(form), echoed, form.initial)
    assert issues == [] and Log.model_validate(draft) == Log(entries=[entry])


def test_a_row_that_becomes_another_model_keeps_what_both_hold_unshown() -> None:
    class Mail(BaseModel):
        kind: Literal["mail"] = "mail"
        id: int = Field(0, json_schema_extra={"hidden": True})
        owner: str = Field("", json_schema_extra={"hidden": True})
        address: str = ""

    class Phone(BaseModel):
        kind: Literal["phone"] = "phone"
        id: int = Field(0, json_schema_extra={"hidden": True})
        number: str = ""

    class Book(BaseModel):
        ways: list[Annotated[Mail | Phone, Field(discriminator="kind")]] = []
        first: Annotated[Mail | Phone, Field(discriminator="kind")] | None = None

    initial = {
        "ways": [{"kind": "mail", "id": 5, "owner": "ada", "address": "a@example.com"}],
        "first": {"kind": "mail", "id": 6, "owner": "ada", "address": ""},
    }
    spec = field_spec(Book)
    # A field that the form hides is held like one the model leaves out.
    hides = ui.Form(Book, overrides={"/first/address": {"widget": "hidden"}})
    hidden, _ = offered(
        spec_of(hides), {"first": {"kind": "mail", "id": 1, "address": "eve"}}, initial
    )
    assert hidden["first"] == {"kind": "mail", "id": 6, "owner": "ada", "address": ""}
    # A row that changed its model keeps what both models hold unshown.
    draft, issues = offered(
        spec,
        {
            "ways": [{ROW: 0, "kind": "phone", "id": 1, "owner": "eve", "number": "1"}],
            "first": {"kind": "phone", "id": 1, "owner": "eve", "number": "2"},
        },
        initial,
    )
    assert issues == []
    assert draft["ways"] == [{"kind": "phone", "id": 5, "number": "1"}]
    assert draft["first"] == {"kind": "phone", "id": 6, "number": "2"}
    same, _ = offered(spec, {"ways": [{"kind": "mail", "id": 5, "owner": "eve"}]}, initial)
    assert same["ways"] == [{"kind": "mail"}]


def test_what_a_field_held_when_the_form_opened_passes_as_it_is() -> None:
    import enum

    class Color(enum.Enum):
        RED = "red"
        BLUE = "blue"

    class Card(BaseModel):
        color: str = "red"
        due: date = Field(date(2026, 12, 1), json_schema_extra={"min_date": "2026-12-01"})
        kind: str = ""
        size: int = 1

    form = ui.Form(
        Card,
        initial=Card(color="green", due=date(2026, 6, 1), size=12),
        overrides={
            # The members of an enum are the choices their values are.
            "/color": {"choices": list(Color)},
            "/size": {"min": 1, "max": 10},
            # A field that is hidden with a value of its own, and none held.
            "/kind": {"widget": "hidden", "default": "note"},
        },
    )
    spec = spec_of(form)
    as_opened = {"color": "green", "due": "2026-06-01", "size": 12}
    draft, issues = offered(spec, dict(as_opened), form.initial)
    assert issues == [] and draft["kind"] == ""
    assert offered(spec, {"color": "blue"}, form.initial)[1] == []
    late = offered(
        spec, {**as_opened, "due": "2026-07-01", "size": 11, "color": "pink"}, form.initial
    )[1]
    assert {i.pointer for i in late} == {"/due", "/size", "/color"}
    # With nothing held, the form's own value for the hidden field stands.
    assert offered(spec, {"kind": "mine"}, None)[0] == {"kind": "note"}
    # A number of any size is a number, and compared as the one it is.
    big = ui.Form(Card, overrides={"/size": {"max": 10**18}})
    for over in (10**18 + 1, 10**400, "1e999", float("inf")):
        assert [i.pointer for i in offered(spec_of(big), {"size": over}, None)[1]] == ["/size"]
    assert offered(spec_of(big), {"size": 10**18}, None)[1] == []


def tab_default(f: dict) -> object:
    """What the tab opens a field with, as the bundle works it out."""
    if "default" in f:
        return f["default"]
    widget = f.get("widget")
    if widget == "fieldset":
        return {x["name"]: tab_default(x) for x in f.get("fields", [])}
    if widget in ("list", "tags", "checkboxes", "multiselect", "files"):
        return []
    if widget in ("switch", "checkbox"):
        return False
    if widget == "union" and f.get("variants"):
        first = f["variants"][0]
        tag = {f["discriminator"]: first["tag"]} if f.get("discriminator") else {}
        return {**{x["name"]: tab_default(x) for x in first["fields"]}, **tag}
    return "" if f.get("required") and not f.get("clearable") and widget != "file" else None


def tab_start(form: ui.Form) -> dict:
    """The draft a tab has of a form nobody has touched."""
    wire = json.loads(json.dumps(mw.nodes.wire_value(form.wire_extra())))
    return {
        **{f["name"]: tab_default(f) for f in wire["schema"]["fields"]},
        **(wire["initial"] or {}),
    }


def test_a_form_nobody_touched_submits_what_it_opened_with() -> None:
    class Meta(BaseModel):
        id: int = Field(0, json_schema_extra={"hidden": True})
        note: str = "n"

    class Cat(BaseModel):
        kind: Literal["cat"] = "cat"
        name: str = ""
        lines: list[Line] = [Line(id=5, title="fur")]

    class Dog(BaseModel):
        kind: Literal["dog"] = "dog"
        name: str = ""

    class Doc(BaseModel):
        name: str = ""
        meta: Meta = Meta(id=5)
        maybe: Meta | None = None
        pet: Annotated[Cat | Dog, Field(discriminator="kind")] = Dog()
        lines: list[Line] = [Line(id=1, title="first")]

    class Box(BaseModel):
        lines: list[Line] = [Line(id=5, title="in")]

    class Needs(BaseModel):
        box: Box
        pet: Annotated[Cat | Dog, Field(discriminator="kind")]

    # What a form opens with is what it was given, and the name of the
    # start. A field the start leaves out is left for the tab's default.
    form = ui.Form(Doc, initial={"name": "x"})
    assert form.wire_extra()["initial"] == {"name": "x", START: started({"name": "x"})}
    # A form that was given nothing has a start too, which is nothing.
    assert ui.Form(Doc).wire_extra()["initial"] == {START: started({})}
    # The rows of a default say which rows they are, at any depth.
    spec = spec_of(ui.Form(Needs))
    assert spec["fields"][0]["fields"][0]["default"] == [{"id": 5, "title": "in", ROW: 0}]
    assert spec_of(form)["fields"][-1]["default"] == [{"id": 1, "title": "first", ROW: 0}]
    for of, expected in (
        (form, Doc(name="x")),
        (ui.Form(Doc), Doc()),
        (ui.Form(Doc, initial={}), Doc()),
        (ui.Form(Doc, initial=Doc(maybe=Meta(id=8))), Doc(maybe=Meta(id=8))),
        (ui.Form(Needs), Needs(box=Box(), pet=Cat())),
        (ui.Form(Needs, initial={}), Needs(box=Box(), pet=Cat())),
    ):
        sent, issues = offered(spec_of(of), tab_start(of), of.initial)
        assert issues == []
        # What a default holds unshown is held as well, and no mark of a
        # row or of the start is in what the model gets.
        assert of.model.model_validate(sent) == expected
        assert "@" not in json.dumps(mw.nodes.wire_value(sent))


def test_rows_given_as_something_read_once_are_rows() -> None:
    class Rows(BaseModel):
        lines: list[Line] = []

    stored = [Line(id=3, title="A"), Line(id=4, title="B")]
    form = ui.Form(Rows, initial={"lines": (line for line in stored)})
    assert form.initial == {"lines": stored}
    sent, _ = offered(spec_of(form), tab_start(form), form.initial)
    assert Rows.model_validate(sent).lines == stored


def test_what_no_widget_makes_is_not_the_tabs_to_send() -> None:
    from collections import deque

    from pydantic import Discriminator, Tag

    class A(BaseModel):
        x: int = 0

    class B(BaseModel):
        x: int = Field(0, json_schema_extra={"hidden": True})
        y: str = ""

    def which(value: object) -> str:
        return "b" if "y" in (value if isinstance(value, dict) else vars(value)) else "a"

    class Box(BaseModel):
        # Models told apart by a function, by nothing, and a model in a field
        # the form draws as text.
        told: Annotated[Annotated[A, Tag("a")] | Annotated[B, Tag("b")], Discriminator(which)]
        either: A | B = B()
        plain: B = B()
        lines: list[Line] = []

    held = Box(told=B(x=7, y="t"), either=B(x=7), plain=B(x=7), lines=[Line(id=3, title="A")])
    form = ui.Form(Box, initial=held, overrides={"/plain": {"widget": "input"}})
    sent = {
        "told": {"x": 999, "y": "typed"},
        "either": {"x": 999, "y": "typed"},
        "plain": {"x": 999, "y": "typed"},
        "lines": [{ROW: 0, "id": 999, "title": "A"}],
    }
    draft, issues = offered(spec_of(form), sent, form.initial)
    assert issues == []
    got = Box.model_validate(draft)
    # Where a field any of the models hides is concerned, it is hidden.
    assert got.told == B(x=7, y="typed")
    assert got.either == B(x=7) and got.plain == B(x=7)
    # Rows in any sequence are the rows.
    rows = ui.Form(Box, initial={"told": A(), "lines": deque([Line(id=3, title="A")])})
    draft, _ = offered(spec_of(rows), {"lines": sent["lines"]}, rows.initial)
    assert draft["lines"] == [{"id": 3, "title": "A"}]


def test_a_model_with_other_names_on_the_wire_holds_what_it_held() -> None:
    from pydantic import ConfigDict

    class Person(BaseModel):
        model_config = ConfigDict(extra="forbid")
        id: int = Field(0, alias="personId", json_schema_extra={"hidden": True})
        name: str = Field("", alias="fullName")

    form = ui.Form(Person, initial=Person(personId=4, fullName="Ada"))
    draft, issues = offered(spec_of(form), {"personId": 9, "fullName": "Ada L."}, form.initial)
    assert issues == []
    assert Person.model_validate(draft) == Person(personId=4, fullName="Ada L.")


def test_a_row_that_became_another_model_holds_nothing_the_other_showed() -> None:
    class Mail(BaseModel):
        kind: Literal["mail"] = "mail"
        id: int = Field(0, json_schema_extra={"hidden": True})
        level: int = 0

    class Phone(BaseModel):
        kind: Literal["phone"] = "phone"
        id: int = Field(0, json_schema_extra={"hidden": True})
        level: int = Field(0, json_schema_extra={"hidden": True})

    class Book(BaseModel):
        way: Annotated[Mail | Phone, Field(discriminator="kind")] = Mail()

    form = ui.Form(
        Book,
        initial={"way": {"kind": "mail", "id": 5, "level": 50}},
        overrides={"/way/level": {"max": 10}},
    )
    spec = spec_of(form)
    # What the form opened with stands, and another model starts from nothing
    # but the id both hold unshown.
    assert offered(spec, {"way": {"kind": "mail", "level": 50}}, form.initial)[1] == []
    draft, _ = offered(spec, {"way": {"kind": "phone", "level": 50}}, form.initial)
    assert draft["way"] == {"kind": "phone", "id": 5}


def test_many_rows_are_checked_against_their_choices_once() -> None:
    class Pick(BaseModel):
        color: str = ""

    class Picks(BaseModel):
        rows: list[Pick] = []

    choices = [f"c{i}" for i in range(300)]
    form = ui.Form(Picks, overrides={"/rows/color": {"choices": choices}})
    said: list[object] = []
    real = forms._said

    def counted(value: object) -> str:
        said.append(value)
        return real(value)

    forms._said = counted  # type: ignore[assignment]
    try:
        rows = [{"color": "c1"}] * 1000
        assert offered(spec_of(form), {"rows": rows}, None)[1] == []
    finally:
        forms._said = real
    # Each row says its own value and the one it held, and the choices are
    # said once.
    assert len(said) <= 2 * len(rows) + len(choices)


async def test_a_submit_is_held_to_the_form_on_the_page_and_so_is_an_answer(
    tmp_path: Path,
) -> None:
    from millwork.testing import TestApp

    got: list[object] = []
    app = mw.App("t", public=None, bundle_dir=tmp_path)

    async def ask(s: mw.Session, _: object) -> None:
        got.append(await s.ask(ui.Dialog(account_form(), title="Account")))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            account_form(on_submit=lambda s, v: got.append(v)),
            ui.Button("ask", key="ask", on_click=ask),
        )

    forged = {"id": 1, "name": "Mallory", "plan": "enterprise", "is_admin": True, "seats": 5000}
    async with TestApp(app).open("/") as page:
        await page.submit("f", forged)
        assert got == []
        assert {i["pointer"] for i in page.commands[-1].args["issues"]} == {"/plan", "/seats"}
        await page.submit("f", {**forged, "plan": "team", "seats": 5})
        assert got.pop() == Account(id=7, name="Mallory", plan="team", seats=5, note="kept")
        # A test's rows are the form's rows in their order, and more are new.
        lines = [{"title": "A"}, {"id": 9, "title": "B"}, {"id": 9, "title": "C"}]
        await page.submit("f", {"name": "Ada", "lines": lines})
        assert got.pop().lines == [Line(id=3, title="A"), Line(id=4, title="B"), Line(title="C")]
        # A draft that lost its first row says which row the other one was.
        await page.submit("f", {"name": "Ada", "lines": [{ROW: 1, "title": "B"}]})
        assert got.pop().lines == [Line(id=4, title="B")]
        await page.click("ask")
        asked = next(f for f in page.find_all(ui.Form) if "@ask:" in f.id)
        await page.submit(asked, forged)
        assert got == []
        await page.submit(asked, {**forged, "plan": "free", "seats": 2})
        assert got.pop() == Account(id=7, name="Mallory", seats=2, note="kept")


async def test_a_draft_is_of_the_start_it_was_made_from(tmp_path: Path) -> None:
    from millwork.session import STARTS_KEPT
    from millwork.testing import TestApp

    class Rows(BaseModel):
        owner: int = Field(0, json_schema_extra={"hidden": True})
        lines: list[Line] = []

    class State(BaseModel):
        owner: int = 1
        lines: list[Line] = [Line(id=1, title="A"), Line(id=2, title="B")]

    got: list[Rows] = []
    app = mw.App("t", public=None, bundle_dir=tmp_path, state=State)

    def drop(s: mw.Session, _: object) -> None:
        # In place, as a page does that holds its rows in a list of its own.
        del s.state.lines[0]
        s.refresh()

    def turn(s: mw.Session, _: object) -> None:
        s.state.owner += 1

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                Rows,
                key="f",
                initial={"owner": s.state.owner, "lines": s.state.lines},
                on_submit=lambda s, v: got.append(v),
            ),
            ui.Button("drop", key="drop", on_click=drop),
            ui.Button("turn", key="turn", on_click=turn),
        )

    def on_the_wire(page: object) -> dict:
        opened = page.session.tree.nodes[page.find("f").id].props["initial"]  # type: ignore[attr-defined]
        return json.loads(json.dumps(opened))

    async with TestApp(app).open("/") as page:
        # A person is editing both rows when the page draws the form again
        # without the first one.
        draft = on_the_wire(page)
        draft["lines"][0]["title"] = "A edited"
        draft["lines"][1]["title"] = "B edited"
        await page.click("drop")
        assert on_the_wire(page)[START] != draft[START]
        assert page.find("f").props["initial"] == {"owner": 1, "lines": [{"id": 2, "title": "B"}]}
        # Their rows are the rows they were editing.
        await page.event("f", "submit", draft)
        assert got.pop().lines == [Line(id=1, title="A edited"), Line(id=2, title="B edited")]
        # A draft that names no start is of the form as it is.
        await page.event("f", "submit", {"owner": 9, "lines": [{ROW: 0, "id": 9, "title": "x"}]})
        assert got.pop() == Rows(owner=1, lines=[Line(id=2, title="x")])
        # A start that was used stays, however often the form is drawn anew.
        for _ in range(STARTS_KEPT + 2):
            await page.click("turn")
            await page.event("f", "submit", draft)
            assert got.pop().owner == 1
        # One that was left for that long is not kept, and its draft is
        # refused whole.
        kept = on_the_wire(page)
        for _ in range(STARTS_KEPT):
            await page.click("turn")
        await page.event("f", "submit", kept)
        assert got == []
        refused = page.commands[-1]
        assert refused.name == "form_issues" and refused.args["issues"][0]["pointer"] == ""
        assert "Load the page again" in refused.args["issues"][0]["message"]
        # As is one that makes a start up.
        await page.event("f", "submit", {**draft, START: "0" * 16})
        assert got == [] and page.commands[-1].args["issues"][0]["code"] == "form_changed"


async def test_a_test_submits_a_model_by_the_names_its_form_has(tmp_path: Path) -> None:
    from pydantic import AliasChoices, ConfigDict
    from pydantic.alias_generators import to_camel

    from millwork.testing import TestApp

    class Person(BaseModel):
        model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)
        row_id: int = Field(0, json_schema_extra={"hidden": True})
        full_name: str = ""

    class Other(BaseModel):
        row_id: int = Field(0, validation_alias="rowId", json_schema_extra={"hidden": True})
        code: int = Field(
            0, validation_alias=AliasChoices("theCode", "code"), json_schema_extra={"hidden": True}
        )
        name: str = ""

    got: list[BaseModel] = []
    app = mw.App("t", public=None, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        take = lambda s, v: got.append(v)  # noqa: E731
        return ui.Page(
            ui.Form(Person, key="p", initial=Person(row_id=7, full_name="Ada"), on_submit=take),
            ui.Form(Other, key="o", initial=Other(rowId=7, theCode=3, name="a"), on_submit=take),
        )

    async with TestApp(app).open("/") as page:
        await page.submit("p", Person(row_id=9, full_name="Ann"))
        assert got.pop() == Person(row_id=7, full_name="Ann")
        await page.submit("o", {"rowId": 9, "theCode": 9, "name": "b"})
        assert got.pop() == Other(rowId=7, theCode=3, name="b")


async def test_what_a_form_opened_with_is_its_own_page_and_its_own_start(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    class Rows(BaseModel):
        owner: int = Field(0, json_schema_extra={"hidden": True})
        lines: list[Line] = [Line(id=7, title="d")]

    class State(BaseModel):
        loaded: bool = False

    got: list[Rows] = []
    app = mw.App("t", public=None, bundle_dir=tmp_path, state=State)

    def load(s: mw.Session, _: object) -> None:
        s.state.loaded = True

    def form(initial: object) -> ui.Form:
        return ui.Form(Rows, key="f", initial=initial, on_submit=lambda s, v: got.append(v))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        given = {"owner": 1, "lines": [Line(id=100, title="x")]} if s.state.loaded else None
        return ui.Page(form(given), ui.Button("load", key="load", on_click=load))

    @app.page("/other")
    def other(s: mw.Session) -> ui.Component:
        return ui.Page(form({"owner": 2, "lines": []}))

    def on_the_wire(page: object) -> dict:
        drawn = page.session.tree.nodes[page.find("f").id]  # type: ignore[attr-defined]
        return json.loads(json.dumps(drawn.props))

    async with TestApp(app).open("/") as page:
        # A form that was given nothing opens with its defaults, and a test
        # reads it as the page gave it.
        assert page.find("f").props["initial"] is None
        assert "@" not in json.dumps(page.find("f").props["schema"])
        wire = on_the_wire(page)
        draft = {"lines": wire["schema"]["fields"][0]["default"], **wire["initial"]}
        draft["lines"][0]["title"] = "d edited"
        # The page gives the form a record while the default is being edited.
        await page.click("load")
        await page.event("f", "submit", draft)
        assert got.pop() == Rows(lines=[Line(id=7, title="d edited")])
        # What a list was sent that is no list is the model's to refuse, and
        # nothing of the form's own comes back in its place.
        await page.event("f", "submit", {**on_the_wire(page)["initial"], "lines": {"x": 1}})
        assert got == [] and page.commands[-1].args["issues"][0]["pointer"] == "/lines"
        # On another page a form of the same key has starts of its own.
        loaded = on_the_wire(page)["initial"]
        await page.navigate("/other")
        await page.event("f", "submit", loaded)
        assert got == [] and page.commands[-1].args["issues"][0]["code"] == "form_changed"
        await page.submit("f", {"owner": 1, "lines": []})
        assert got.pop() == Rows(owner=2, lines=[])


async def test_a_file_a_form_opens_with_comes_back_with_it() -> None:
    class Item(BaseModel):
        name: str = ""
        receipt: mw.FileRef | None = None
        photos: list[mw.FileRef] = []

    app = mw.App("files", public=None)
    held: dict[str, Any] = {}
    gone = {"id": "gone", "name": "old.txt", "size": 3, "mime": "text/plain"}
    got: list[Item] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        if not held:
            held["it"] = s.files.add(b"one", name="one.txt")
            held["other"] = s.files.add(b"two", name="two.txt")
        opened = {"receipt": held["it"], "photos": [held["it"]]}
        return ui.Page(
            ui.Form(Item, key="a", initial=Item(**opened), on_submit=lambda s, v: got.append(v)),
            ui.Form(Item, key="b", initial=opened, on_submit=lambda s, v: got.append(v)),
            ui.Form(Item, key="c", initial={"receipt": gone}, on_submit=lambda s, v: got.append(v)),
        )

    async with TestApp(app).open("/") as page:
        sent = held["it"].model_dump(mode="json", include={"id", "name", "size", "mime"})
        for form in ("a", "b"):
            await page.submit(form, {"name": "x", "receipt": sent, "photos": [sent]})
            assert page.issues() == []
            assert got[-1].receipt == held["it"] and got[-1].photos == [held["it"]]
        # One that was written out, and that the session has no longer.
        await page.submit("c", {"name": "x", "receipt": gone, "photos": []})
        assert page.issues() == [] and got[-1].receipt is None
        # Another file of the session is not the form's to hand out.
        other = {**sent, "id": held["other"].id}
        await page.submit("a", {"name": "x", "receipt": other, "photos": []})
        assert got[-1].receipt is None


async def test_a_choice_that_was_not_made_is_asked_for() -> None:
    class Part(BaseModel):
        category: str
        shelf: str = ""

    app = mw.App("parts", public=None)
    got: list[Part] = []
    choices = {"choices": ["Brakes", "Wheels"]}

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            *(
                ui.Form(
                    Part,
                    key=widget,
                    overrides={"/category": {**choices, "widget": widget}, "/shelf": choices},
                    on_submit=lambda s, v: got.append(v),
                )
                for widget in ("select", "radio", "toggle")
            )
        )

    async with TestApp(app).open("/") as page:
        for widget in ("select", "radio", "toggle"):
            await page.submit(widget, {"category": "", "shelf": ""})
            assert page.issues() == [("/category", "This is required.")]
            await page.submit(widget, {"category": "Wheels", "shelf": ""})
            assert page.issues() == []
    # The one that is empty by itself may stay so.
    assert [p.shelf for p in got] == ["", "", ""]


async def test_a_text_field_with_a_star_does_not_take_an_empty_text() -> None:
    class Contact(BaseModel):
        phone: str

    class Person(BaseModel):
        name: str
        nick: str = ""
        born: str | None = None
        note: str
        contacts: list[Contact] = []

    app = mw.App("people", public=None)
    got: list[Person] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(
            ui.Form(
                Person,
                key="form",
                # What it opened with makes no difference to the star.
                initial={"name": ""},
                overrides={"/note": {"widget": "textarea", "required": False}},
                on_submit=lambda s, person: got.append(person),
            )
        )

    empty = {"name": "", "nick": "", "born": None, "note": ""}
    async with TestApp(app).open("/") as page:
        await page.submit("form", {**empty, "contacts": [{"phone": ""}]})
        assert page.issues() == [
            ("/name", "This is required."),
            ("/contacts/0/phone", "This is required."),
        ]
        assert got == []
        await page.submit("form", {**empty, "name": "Ada", "contacts": [{"phone": "1"}]})
        assert page.issues() == []
    assert [(p.name, p.nick, p.note) for p in got] == [("Ada", "", "")]


def test_a_star_is_at_what_has_to_be_filled_in() -> None:
    class Every(BaseModel):
        text: str
        text_with_default: str = ""
        text_that_starts_empty: str = Field("", min_length=1)
        maybe: str | None
        number: int
        yes: bool
        tags: list[str]
        tags_at_least_one: list[str] = Field(min_length=1)
        tags_that_start_empty: list[str] = Field([], min_length=1)
        slide: int = Field(ge=0, le=9)
        buttons: bool
        asked_for: list[str] = []
        left: str

    given = {
        "/slide": {"widget": "slider"},
        "/buttons": {"widget": "toggle", "choices": [(True, "Yes"), (False, "No")]},
        "/asked_for": {"required": True},
        "/left": {"required": False},
    }
    fields = ui.Form(Every, overrides=given).wire_extra()["schema"]["fields"]
    assert {f["name"] for f in fields if f["required"]} == {
        *("text", "text_that_starts_empty", "number", "tags_at_least_one"),
        *("tags_that_start_empty", "buttons", "asked_for"),
    }


def test_a_decimal_is_a_number_unless_the_app_says_otherwise() -> None:
    def only(kind: str) -> Any:
        def change(schema: dict[str, Any]) -> None:
            schema.pop("anyOf", None)
            schema["type"] = kind

        return change

    class Prices(BaseModel):
        plain: Decimal = Decimal("1.50")
        some: list[Decimal] = []
        number: Decimal = Field(Decimal(1), json_schema_extra=only("number"))
        text: Decimal = Field(Decimal(1), json_schema_extra=only("string"))
        other: float | str = 1.0
        named: str = Field("", json_schema_extra={"decimal": True})

    widgets = {f["name"]: f["widget"] for f in field_spec(Prices)["fields"]}
    assert widgets == {
        "plain": "number",
        "some": "tags",
        "number": "number",
        "text": "input",
        "other": "input",
        "named": "input",
    }


async def test_a_secret_is_the_one_that_is_held_now() -> None:
    class Hook(BaseModel):
        kind: Literal["hook"] = "hook"
        token: SecretStr = SecretStr("")

    class Slack(BaseModel):
        kind: Literal["slack"] = "slack"
        token: SecretStr = SecretStr("")

    class Settings(BaseModel):
        host: str = ""
        key: SecretStr
        spare: SecretStr = SecretStr("from the model")
        to: list[Annotated[Hook | Slack, Field(discriminator="kind")]] = []

    app = mw.App("settings", public=None)
    stored = [Settings(host="a", key=SecretStr("old"), to=[Hook(token=SecretStr("abc"))])]

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        def store(s: mw.Session, settings: Settings) -> None:
            stored[0] = settings

        held = {"host": stored[0].host, "key": stored[0].key, "to": stored[0].to}
        return ui.Page(ui.Form(Settings, key="form", initial=held, on_submit=store))

    def secrets() -> list[str]:
        now = stored[0]
        return [s.get_secret_value() for s in (now.key, now.spare, *(t.token for t in now.to))]

    stars = str(SecretStr("x"))
    async with TestApp(app).open("/") as page:
        start = page.tree["root/form"].props["initial"]
        row = {**start["to"][0], "token": stars}
        rest = {"spare": stars, "@start": start["@start"]}
        await page.submit("form", {"host": "a", "key": "new", "to": [row], **rest})
        assert secrets() == ["new", "from the model", "abc"]
        # To a tab one secret is as another, and it is the last one that stays.
        await page.submit("form", {"host": "b", "key": stars, "to": [row], **rest})
        assert stored[0].host == "b" and secrets() == ["new", "from the model", "abc"]
        # Nor does a row lose it when it becomes another kind.
        other = {**row, "kind": "slack"}
        await page.submit("form", {"host": "b", "key": stars, "to": [other], **rest})
        assert isinstance(stored[0].to[0], Slack) and secrets()[2] == "abc"


def test_an_issue_in_a_union_by_numbers_stands_at_its_field() -> None:
    class Circle(BaseModel):
        kind: Literal[1] = 1
        size: int = Field(1, le=10)

    class Square(BaseModel):
        kind: Literal[2] = 2
        size: int = Field(1, le=10)

    class Drawing(BaseModel):
        shape: Annotated[Circle | Square, Field(discriminator="kind")]
        more: list[Annotated[Circle | Square, Field(discriminator="kind")]] = []

    wrong = {"kind": 2, "size": 99}
    _, issues = validate(Drawing, {"shape": wrong, "more": [{"kind": 1}, wrong]})
    assert [i.pointer for i in issues] == ["/shape/size", "/more/1/size"]

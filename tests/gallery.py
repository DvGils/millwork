"""One of every component, drawn in a browser: as it is, and with each of its
options another way.

A component that is new is in here by itself, since the catalog is read off
``millwork.ui``. One that cannot be drawn with nothing gets what it needs in
``DRAWN_WITH``, and an option whose other values its type does not give gets
them in ``GIVEN``."""

from __future__ import annotations

import asyncio
import inspect
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal, Union, get_args, get_origin

from browser import Page
from pydantic import BaseModel

import millwork as mw
from millwork import ui
from millwork.nodes import Component
from millwork.theme import Theme

ROWS = [
    {"id": 1, "x": "Mon", "y": 1200.5, "z": 3, "by": "a"},
    {"id": 2, "x": "Tue", "y": 340.25, "z": 5, "by": "b"},
    {"id": 3, "x": "Wed", "y": 60.75, "z": 8, "by": "a"},
]
CHOICES = [
    ui.Option(value="a", label="Ash"),
    ui.Option(value="b", label="Birch"),
    ui.Option(value="c", label="Cedar"),
]
ITEMS = [ui.MenuItem(id="r", label="Rename"), ui.MenuItem(id="d", label="Delete")]
PICTURE = "/public/picture.svg"
# On a site that no name server knows, so nothing is asked of anyone.
ELSEWHERE_PICTURE = "https://nowhere.invalid/one.png"
MANY = [{"id": n, "x": f"day {n}", "y": 10 * n} for n in range(1, 13)]


class Plant(BaseModel):
    name: str = "Fern"
    pots: int = 1


def boxes() -> list[Component]:
    return [ui.Text("One"), ui.Text("Two lines\nof text", variant="title"), ui.Text("Three")]


def nothing(*_: Any) -> None:
    return None


Make = Callable[..., Component]


def made(kind: type[Component], *children: Any, **always: Any) -> Make:
    """How a component is drawn, with what it cannot do without."""

    def make(**changes: Any) -> Component:
        inside = changes.pop("children", children)
        return kind(*inside, **{**always, **changes})

    return make


CHART: dict[str, Any] = {"rows": ROWS, "x": "x", "y": "y"}
# What a component is drawn with where nothing at all would not do, or would
# not show what its options are for.
DRAWN_WITH: dict[str, Callable[[], Make]] = {
    "Accordion": lambda: made(
        ui.Accordion,
        ui.AccordionItem(ui.Text("One"), id="a", title="A"),
        ui.AccordionItem(ui.Text("Two"), id="b", title="B"),
    ),
    "Alert": lambda: made(ui.Alert, title="Title", description="Text"),
    "AreaChart": lambda: made(ui.AreaChart, **CHART),
    "BarChart": lambda: made(ui.BarChart, **CHART),
    "LineChart": lambda: made(ui.LineChart, **CHART),
    "PieChart": lambda: made(ui.PieChart, **CHART),
    "Badge": lambda: made(ui.Badge, label="Badge"),
    "Button": lambda: made(ui.Button, label="Press", on_click=nothing),
    "Card": lambda: made(ui.Card, ui.Text("In the card")),
    "Checkbox": lambda: made(ui.Checkbox, label="Check"),
    "CheckboxGroup": lambda: made(ui.CheckboxGroup, options=CHOICES),
    "Code": lambda: made(ui.Code, content="for x in range(3):\n    print(x)" + " # long" * 60),
    "Collapsible": lambda: made(ui.Collapsible, ui.Text("Inside"), title="Title"),
    "Combobox": lambda: made(ui.Combobox, options=CHOICES),
    "Download": lambda: made(ui.Download, filename="a.txt", content="a"),
    "DropdownMenu": lambda: made(ui.DropdownMenu, trigger=ui.Button("Menu"), items=ITEMS),
    "Empty": lambda: made(ui.Empty, title="Nothing"),
    "Field": lambda: made(ui.Field, ui.Input(), label="Label"),
    "FileCard": lambda: made(ui.FileCard, name="notes.txt", on_action=nothing),
    "FileUpload": lambda: made(ui.FileUpload, on_upload=nothing),
    "Form": lambda: made(ui.Form, model=Plant, on_submit=nothing),
    "Grid": lambda: made(ui.Grid, *boxes()),
    "Icon": lambda: made(ui.Icon, name="plus"),
    "Image": lambda: made(ui.Image, src=PICTURE),
    "Input": lambda: made(ui.Input),
    "Kbd": lambda: made(ui.Kbd, keys=["Ctrl", "K"]),
    "Link": lambda: made(ui.Link, label="Link", href="/"),
    "Markdown": lambda: made(ui.Markdown, content=f"# Head\n\nText ![one]({PICTURE})\n\nMore"),
    "MultiSelect": lambda: made(ui.MultiSelect, options=CHOICES),
    "Pdf": lambda: made(ui.Pdf, src="/public/none.pdf"),
    "Progress": lambda: made(ui.Progress, value=0.4),
    "RadioGroup": lambda: made(ui.RadioGroup, options=CHOICES),
    "Row": lambda: made(ui.Row, *boxes()),
    "ScrollArea": lambda: made(ui.ScrollArea, *[ui.Text(f"Line {n}") for n in range(40)]),
    "Select": lambda: made(ui.Select, options=CHOICES),
    "SidebarGroup": lambda: made(ui.SidebarGroup, ui.Link(label="Link", href="/"), label="Label"),
    "Skeleton": lambda: made(ui.Skeleton),
    "Slider": lambda: made(ui.Slider),
    "Sortable": lambda: made(
        ui.Sortable, ui.Text("One", key="1"), ui.Text("Two", key="2"), on_move=nothing
    ),
    "Split": lambda: made(ui.Split, ui.Text("Left"), ui.Text("Right"), cls="h-40"),
    "Stack": lambda: made(ui.Stack, *boxes(), cls="h-64"),
    "Stat": lambda: made(ui.Stat, label="Label", value="12"),
    "Steps": lambda: made(ui.Steps, items=["One", "Two"]),
    "Switch": lambda: made(ui.Switch, label="Switch"),
    "Tabs": lambda: made(
        ui.Tabs,
        ui.Tab(ui.Text("One"), id="a", label="A"),
        ui.Tab(ui.Text("Two"), id="b", label="B"),
    ),
    "Table": lambda: made(ui.Table, rows=ROWS),
    "Text": lambda: made(ui.Text, content="Some words. " * 40),
    "Textarea": lambda: made(ui.Textarea),
    "ToggleGroup": lambda: made(ui.ToggleGroup, options=CHOICES),
    "Tooltip": lambda: made(ui.Tooltip, ui.Button("Over"), content="Tip"),
}


def in_tabs(**changes: Any) -> Component:
    tab = ui.Tab(ui.Text("One"), **{"id": "a", "label": "A", **changes})
    return ui.Tabs(tab, ui.Tab(id="z", label="Z"))


def in_an_accordion(**changes: Any) -> Component:
    item = ui.AccordionItem(ui.Text("One"), **{"id": "a", "title": "A", **changes})
    return ui.Accordion(item, default=["a"])


DRAWN_WITH["Tab"] = lambda: in_tabs
DRAWN_WITH["AccordionItem"] = lambda: in_an_accordion

# What stands over the page or around it, so that one is drawn at a time and
# the whole window is looked at.
ALONE: dict[str, Make] = {
    "Dialog": made(ui.Dialog, ui.Text("In the dialog"), open=True),
    "Sheet": made(ui.Sheet, ui.Text("In the sheet"), open=True),
    "Floating": made(ui.Floating, ui.Card(ui.Text("Floats"))),
    "Assistant": made(ui.Assistant, ui.Text("Assists")),
    "Sidebar": made(ui.Sidebar, ui.Link(label="Link", href="/", icon="plus")),
    "Header": made(ui.Header, title="Title"),
    "Page": made(ui.Page, ui.Text("One"), ui.Text("Two")),
    "Chat": made(ui.Chat, key="chat", cls="h-[40rem]", on_message=nothing),
}

# The other values an option is given, where its type does not say enough.
CHARTS = ("AreaChart", "BarChart", "LineChart")
CHOOSE = ("CheckboxGroup", "Combobox", "MultiSelect", "RadioGroup", "Select", "ToggleGroup")
GIVEN: dict[str, list[Any]] = {
    "Chat.suggestions": [["Tell me more"]],
    "Chat.avatar": [PICTURE],
    "Chat.attachments": [ui.Accept(max_files=2)],
    "Chat.actions": [[ui.Action(id="a", label="Keep")]],
    "Chat.tools": [[ui.Button("Tool")]],
    **{f"{c}.format": ["percent", "currency"] for c in ("AreaChart", "LineChart", "PieChart")},
    **{f"{c}.legend": [False] for c in (*CHARTS, "PieChart")},
    "BarChart.format": ["integer", "percent", "currency"],
    "Checkbox.checked": [True],
    "Checkbox.default_checked": [True],
    "Switch.checked": [True],
    "Switch.default_checked": [True],
    "Collapsible.open": [True],
    "Collapsible.default_open": [True],
    "Dialog.open": [False],
    "Sheet.open": [False],
    "Sidebar.open": [False],
    "Sidebar.default_open": [False],
    "SidebarGroup.open": [False],
    "SidebarGroup.default_open": [False],
    "Alert.tone": ["muted", "primary", "accent", "success", "warning", "destructive"],
    "Badge.tone": ["muted", "success", "warning", "destructive"],
    **{f"{c}.rows": [ROWS[:2]] for c in (*CHARTS, "PieChart", "Table")},
    **{f"{c}.x": ["by"] for c in (*CHARTS, "PieChart")},
    **{f"{c}.y": [["y", "z"], "z"] for c in CHARTS},
    **{f"{c}.by": ["by"] for c in CHARTS},
    **{f"{c}.emphasis": ["z"] for c in CHARTS},
    **{f"{c}.colors": [{"y": 4}] for c in CHARTS},
    **{f"{c}.y_range": [(0, 5000)] for c in ("AreaChart", "LineChart")},
    **{f"{c}.options": [CHOICES[:1]] for c in CHOOSE},
    "PieChart.y": ["z"],
    "PieChart.colors": [{"Mon": 4}],
    "Button.href": ["/there"],
    "Link.href": ["/there"],
    "Image.src": ["/public/star.svg"],
    "Pdf.src": ["/public/other.pdf"],
    "Icon.name": ["star"],
    "Code.language": ["python"],
    "DatePicker.min": ["2026-03-10"],
    "DatePicker.max": ["2026-03-20"],
    "DropdownMenu.items": [ITEMS[:1]],
    "FileCard.actions": [ITEMS],
    "FileCard.kind": ["image"],
    "Split.min_sizes": [[30, 30]],
    "Text.align": ["center", "right"],
    "Accordion.value": [["b"]],
    "Accordion.default": [["b"]],
    "Alert.actions": [[ui.Button("Do")]],
    "Assistant.open": [True],
    "Assistant.default_open": [True],
    "Card.footer": [ui.Text("Foot")],
    "CheckboxGroup.value": [["b"]],
    "CheckboxGroup.default": [["b"]],
    "ColorPicker.value": ["#ff0000"],
    "ColorPicker.default": ["#ff0000"],
    "ColorPicker.swatches": [["#ff0000", "#00ff00"]],
    "Combobox.value": ["b"],
    "Combobox.default": ["b"],
    "DatePicker.value": ["2026-03-04"],
    "DatePicker.default": ["2026-03-04"],
    "Dialog.footer": [ui.Text("Foot")],
    "DropdownMenu.trigger": [ui.Button("Other")],
    "Empty.action": [ui.Button("Do")],
    "FileCard.url": ["/public/none.txt"],
    "FileUpload.accept": [[".pdf"]],
    "Form.initial": [{"name": "Moss"}],
    "Form.fields": [["name"]],
    "Form.labels": [{"name": {"label": "Other"}}],
    "Form.overrides": [{"/pots": {"widget": "slider", "min": 0, "max": 5}}],
    "Form.issues": [[ui.Issue(pointer="/name", message="Wrong")]] if hasattr(ui, "Issue") else [],
    "Form.layout": ["horizontal", 2],
    "Form.model": [],
    "Grid.columns": [3, {"sm": 1, "lg": 4}],
    "Header.links": [[ui.Link(label="There", href="/there")]],
    "Kbd.keys": [["Esc"]],
    "MultiSelect.value": [["b"]],
    "MultiSelect.max": [1],
    "MultiSelect.default": [["b"]],
    "Page.header": [ui.Header(title="Title")],
    "Page.max_width": ["20rem"],
    "RadioGroup.value": ["b"],
    "RadioGroup.default": ["b"],
    "Select.value": ["b"],
    "Select.default": ["b"],
    "Sidebar.width": ["30rem"],
    "Slider.marks": [[0, 50, 100], {0: "Low", 100: "High"}],
    "Split.sizes": [[20, 80]],
    "Split.collapsible": [True, [True, False]],
    "Stat.trend": [[1, 3, 2]],
    "Steps.items": [["Three"]],
    "Tabs.value": ["b"],
    "Tabs.default": ["b"],
    "ToggleGroup.value": ["b"],
    "ToggleGroup.default": ["b"],
    "Table.columns": [[ui.Column(key="x")]],
    "Table.height": [80, "5rem"],
    "Table.default_sort": [[("y", "asc")]],
    "Table.page_size": [2],
    "Table.row_actions": [ITEMS],
    "Table.selected": [[2]],
    "ScrollArea.height": ["6rem"],
    "Code.max_height": ["1.5rem"],
    "Pdf.height": ["10rem"],
}
# What an option needs beside it to have something to do.
SPLIT_BY: dict[str, Any] = {"by": "by"}
BESIDE: dict[str, dict[str, Any]] = {
    **{f"{c}.format": {"labels": True} for c in CHARTS},
    **{f"{c}.legend": SPLIT_BY for c in CHARTS},
    **{f"{c}.emphasis": {"y": ["y", "z"]} for c in CHARTS},
    "AreaChart.stacked": SPLIT_BY,
    "BarChart.stacked": SPLIT_BY,
    "PieChart.center": {"donut": True},
    "PieChart.other": {"rows": MANY},
    "Button.icon_position": {"icon": "plus"},
    "Assistant.title": {"default_open": True},
    "Button.href": {"on_click": None},
    "Button.target": {"href": "/", "on_click": None},
    "DropdownMenu.align": {"cls": "ml-96 w-20"},
    "Card.tooltip": {"title": "Title"},
    "Chat.assistant_name": {"names": True},
    "Chat.welcome": {"key": "empty"},
    "Chat.suggestions": {"key": "empty"},
    "Chat.actions": {"on_action": nothing},
    "ColorPicker.clearable": {"value": "#ff0000"},
    "Combobox.clearable": {"value": "a"},
    "DatePicker.clearable": {"value": "2026-03-04"},
    "DatePicker.min": {"value": "2026-03-14"},
    "DatePicker.max": {"value": "2026-03-14"},
    "DatePicker.range": {"value": ["2026-03-04", "2026-03-09"]},
    "MultiSelect.max": {"value": ["a"]},
    "Markdown.images": {"content": f"![one]({ELSEWHERE_PICTURE})"},
    "ScrollArea.stick_to_end": {"height": "6rem"},
    "Select.clearable": {"value": "a"},
    "Sidebar.collapsible": {"default_open": False},
    "Stat.delta_format": {"delta": 0.2},
    "Stat.good": {"delta": 0.2},
    "Sortable.empty": {"children": ()},
    "Steps.compact": {"items": [mw.Step(id="a", label="A", status="running", lines=["One"])]},
    "Table.empty": {"rows": []},
    "Table.default_sort": {"columns": [ui.Column(key="x"), ui.Column(key="y")]},
    "Table.selected": {"selection": "rows"},
    "Text.truncate": {"cls": "w-40"},
    "Textarea.autosize": {"value": "One\nTwo\nThree\nFour\nFive\nSix"},
}

# What is pressed or pointed at to open what a component keeps closed.
OPENS = dict.fromkeys(
    ("Button", "ColorPicker", "Combobox", "DatePicker", "DropdownMenu", "Select", "Tooltip"),
    ":is(button, input, [role=combobox])",
)
OPENS["PieChart"] = "path"
OPENS["MultiSelect"] = "input"

# What an option needs around it: a place with more room than it fills.
WITHIN: dict[str, Callable[[Component], Component]] = {
    f"{name}.{option}": lambda inside: ui.Stack(inside, ui.Text("Under"), cls="h-96")
    for name, option in (("Stack", "grow"), ("Stack", "fill"), ("Table", "fill"))
}

SAID = [
    {
        "id": "1",
        "role": "user",
        "parts": [{"type": "text", "text": "Hello"}],
        "metadata": {"at": 1772618400.0},
    },
    {
        "id": "2",
        "role": "assistant",
        "parts": [
            {
                "type": "tool-look",
                "toolCallId": "c",
                "state": "output-available",
                "input": {},
                "output": "found",
                "took": 3.0,
            },
            {"type": "text", "text": f"Hi ![one]({ELSEWHERE_PICTURE}) ![two]({PICTURE})"},
        ],
        "metadata": {"at": 1772618405.0, "took": 4.0},
    },
]
# What these show is somewhere else: a component of the app's own, a part
# that is built late, and what a chat or a login page puts in place.
NOT_HERE = {"Custom", "Lazy", "SignIn", "DragHandle"}


def options(kind: type[Component]) -> Iterator[str]:
    for name, field in kind.model_fields.items():
        if name in ("children", "key", "hidden"):
            continue
        if name.startswith("on_") or "Callable" in str(field.annotation):
            continue
        yield name


def others(name: str, option: str, annotation: Any, default: Any) -> list[Any]:
    """The values of an option that are not the one it has."""
    given = GIVEN.get(f"{name}.{option}")
    if given is not None:
        return given
    if option == "cls":
        return ["border-4 border-red-500"]
    if "icon" in option and option != "icon_position":
        return ["star"]
    found: list[Any] = []
    for kind in kinds(annotation):
        if get_origin(kind) is Literal:
            # A tone that is not given is the default one.
            found += [v for v in get_args(kind) if v not in (default, "default")]
        elif kind is bool:
            found += [v for v in (True, False) if v is not default]
        elif kind is int:
            found.append((default or 3) + 4)
        elif kind is float:
            found.append((default or 3) + 0.25)
        elif kind is str:
            found.append("Other words")
    return found


def kinds(annotation: Any) -> list[Any]:
    if get_origin(annotation) in (Union, types.UnionType):
        return [k for a in get_args(annotation) for k in kinds(a)]
    return [] if annotation is type(None) else [annotation]


CATALOG: dict[str, type[Component]] = {
    name: kind
    for name in sorted(dir(ui))
    if inspect.isclass(kind := getattr(ui, name))
    and issubclass(kind, Component)
    and kind is not Component
    and not name.startswith("_")
}

# What a browser makes of a part of the page, in words: for each element its
# text, what it says of itself, and how it looks and where it is.
LOOK = """(root) => {
  const said = ["alt", "title", "placeholder", "href", "target", "type", "value", "disabled",
    "readonly", "autofocus", "maxlength", "min", "max", "step", "accept", "multiple", "rows",
    "spellcheck", "role", "src", "tabindex", "open", "form", "download", "rel", "inputmode"];
  const looks = ["display", "visibility", "opacity", "color", "backgroundColor", "backgroundImage",
    "fontSize", "fontWeight", "fontFamily", "fontStyle", "lineHeight", "letterSpacing", "textAlign",
    "textDecorationLine", "textOverflow", "whiteSpace", "borderTopWidth", "borderRightWidth",
    "borderBottomWidth", "borderLeftWidth", "borderTopColor", "borderStyle", "borderTopLeftRadius",
    "boxShadow", "paddingTop", "paddingLeft", "overflowX", "overflowY", "position", "objectFit",
    "cursor", "pointerEvents", "transform", "fill", "stroke", "flexWrap", "resize",
    "strokeDasharray"];
  // What holds a component has no box of its own.
  const held = getComputedStyle(root).display === "contents" ? root.firstElementChild : root;
  const base = held.getBoundingClientRect();
  const out = [];
  for (const el of [root, ...root.querySelectorAll("*")]) {
    if (el.tagName === "SCRIPT" || el.tagName === "STYLE") continue;
    const own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join("|");
    const says = said.filter((a) => el.hasAttribute(a)).map((a) => a + "=" + el.getAttribute(a));
    for (const a of el.getAttributeNames())
      if (a.startsWith("aria-") && !/(edby|controls|owns|activedescendant)$/.test(a))
        says.push(a + "=" + el.getAttribute(a));
    if ("value" in el && el.tagName !== "LI") says.push("holds=" + el.value);
    if (el === document.activeElement) says.push("focused");
    const css = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    // Nor has one nobody sees, such as the input a checkbox keeps its value in.
    const box = [r.left - base.left, r.top - base.top, r.width, r.height];
    const at = r.width <= 1 && r.height <= 1 ? "" : box.map((n) => Math.round(n)).join(",");
    const d = el.tagName === "path" ? el.getAttribute("d") : "";
    const look = looks.map((k) => css[k]).join(";");
    out.push([el.tagName, own, says.join(";"), at, d, el.scrollTop, look].join("~"));
  }
  return out.join("\\n");
}"""


# The words on a part of the page: what is written and what is said of it.
WORDS = """(root) => {
  const said = ["aria-label", "aria-roledescription", "aria-valuetext", "aria-description",
    "title", "placeholder", "alt"];
  const found = [];
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const at = walk.currentNode.parentElement;
    if (at && !at.closest("script, style, noscript")) found.push(walk.currentNode.data);
  }
  for (const el of root.querySelectorAll("*"))
    for (const a of said)
      if (el.hasAttribute(a)) found.push(el.getAttribute(a));
  return found.map((t) => t.trim()).filter(Boolean);
}"""

Cell = tuple[str, dict[str, Any]]
LOCALE = "nl"


class Gallery:
    """An app that draws the cells it is given, and a browser to look at them."""

    def __init__(self, folder: Path, strings: dict[str, str] | None = None) -> None:
        public = folder / "public"
        public.mkdir()
        for name in ("picture", "star", "logo"):
            color = "red" if name == "star" else "blue"
            (public / f"{name}.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="600">'
                f'<rect width="900" height="600" fill="{color}"/></svg>'
            )
        # In a locale that is not the language the framework is written in, so
        # that a month or a day that does not follow the locale stands out.
        theme = Theme(logo="/public/logo.svg", strings=strings or {}, locale=LOCALE)
        self.app = mw.App("gallery", public=public, components=None, theme=theme)
        self.cells: list[Cell] = []
        self.session: mw.Session | None = None

        @self.app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return ui.Page(ui.Text("here"))

        @self.app.page("/many/{name}")
        def many(s: mw.Session) -> ui.Component:
            self.session = s
            name = s.params["name"]
            make = DRAWN_WITH.get(name, lambda: made(CATALOG[name]))()
            return ui.Page(
                *(
                    ui.Stack(
                        WITHIN.get(f"{name}.{option.rstrip('?')}", lambda c: c)(make(**how)),
                        key=f"cell{n}",
                    )
                    for n, (option, how) in enumerate(self.cells)
                )
            )

        @self.app.page("/one/{name}/{n}")
        def one(s: mw.Session) -> ui.Component:
            self.session = s
            if s.params["name"] == "Chat" and not s.chat("chat").messages:
                s.chat("chat").load(SAID)
            made_one = ALONE[s.params["name"]](**self.cells[int(s.params["n"])][1])
            return made_one if isinstance(made_one, ui.Page) else ui.Page(made_one)

    def drawing(self) -> Page:
        return Page(self.app)

    async def looks(self, page: Page, name: str) -> list[str]:
        """How each of the cells looks."""
        if name in ALONE:
            found = []
            for n in range(len(self.cells)):
                await page.go(f"/one/{name}/{n}", 1500)
                titled: str = await page.read("document.title")
                found.append(titled + await page.read(f"({LOOK})(document.body)"))
            return found
        await page.go(f"/many/{name}", 1500)
        got: list[str] = await page.read(
            "[...document.querySelectorAll('[data-node]')]"
            f".filter((e) => /cell\\d+$/.test(e.dataset.node)).map({LOOK})"
        )
        assert len(got) == len(self.cells), f"{name}: {len(got)} of {len(self.cells)} were drawn"
        return got

    async def opened(self, page: Page, cell: int, name: str, read: str = LOOK) -> Any:
        """What a press on a cell opens, as it is and where it stands from
        what was pressed."""
        at = f"document.querySelector('[data-node$=\"cell{cell}\"] {OPENS[name]}')"
        await page.read(f"{at}.scrollIntoView({{ block: 'center' }})")
        x, y = await page.read(
            f"(() => {{ const r = {at}.getBoundingClientRect();"
            " return [r.x + r.width / 2, r.y + r.height / 2]; })()"
        )
        mouse = {"x": x, "y": y, "button": "left", "clickCount": 1}
        await page.tab.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        if name not in ("Tooltip", "PieChart"):
            for kind in ("mousePressed", "mouseReleased"):
                await page.tab.call("Input.dispatchMouseEvent", type=kind, **mouse)
        window = (
            "[...document.querySelectorAll('[role=dialog], [role=alertdialog], [role=menu],"
            " [role=listbox], [data-slot=tooltip-content], [data-slot=popover-content],"
            " .recharts-tooltip-wrapper')]"
            ".filter((w) => getComputedStyle(w).visibility !== 'hidden').at(-1)"
        )
        for _ in range(40):
            if await page.read(f"!!{window}"):
                break
            await asyncio.sleep(0.05)
        else:
            return [0, []]
        await page.rest(1000)
        off = await page.read(
            f"Math.round({window}.getBoundingClientRect().x - {at}.getBoundingClientRect().x)"
        )
        seen = [off, await page.read(f"({read})({window})")]
        await page.key("Escape", 27)
        await page.tab.call("Input.dispatchMouseEvent", type="mouseMoved", x=2, y=2)
        await page.rest(1000)
        return seen


def cells_of(name: str, skip: dict[str, str]) -> tuple[list[Cell], list[str]]:
    """A component as it is, twice, and with each option each other way it
    goes. And the options no other way is known for."""
    kind = CATALOG[name]
    # Drawn as it is twice: what differs between those two says nothing.
    cells: list[Cell] = [("", {}), ("", {})]
    unknown: list[str] = []
    make = ALONE.get(name) or DRAWN_WITH.get(name, lambda: made(kind))()
    for option in options(kind):
        at = f"{name}.{option}"
        if at in skip:
            continue
        field = kind.model_fields[option]
        beside = BESIDE.get(at, {})
        if beside or at in WITHIN:
            cells.append((option + "?", beside))
        values = others(name, option, field.annotation, field.default)
        if not values:
            unknown.append(at)
        for value in values:
            how = {**beside, option: value}
            make(**how)
            cells.append((option, how))
    return cells, unknown

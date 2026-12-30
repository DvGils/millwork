"""Every kind of field of a form gives back what a person put in it.

Each kind is filled in with the mouse and the keyboard and saved, is opened
again with what was saved, and is saved without being touched, with values
that are easily lost on the way: a zero at the end, a space, a number that a
browser cannot hold. One that only shows its value cannot be changed."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import enum
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal

import pytest
from browser import Page, needs_a_browser, on_one_system
from pydantic import BaseModel, Field, create_model

import millwork as mw
from millwork import ui

pytestmark = [needs_a_browser, on_one_system]


class Wood(enum.Enum):
    ASH = "ash"
    OAK = "oak"


class Size(enum.IntEnum):
    SMALL = 1
    LARGE = 2


class Part(BaseModel):
    name: str = ""
    count: int = 1


class Email(BaseModel):
    kind: Literal["email"] = "email"
    address: str = ""


class Phone(BaseModel):
    kind: Literal["phone"] = "phone"
    number: str = ""


Fill = Callable[[Page], Awaitable[None]]
# The field of the form that is filled in, of the forms on the page.
FILLED = "[id$=filled] "
IN = f"{FILLED}[data-field='/it']"


async def keys(page: Page, text: str) -> None:
    for c in text:
        await page.tab.call("Input.dispatchKeyEvent", type="keyDown", text=c, key=c)
        await page.tab.call("Input.dispatchKeyEvent", type="keyUp", key=c)
        await asyncio.sleep(0.01)
    await page.rest(1000)


def typed(text: str, at: str = "input, textarea") -> Fill:
    """What a field holds is selected and typed over, a key at a time."""

    async def fill(page: Page) -> None:
        there = f"document.querySelector({json.dumps(at if FILLED in at else f'{IN} :is({at})')})"
        await page.read(f"(() => {{ const i = {there}; i.focus(); i.select(); }})()")
        await keys(page, text)

    return fill


def pressed(selector: str, text: str | None = None, *then: str) -> Fill:
    """A press on something in the field, and on what each press opens."""

    async def fill(page: Page) -> None:
        await page.click(f"{IN} {selector}", text)
        for said in then:
            options = "[role=option], [role=gridcell] button, [role=menuitem]"
            if await page.read(f"!!document.querySelector({json.dumps(options)})"):
                await page.click(options, said)

    return fill


async def an_arrow(page: Page) -> None:
    await page.read(f"document.querySelector({json.dumps(IN)}).querySelector('input').focus()")
    await page.key("ArrowRight", 39)


@dataclass
class Kind:
    of: Any
    """The type of the field, with what it is told."""
    fill: Fill
    gives: Any
    """What the handler gets of what was filled in."""
    holds: list[Any] = field(default_factory=list)
    """Values it is opened with and saved untouched."""
    override: dict[str, Any] | None = None
    needed: bool = True
    """Whether a field left alone is refused when the model has no value for
    it, which is what its star says. A yes or no is no, and a list can have
    nothing in it."""


DAY = dt.date(2026, 3, 4)
MOMENT = dt.datetime(2026, 3, 4, 10, 30)
CHOICES = {"choices": ["Ash", "Oak"]}
LONG = 10**18 + 1
KINDS: dict[str, Kind] = {
    "text": Kind(str, typed("a, b  c."), "a, b  c.", [" a ", "é—“x”", "<b>&amp;", "1.0"]),
    "long text": Kind(
        Annotated[str, Field(max_length=900)],
        typed("one two"),
        "one two",
        ["a\nb\n", "  "],
    ),
    "optional text": Kind(str | None, typed("ab"), "ab", [None, "", "x"], needed=False),
    "password": Kind(str, typed("p w"), "p w", ["  x "], {"widget": "password"}),
    "whole number": Kind(int, typed("1050"), 1050, [0, -3, 10**15, 2**53 + 1]),
    "number": Kind(float, typed("12.05"), 12.05, [0.1, -0.5, 1e-7, 1e21, 100.0]),
    "number below zero": Kind(float, typed("-0.50"), -0.5),
    "decimal": Kind(
        Decimal, typed("1.05"), Decimal("1.05"), [Decimal("1.10"), Decimal("0.1234567890123456789")]
    ),
    "decimal as a number": Kind(
        Decimal,
        typed("10.05"),
        Decimal("10.05"),
        [Decimal("1.10"), Decimal("12345678901234567.89")],
        {"widget": "number"},
    ),
    "optional number": Kind(int | None, typed("7"), 7, [None, 0], needed=False),
    "number in bounds": Kind(Annotated[int, Field(ge=1, le=90)], typed("45"), 45, [1, 90]),
    "slider": Kind(
        Annotated[int, Field(ge=0, le=10)], an_arrow, 1, [0, 7], {"widget": "slider"}, needed=False
    ),
    "slider in parts": Kind(
        Annotated[float, Field(ge=0, le=1)],
        an_arrow,
        0.1,
        [0.35],
        {"widget": "slider", "step": 0.1},
        needed=False,
    ),
    "switch": Kind(bool, pressed("[role=switch]"), True, [True, False], needed=False),
    "checkbox": Kind(
        bool, pressed("[role=checkbox]"), True, [True, False], {"widget": "checkbox"}, needed=False
    ),
    "yes or no as buttons": Kind(
        bool,
        pressed("button", "Yes"),
        True,
        [False],
        {"widget": "toggle", "choices": [(True, "Yes"), (False, "No")]},
    ),
    "choice": Kind(Literal["ash", "oak"], pressed("[role=combobox]", None, "oak"), "oak", ["ash"]),
    "choice of numbers": Kind(Literal[1, 2], pressed("[role=combobox]", None, "2"), 2, [1]),
    "choice of long numbers": Kind(
        int,
        pressed("[role=combobox]", None, "Bo"),
        LONG + 1,
        [LONG],
        {"choices": [(LONG, "Ada"), (LONG + 1, "Bo")]},
    ),
    "several long numbers": Kind(
        list[int],
        pressed("input", None, "Bo"),
        [LONG + 1],
        [[LONG]],
        {"widget": "multiselect", "choices": [(LONG, "Ada"), (LONG + 1, "Bo")]},
        needed=False,
    ),
    "long number": Kind(int, typed(str(10**18 + 1)), LONG, [LONG + 1]),
    "tags of long numbers": Kind(
        list[int], typed(f"{LONG}, 5"), [LONG, 5], [[LONG, 1]], needed=False
    ),
    "choice of an enum": Kind(Wood, pressed("[role=combobox]", None, "oak"), Wood.OAK, [Wood.ASH]),
    "choice of numbers by name": Kind(
        Size, pressed("[role=combobox]", None, "2"), Size.LARGE, [Size.SMALL]
    ),
    "optional choice": Kind(
        Literal["ash", "oak"] | None,
        pressed("[role=combobox]", None, "oak"),
        "oak",
        [None, "ash"],
        needed=False,
    ),
    "text with choices": Kind(
        str, pressed("[role=combobox]", None, "Oak"), "Oak", ["Ash", "Elm"], CHOICES
    ),
    "number with choices": Kind(
        int, pressed("[role=combobox]", None, "Two"), 2, [1], {"choices": [(1, "One"), (2, "Two")]}
    ),
    "radio": Kind(
        Literal["ash", "oak"], pressed("label", "oak"), "oak", ["ash"], {"widget": "radio"}
    ),
    "radio of numbers": Kind(Literal[1, 2], pressed("label", "2"), 2, [1], {"widget": "radio"}),
    "buttons": Kind(
        Literal["ash", "oak"], pressed("button", "oak"), "oak", ["ash"], {"widget": "toggle"}
    ),
    "buttons of numbers": Kind(Literal[1, 2], pressed("button", "2"), 2, [1], {"widget": "toggle"}),
    "checkboxes": Kind(
        list[Literal["ash", "oak"]],
        pressed("label", "oak"),
        ["oak"],
        [[], ["oak", "ash"]],
        needed=False,
    ),
    "checkboxes of numbers": Kind(
        list[Literal[1, 2]], pressed("label", "2"), [2], [[1, 2]], needed=False
    ),
    "several": Kind(
        list[Literal["ash", "oak"]],
        pressed("input", None, "oak"),
        ["oak"],
        [[], ["oak", "ash"]],
        {"widget": "multiselect"},
        needed=False,
    ),
    "several numbers": Kind(
        list[Literal[1, 2]],
        pressed("input", None, "2"),
        [2],
        [[2, 1]],
        {"widget": "multiselect"},
        needed=False,
    ),
    "tags": Kind(
        list[str], typed("red, light green"), ["red", "light green"], [[], ["a b"]], needed=False
    ),
    "tags with a comma in one": Kind(list[str], typed("x"), ["x"], [["a, b", "c"]], needed=False),
    "tags of numbers": Kind(
        list[float], typed("1.5, 2.05"), [1.5, 2.05], [[0.1, 3.0]], needed=False
    ),
    "set of tags": Kind(set[str], typed("a"), {"a"}, [{"b"}, set()], needed=False),
    "date": Kind(dt.date, pressed("button", None, "15"), 15, [DAY]),
    "optional date": Kind(
        dt.date | None, pressed("button", None, "15"), 15, [None, DAY], needed=False
    ),
    "moment": Kind(
        dt.datetime,
        typed(""),
        None,
        [MOMENT, MOMENT.replace(second=17, microsecond=5), MOMENT.replace(tzinfo=dt.UTC)],
    ),
    "time of day": Kind(dt.time, typed("10:30"), dt.time(10, 30), [dt.time(9, 5, 7)]),
    "length of time": Kind(
        dt.timedelta, typed("PT5M"), dt.timedelta(minutes=5), [dt.timedelta(1, 30)]
    ),
    "id": Kind(uuid.UUID, typed(str(uuid.UUID(int=5))), uuid.UUID(int=5), [uuid.UUID(int=7)]),
    "path": Kind(Path, typed("/tmp/a b"), Path("/tmp/a b"), [Path("x/y")]),
    "color": Kind(str, typed(""), None, ["#ff8800", "#abc"], {"widget": "color"}),
    "model": Kind(
        Part, typed("bolt"), Part(name="bolt"), [Part(name="nut", count=4)], needed=False
    ),
    "rows": Kind(
        list[Part],
        pressed("button", "Add part"),
        [Part()],
        [[], [Part(name="a"), Part(name="b", count=2)]],
        needed=False,
    ),
    "one of two models": Kind(
        Annotated[Email | Phone, Field(discriminator="kind")],
        typed("a@b", f"{FILLED}[data-field='/it/address'] input"),
        Email(address="a@b"),
        [Phone(number="06")],
        needed=False,
    ),
}


class Forms:
    """An app with forms of one field, and what their handler was given."""

    def __init__(self) -> None:
        self.app = mw.App("fields", public=None, components=None)
        self.kind = KINDS["text"]
        self.drawn: dict[str, dict[str, Any]] = {}
        self.got: dict[str, Any] = {}
        self.pages = 0

        @self.app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return ui.Page(ui.Text("here"))

        # A page of its own for each drawing: a session goes on where it was.
        @self.app.page("/forms/{n}")
        def forms(s: mw.Session) -> ui.Component:
            model = create_model("Asked", it=(self.kind.of, ...))
            given = {"/it": self.kind.override} if self.kind.override else None
            return ui.Page(
                *(
                    ui.Form(
                        model,
                        overrides=given,
                        on_submit=partial(self.keep, name),
                        key=name,
                        **props,
                    )
                    for name, props in self.drawn.items()
                )
            )

    def keep(self, name: str, s: mw.Session, value: Any) -> None:
        self.got[name] = value.it

    async def draw(self, page: Page, kind: Kind, **forms: dict[str, Any]) -> None:
        self.kind, self.drawn, self.got = kind, forms, {}
        self.pages += 1
        await page.go(f"/forms/{self.pages}", 1500)

    async def save(self, page: Page, name: str) -> Any:
        """What the handler gets of a press on Save, or what the form says."""
        form = f"document.querySelector('[id$={name}]')"
        await page.read(f"{form}.querySelector('button[type=submit]').click()")
        said: list[str] = []
        for _ in range(100):
            said = await page.read(
                f"[...{form}.querySelectorAll('[data-slot=field-error]')].map((e) => e.textContent)"
            )
            if name in self.got or said:
                break
            await asyncio.sleep(0.02)
        return self.got.get(name, {"says": said})


def same(got: Any, wanted: Any) -> bool:
    if isinstance(got, dt.date) and isinstance(wanted, int):
        return got.day == wanted
    return type(got) is type(wanted) and got == wanted and str(got) == str(wanted)


PARTS = 4


@pytest.mark.parametrize("part", range(PARTS))
async def test_every_kind_of_field_gives_back_what_was_put_in_it(part: int) -> None:
    forms = Forms()
    wrong: list[str] = []

    def check(what: str, got: Any, wanted: Any) -> None:
        if not same(got, wanted):
            wrong.append(f"{what}: {got!r} and not {wanted!r}")

    async with Page(forms.app) as page:
        for name, kind in list(KINDS.items())[part::PARTS]:
            opened = {f"held{n}": {"initial": {"it": v}} for n, v in enumerate(kind.holds)}
            await forms.draw(page, kind, blank={}, filled={}, **opened)
            star = await page.read(
                'document.querySelector(\'[data-field="/it"] label, [data-field="/it"] legend\')'
                "?.textContent.endsWith('*') ?? null"
            )
            if star is not None and star is not kind.needed:
                wrong.append(f"{name}: its star is {star}")
            untouched = await forms.save(page, "blank")
            if (untouched == {"says": ["This is required."]}) is not kind.needed:
                wrong.append(f"{name}, left alone: {untouched!r}")
            for n, value in enumerate(kind.holds):
                check(f"{name}, untouched", await forms.save(page, f"held{n}"), value)
            if kind.gives is None:
                continue
            await kind.fill(page)
            got = await forms.save(page, "filled")
            check(f"{name}, filled in", got, kind.gives)
            if isinstance(got, dict):
                continue
            # Opened again with what was saved, once to save and once to look at.
            held = {"initial": {"it": got}}
            await forms.draw(page, kind, again=held, filled={**held, "read_only": True})
            check(f"{name}, opened again", await forms.save(page, "again"), got)
            values = (
                f"[...document.querySelector({json.dumps(FILLED)})"
                ".querySelectorAll('input, textarea, [aria-checked], [aria-pressed]')]"
                ".map((i) => i.value ?? i.ariaChecked ?? i.ariaPressed)"
            )
            before = await page.read(values)
            # A button that adds a row is not there to be pressed.
            with contextlib.suppress(AssertionError):
                await kind.fill(page)
            after = await page.read(values)
            if before != after:
                wrong.append(f"{name}, only shown: {before} became {after}")
    assert not wrong, "\n".join(wrong)

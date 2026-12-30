"""The pages the fuzzer of ``fuzzing.py`` works on, and its command line.

    uv run python tests/page_fuzz.py --seeds 20
    uv run python tests/page_fuzz.py --stage form --seed 137 --verbose
    uv run python tests/page_fuzz.py --minutes 60 --start 5000

A scenario that fails is printed with its seed and with the shortest list of
actions that still fails."""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal

from fuzzing import STAGES, Action, Fuzzer, Person, Stage, World, inside, node, saying, stage
from pydantic import BaseModel, Field

import millwork as mw
from millwork import ui
from millwork.theme import STRINGS

# ---------------------------------------------------------------- a form

Wood = Literal["ash", "oak", "elm"]


class Email(BaseModel):
    kind: Literal["email"] = "email"
    name: str = ""
    address: str = ""


class Phone(BaseModel):
    kind: Literal["phone"] = "phone"
    name: str = ""
    number: str = ""


class Line(BaseModel):
    name: str = ""
    count: float | None = None
    slip: mw.FileRef | None = None


class Doc(BaseModel):
    title: str = ""
    note: str = Field("", max_length=900)
    price: float | None = None
    tags: list[str] = []
    wood: Wood = "ash"
    kind: Wood = Field("ash", json_schema_extra={"widget": "radio"})
    look: Wood = Field("ash", json_schema_extra={"widget": "toggle"})
    some: list[Wood] = []
    many: list[Wood] = Field([], json_schema_extra={"widget": "multiselect"})
    on: bool = False
    slip: mw.FileRef | None = None
    papers: list[mw.FileRef] = []
    lines: list[Line] = []
    way: Annotated[Email | Phone, Field(discriminator="kind")] = Email()


TEXTS = ["", "a", "two words", "x, y", "  ", "\u00e9\u2019", "12.0"]
NUMBERS = ["", "0", "12.05", "-0.5", "7", "100", "1.10"]
TAGS = ["", "red", "red, light green", "a,b , c", "red,"]
WOODS = ["ash", "oak", "elm"]
FILES = ["a.txt", "b.txt", "c.txt", "big.txt"]


def number(text: str) -> float | None:
    return float(text) if text else None


def tags(text: str) -> list[str]:
    return [t.strip() for t in text.split(",") if t.strip()]


READ = {"price": number, "count": number, "tags": tags}


def at(pointer: str) -> str:
    return f"document.querySelector('[data-field=\"{pointer}\"]')"


# What a tab says of a text that is in no field any more, and that the app
# does not have.
NOTICES = (STRINGS["not_sent"], STRINGS["not_through"])
NOTICED = "[...document.querySelectorAll('[data-slot=toast-title]')].map((e) => e.textContent)"


async def no_notice(stage: Stage, p: Person) -> None:
    """On a page whose fields all stay, nothing is told of as not sent."""
    said = [n for n in await p.read(NOTICED) if n in NOTICES]
    stage.expect("told of as not sent", said, [])


@stage
class AForm(Stage):
    """A form that is filled in, with rows and files, and saved now and then.
    The model is what was typed, chosen and pressed."""

    name = "form"
    # What is filled in is the tab's until it is saved.
    reloads = False

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.got: list[Any] = []
        self.refuse = False
        self.words = "one"
        self.text: dict[str, Any] = {"title": "", "note": "", "price": "", "tags": ""}
        self.held: dict[str, Any] = {
            "wood": "ash",
            "kind": "ash",
            "look": "ash",
            "some": [],
            "many": [],
            "on": False,
            "slip": None,
            "papers": [],
        }
        self.lines: list[dict[str, Any]] = []
        self.way: dict[str, str] = {"kind": "email", "name": "", "address": ""}
        # The files on their way: the place that holds them, its name there,
        # the file, and when it was chosen.
        self.coming: list[tuple[dict[str, Any], str, str, float]] = []

    def draw(self, s: mw.Session) -> list[ui.Component]:
        def save(s: mw.Session, doc: Doc) -> Any:
            return self.saved(doc)

        return [
            ui.Text(self.words, key="words"),
            ui.Form(
                Doc,
                key="f",
                on_submit=save,
                labels={"/title": {"help": self.words}},
                overrides={
                    "/papers": {"max_size_mb": 1, "max_files": 3},
                    "/slip": {"max_size_mb": 1},
                    "/lines/slip": {"max_size_mb": 1},
                },
            ),
        ]

    async def saved(self, doc: Doc) -> None:
        await asyncio.sleep(self.world.slow)
        if self.refuse:
            self.got.append(None)
            raise ui.FormIssues([("/title", "Taken.")])
        self.got.append(doc)

    # ---- the model

    def wanted(self) -> dict[str, Any]:
        doc: dict[str, Any] = {k: READ.get(k, str)(v) for k, v in self.text.items()}
        doc |= self.held
        doc["lines"] = [
            {"name": r["name"], "count": number(r["count"]), "slip": r["slip"]} for r in self.lines
        ]
        doc["way"] = self.way
        return doc

    @staticmethod
    def plain(doc: Doc) -> dict[str, Any]:
        out = doc.model_dump()
        out["slip"] = doc.slip and doc.slip.name
        out["papers"] = [f.name for f in doc.papers]
        out["lines"] = [
            {"name": r.name, "count": r.count, "slip": r.slip and r.slip.name} for r in doc.lines
        ]
        return out

    def places(self) -> list[str]:
        """Every text field there is, by its place."""
        rows = [f"lines/{i}/{f}" for i in range(len(self.lines)) for f in ("name", "count")]
        return [*self.text, *rows, *(f"way/{f}" for f in self.way if f != "kind")]

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        if roll < 0.34:
            place = rng.choice(self.places())
            last = place.rsplit("/", 1)[-1]
            words = NUMBERS if last in ("price", "count") else TAGS if last == "tags" else TEXTS
            return ("type", place, rng.choice(words), rng.random() < 0.7)
        if roll < 0.46:
            return ("pick", rng.choice(["wood", "kind", "look", "some", "many"]), rng.choice(WOODS))
        if roll < 0.50:
            return ("flip",)
        if roll < 0.54:
            return ("become", rng.choice(["email", "phone"]))
        if roll < 0.62:
            return ("add",)
        if roll < 0.69:
            return ("remove", rng.randrange(4))
        if roll < 0.82:
            rows = [f"lines/{i}/slip" for i in range(len(self.lines))]
            return (
                "choose",
                rng.choice(["slip", "papers", "papers", *rows, *rows]),
                rng.choice(FILES),
            )
        if roll < 0.86:
            rows = [f"lines/{i}/slip" for i in range(len(self.lines))]
            return ("leave", rng.choice(["slip", "papers", *rows]))
        if roll < 0.90:
            return ("words", rng.choice(["one", "two"]))
        if roll < 0.93:
            return ("refuse", rng.random() < 0.5)
        return ("save",)

    # ---- what is done

    def holder(self, place: str) -> tuple[dict[str, Any], str] | None:
        head, *rest = place.split("/")
        if head == "way":
            return (self.way, rest[0]) if rest[0] in self.way else None
        if head == "lines":
            i = int(rest[0])
            return (self.lines[i], rest[1]) if i < len(self.lines) else None
        return (self.text if head in self.text else self.held, head)

    async def do_type(self, p: Person, place: str, text: str, over: bool) -> None:
        held = self.holder(place)
        field = inside(at(f"/{place}"), "input, textarea")
        if held is None or not await p.press(field):
            return
        assert await p.until(f"document.activeElement === {field}", 1), f"{place} is not focused"
        if over:
            await p.all()
        else:
            await p.key("End", 35, modifiers=2)
        if not text and over:
            await p.key("Backspace", 8)
        where, name = held
        number_field = name in ("price", "count")
        if number_field and not over:
            # A number cannot be told by adding to one that is there.
            return
        await p.type(text)
        where[name] = text if over else where[name] + text

    async def do_pick(self, p: Person, field: str, wood: str) -> None:
        held = self.held[field]
        if field == "wood":
            if not await p.press(inside(at("/wood"), "[role=combobox]")):
                return
            option = saying("[role=option]", wood)
            assert await p.until(f"!!{option}", 3), "the select does not open"
            # It is on its way in, and is pressed once it stands still.
            await asyncio.sleep(0.15)
            assert await p.press(option), f"{wood} is not there to press"
            await p.until("!document.querySelector('[role=option]')", 2)
            self.held["wood"] = wood
        elif field in ("kind", "some"):
            label = f"[...{at('/' + field)}.querySelectorAll('label')].find((l) => l.textContent === '{wood}')"
            if not await p.press(label):
                return
            if field == "kind":
                self.held["kind"] = wood
            else:
                self.held["some"] = (
                    [w for w in held if w != wood] if wood in held else [*held, wood]
                )
        elif field == "look":
            button = f"[...{at('/look')}.querySelectorAll('button')].find((l) => l.textContent === '{wood}')"
            # A press on the one that is on turns it off, and there is none.
            if held != wood and await p.press(button):
                self.held["look"] = wood
        elif wood not in held:
            if not await p.press(inside(at("/many"), "input")):
                return
            await p.type(wood)
            option = saying("[role=option]", wood)
            if not await p.until(f"!!{option}", 3):
                self.wrong.append(f"typing {wood} in a multiselect finds nothing")
                return
            await p.key("Enter", 13)
            await p.key("Escape", 27)
            self.held["many"] = [*held, wood]

    async def do_flip(self, p: Person) -> None:
        if await p.press(inside(at("/on"), "[role=switch]")):
            self.held["on"] = not self.held["on"]

    async def do_become(self, p: Person, kind: str) -> None:
        if self.way["kind"] == kind:
            return
        if not await p.press(inside(at("/way"), "[role=combobox]")):
            return
        option = saying("[role=option]", kind.capitalize())
        assert await p.until(f"!!{option}", 3), "the select of a type does not open"
        await asyncio.sleep(0.15)
        if not await p.press(option):
            # It moved away under the mouse, as a file came in above it.
            await p.key("Escape", 27)
            await p.until("!document.querySelector('[role=option]')", 2)
            return
        await p.until("!document.querySelector('[role=option]')", 2)
        own = {"email": "address", "phone": "number"}[kind]
        self.way = {"kind": kind, "name": self.way["name"], own: ""}

    async def do_add(self, p: Person) -> None:
        if len(self.lines) < 4 and await p.press(saying("form button", "Add line"), click=True):
            self.lines.append({"name": "", "count": "", "slip": None})

    def row_button(self, i: int) -> str:
        return (
            f"[...{at('/lines')}.querySelectorAll('button[aria-label=Remove]')]"
            f".filter((b) => !b.closest('[data-field$=slip]'))[{i}]"
        )

    async def do_remove(self, p: Person, i: int) -> None:
        if i < len(self.lines) and await p.press(self.row_button(i), click=True):
            del self.lines[i]

    async def do_choose(self, p: Person, place: str, file: str) -> None:
        held = self.holder(place)
        if held is None:
            return
        field = at(f"/{place}")
        where, name = held
        busy = any(w is where and n == name for w, n, *_ in self.coming)
        full = where[name] if name == "slip" else len(where[name]) >= 3
        if busy or full:
            return
        if not await p.choose(inside(field, "input[type=file]"), [self.files / file]):
            self.wrong.append(f"no file can be chosen for {place}")
            return
        self.coming.append((where, name, file, time.monotonic()))

    async def arrived(self, p: Person) -> bool:
        """Wait for the files on their way, and count them in. Whether all of
        them are there."""
        busy = "[...document.querySelectorAll('form span')].some((e) => e.textContent.endsWith('\u2026'))"
        if not await p.until(f"!{busy}", 12):
            self.wrong.append("a file never comes in")
        there = True
        for where, name, file, begun in self.coming:
            if file == "big.txt" or not self.has(where):
                there = there and not self.has(where)
                continue
            place = self.place_of(where, name)
            said = await p.read(f"{at(place)}?.innerText ?? ''")
            if (
                f"{file}: the upload was interrupted" in said
                or f"{file}: the connection was lost" in said
            ):
                there = False
                # The tab needs a moment to be back after a cut.
                if self.world.cut_at < begun - 3:
                    self.wrong.append(f"{file} was interrupted with the line whole")
                continue
            where[name] = file if name == "slip" else [*where[name], file]
        self.coming.clear()
        self.shown = await p.read(
            "document.querySelector('form').innerText.replace(/\\n+/g, ' | ')"
        )
        return there

    def has(self, where: dict[str, Any]) -> bool:
        return where is self.held or any(where is row for row in self.lines)

    def place_of(self, where: dict[str, Any], name: str) -> str:
        if where is self.held:
            return f"/{name}"
        return f"/lines/{next(i for i, row in enumerate(self.lines) if row is where)}/{name}"

    async def do_leave(self, p: Person, place: str) -> None:
        held = self.holder(place)
        if held is None or not held[0][held[1]]:
            return
        if await p.press(inside(at(f"/{place}"), "button[aria-label=Remove]"), click=True):
            where, name = held
            where[name] = None if name == "slip" else where[name][1:]

    async def do_words(self, p: Person, words: str) -> None:
        self.words = words
        self.world.changed.fire()

    async def do_refuse(self, p: Person, on: bool) -> None:
        self.refuse = on

    async def do_drop(self, p: Person) -> None: ...

    async def do_save(self, p: Person) -> None:
        self.got.clear()
        button = saying("form button", "Save")
        if not await p.press(button, click=True):
            if not await p.read("!!window.hit"):
                return
            # The page moved between the press and letting go, as a file came
            # in say. Nothing was clicked, and a person presses once more.
            if not await p.press(button, click=True):
                return
        cuts = self.world.cuts
        going = await p.read("window.going")
        if self.coming and not await self.arrived(p) and going:
            # Unless it was refused by the time Save was pressed, and what is
            # saved takes as long as the line does.
            await asyncio.sleep(0.3 + await p.read("line.up + line.down") / 1000)
            going = await p.read("window.gone") if self.got else going
            if any("big.txt" in name for name in going) or not self.got:
                self.expect("a form without a file that was refused is saved", self.got, [])
                return
        for n in range(1000):
            if self.got:
                break
            # What was sent as the line was cut can be lost, and the button is
            # there to be pressed again.
            # And a file that was lost with the line stops the form, which says so.
            if n % 50 == 49:
                lost = "document.body.innerText.includes('the connection was lost')"
                if self.world.cuts != cuts or await p.read(lost):
                    cuts = self.world.cuts
                    await p.press(button)
            await asyncio.sleep(0.02)
        else:
            said = await p.read(
                "[...document.querySelectorAll('[role=alert]')].map((e) => e.innerText)"
            )
            how = await p.read(f"[{button}?.disabled, {button}?.innerText, line.open.size]")
            self.wrong.append(f"Save is not heard, and the form says {said}, {how}")
            return
        if self.got[0] is not None:
            got, wanted = self.plain(self.got[0]), self.wanted()
            for name in wanted:
                self.expect(f"the handler got {name}", got[name], wanted[name])
            if any(got[name] != wanted[name] for name in wanted):
                self.wrong.append(f"before Save the form read {self.shown}")
        # The form takes the next once it has been told.
        await p.until("!document.querySelector('form button[type=submit]').disabled", 5)

    async def check(self, p: Person) -> None:
        await self.arrived(p)
        self.refuse = False
        if not self.wrong:
            await self.do_save(p)
        await no_notice(self, p)


# ------------------------------------------------- fields that Python holds


class Shared(BaseModel):
    line: str = "start"
    note: str = "start"
    number: float | None = 1
    switch: bool = False
    check: bool = False
    select: str | None = "ash"
    radio: str | None = "ash"
    toggle: str | None = "ash"
    several: list[str] = []
    boxes: list[str] = []
    slider: float = 3
    find: str | None = "ash"


# What each field shows of what it holds, as a script for its node.
SHOWS = {
    "line": "e.querySelector('input').value",
    "note": "e.querySelector('textarea').value",
    "number": "((v) => (v === '' ? v : String(Number(v))))(e.querySelector('input').value)",
    "switch": "e.querySelector('[role=switch]').ariaChecked",
    "check": "e.querySelector('[role=checkbox]').ariaChecked",
    "select": "e.querySelector('[data-slot=select-value]').textContent",
    "radio": "[...e.querySelectorAll('[role=radio]')].findIndex((r) => r.ariaChecked === 'true')",
    "toggle": "[...e.querySelectorAll('button')].filter((b) => b.ariaPressed === 'true').map((b) => b.textContent).join()",
    "several": "[...e.querySelectorAll('[data-slot=combobox-chip]')].map((c) => c.textContent).join()",
    "boxes": "[...e.querySelectorAll('[role=checkbox]')].map((r) => r.ariaChecked === 'true').join()",
    "slider": "e.querySelector('input').value",
    "find": "e.querySelector('input').value",
}


def shown(name: str, value: Any) -> Any:
    """What a field is to show of a value."""
    match name:
        case "switch" | "check":
            return "true" if value else "false"
        case "number":
            return "" if value is None else f"{value:g}"
        case "slider":
            return f"{value:g}"
        case "radio":
            return WOODS.index(value) if value else -1
        case "several":
            return ",".join(value)
        case "boxes":
            return ",".join("true" if w in value else "false" for w in WOODS)
        case _:
            return value or ""


@stage
class LiveFields(Stage):
    """Fields that show what Python holds, which the person and someone else
    both change. The model is what Python holds."""

    name = "live"

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.now = Shared()
        # Who wrote to a field last, and what the person meant it to be.
        self.meant: dict[str, Any] = {}
        # When someone else wrote to a field.
        self.written: dict[str, float] = {}
        self.turned_down = False

    def draw(self, s: mw.Session) -> list[ui.Component]:
        now = self.now

        def keep(name: str) -> Any:
            async def kept(s: mw.Session, value: Any) -> None:
                await asyncio.sleep(self.world.slow)
                setattr(self.now, name, value)
                self.world.changed.fire()

            return kept

        return [
            ui.Row(
                ui.Input(value=now.line, on_change=keep("line"), key="line"),
                ui.NumberInput(value=now.number, on_change=keep("number"), key="number"),
                ui.Switch(checked=now.switch, on_change=keep("switch"), key="switch"),
                ui.Checkbox(checked=now.check, on_change=keep("check"), key="check"),
            ),
            ui.Textarea(value=now.note, on_change=keep("note"), key="note"),
            ui.Select(options=WOODS, value=now.select, on_change=keep("select"), key="select"),
            ui.RadioGroup(options=WOODS, value=now.radio, on_change=keep("radio"), key="radio"),
            ui.ToggleGroup(options=WOODS, value=now.toggle, on_change=keep("toggle"), key="toggle"),
            ui.MultiSelect(
                options=WOODS, value=now.several, on_change=keep("several"), key="several"
            ),
            ui.CheckboxGroup(options=WOODS, value=now.boxes, on_change=keep("boxes"), key="boxes"),
            ui.Slider(value=now.slider, min=0, max=10, on_change=keep("slider"), key="slider"),
            ui.Combobox(options=WOODS, value=now.find, on_change=keep("find"), key="find"),
        ]

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        if roll < 0.35:
            return ("type", rng.choice(["line", "note"]), rng.choice(TEXTS), rng.random() < 0.6)
        if roll < 0.42:
            return ("number", rng.choice(NUMBERS))
        if roll < 0.75:
            field = rng.choice(
                [
                    "switch",
                    "check",
                    "select",
                    "radio",
                    "toggle",
                    "several",
                    "boxes",
                    "slider",
                    "find",
                ]
            )
            return ("set", field, rng.choice(WOODS))
        if roll < 0.80:
            return ("away",)
        field = rng.choice(list(SHOWS))
        value = {
            "line": rng.choice(TEXTS),
            "note": rng.choice(TEXTS),
            "number": number(rng.choice(NUMBERS)),
            "switch": rng.random() < 0.5,
            "check": rng.random() < 0.5,
            "several": rng.sample(WOODS, rng.randrange(3)),
            "boxes": rng.sample(WOODS, rng.randrange(3)),
            "slider": float(rng.randrange(11)),
        }.get(field, rng.choice(WOODS))
        return ("write", field, value)

    async def do_write(self, p: Person, field: str, value: Any) -> None:
        """Someone else changes what is there."""
        self.meant.pop(field, None)
        self.written[field] = time.monotonic()
        setattr(self.now, field, value)
        self.world.changed.fire()

    async def do_type(self, p: Person, name: str, text: str, over: bool) -> None:
        field = inside(node(name), "input, textarea")
        if not await p.press(field):
            return
        if over:
            await p.all()
            if not text:
                await p.key("Backspace", 8)
        else:
            await p.key("End", 35, modifiers=2)
        if not text and not over:
            return
        was = await p.read(f"{field}.value")
        await p.type(text)
        if over and text and was == text:
            # The same over the same is no change, and says nothing.
            return
        # Someone else can be writing meanwhile, so what is meant is only
        # known where the field was typed over.
        self.meant[name] = text if over else was + text

    async def do_number(self, p: Person, text: str) -> None:
        if not await p.press(inside(node("number"), "input")):
            return
        was = await p.read(f"{inside(node('number'), 'input')}.value")
        await p.all()
        await p.key("Backspace", 8)
        await p.type(text)
        await p.key("Enter", 13)
        if number(was) == number(text):
            # The same over the same is no change, and says nothing.
            self.meant.pop("number", None)
            return
        self.meant["number"] = number(text)

    async def do_away(self, p: Person) -> None:
        await p.read("void document.activeElement?.blur()")

    async def unless_written(self, p: Person, name: str) -> None:
        """What someone else wrote may not have been on the screen when the
        person pressed, and then what they meant is not known."""
        up, down = await p.read("[line.up, line.down]")
        # What was on its way as the line was cut takes longer.
        late = 4 if self.world.cut_at > self.written.get(name, 0) - 1 else 1
        if time.monotonic() - self.written.get(name, 0) < (up + down) / 1000 + late:
            self.meant.pop(name, None)

    async def do_set(self, p: Person, name: str, wood: str) -> None:
        here = node(name)
        if name in ("switch", "check"):
            control = inside(here, f"[role={'switch' if name == 'switch' else 'checkbox'}]")
            if await p.press(control, click=True):
                self.meant[name] = await p.read("window.before") != "true"
                await self.unless_written(p, name)
        elif name in ("radio", "boxes"):
            label = f"[...{here}.querySelectorAll('label')].find((l) => l.textContent === '{wood}')"
            was = await p.read(f"((e) => {SHOWS[name]})({here})")
            if await p.press(label, click=True):
                # A press on the one that is on says nothing.
                if name == "radio" and was != WOODS.index(wood):
                    self.meant[name] = wood
                elif name == "radio":
                    self.meant.pop(name, None)
                else:
                    # Said on top of what was said before it, shown or not.
                    on = [w for w, x in zip(WOODS, was.split(","), strict=True) if x == "true"]
                    rest = [w for w in self.meant.get(name, on) if w != wood]
                    off = await p.read("window.before") == "true"
                    self.meant[name] = rest if off else [*rest, wood]
                    await self.unless_written(p, name)
        elif name == "toggle":
            button = (
                f"[...{here}.querySelectorAll('button')].find((l) => l.textContent === '{wood}')"
            )
            if await p.press(button, click=True):
                self.meant[name] = None if await p.read("window.before") == "true" else wood
        elif name == "slider":
            await p.read(f"void {here}.querySelector('input').focus()")
            await p.key("ArrowRight", 39)
            self.meant.pop(name, None)
        elif name == "select":
            if not await p.press(inside(here, "[role=combobox]")):
                return
            option = saying("[role=option]", wood)
            if not await p.until(f"!!{option}", 3):
                self.wrong.append("the select does not open")
                return
            await asyncio.sleep(0.15)
            was = await p.read(f"((e) => {SHOWS[name]})({here})")
            if await p.press(option):
                self.meant[name] = wood
                if was == wood:
                    # It may say nothing, and what was meant before is over.
                    self.meant.pop(name)
            await p.until("!document.querySelector('[role=option]')", 2)
        else:
            if not await p.press(inside(here, "input")):
                return
            await p.all()
            await p.type(wood)
            # What lights up is taken with Enter.
            await p.until(f"!!{saying('[role=option]', wood)}", 1)
            await p.key("Enter", 13)
            await p.key("Escape", 27)
            self.meant.pop(name, None)

    async def check(self, p: Person) -> None:
        await p.read("void document.activeElement?.blur()")
        await asyncio.sleep(0.5)
        await p.page.rest(3000)
        for name, script in SHOWS.items():
            held = getattr(self.now, name)
            page = await p.read(f"((e) => {script})({node(name)})")
            self.expect(f"{name} shows", page, shown(name, held))
            if name in self.meant:
                several = isinstance(held, list)
                meant = self.meant[name]
                self.expect(
                    f"{name} is",
                    sorted(held) if several else held,
                    sorted(meant) if several else meant,
                )
        await no_notice(self, p)


# ------------------------------------------------------- lists on a board

LISTS = """Object.fromEntries([...document.querySelectorAll('[data-sortable]')].map((l) => [
  l.dataset.sortable.split('/').pop(),
  [...l.querySelectorAll(':scope > [data-sortable-row]')]
    .filter((r) => r.checkVisibility()).map((r) => r.dataset.sortableRow.split('/').pop())]))"""
# The list a held row would land in, and its place there.
GAP = """(() => {
  const gap = document.querySelector('[data-sortable-gap]');
  const list = gap?.closest('[data-sortable]');
  if (!list) return null;
  const rows = [...list.children].filter((e) => e === gap
    || (e.matches('[data-sortable-row]') && e.checkVisibility()));
  return [list.dataset.sortable.split('/').pop(), rows.indexOf(gap)];
})()"""


@stage
class ABoard(Stage):
    """Cards that are dragged between lists, with the mouse and the keyboard,
    while someone else moves, adds and takes them. The model is what Python
    holds, and where the gap was when a card was let go."""

    name = "board"
    # What was typed beside it is the tab's, and so is what was last said of a
    # card to a screen reader.
    reloads = False

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.lists = {"todo": list("abcde"), "doing": list("fg"), "done": []}
        self.full: set[str] = set()
        self.made = 0
        self.others = 0.0
        self.moves = 0

    def draw(self, s: mw.Session) -> list[ui.Component]:
        async def moved(s: mw.Session, move: ui.Move) -> None:
            await asyncio.sleep(self.world.slow)
            self.moves += 1
            source, target = self.lists[move.source], self.lists[move.target]
            if move.key not in source or (move.target in self.full and move.source != move.target):
                return
            source.remove(move.key)
            target.insert(move.to, move.key)
            self.world.changed.fire()

        return [
            ui.Input(placeholder="Type here", key="aside"),
            ui.Row(
                *(
                    ui.Stack(
                        ui.Text(name),
                        ui.Sortable(
                            *(ui.Card(ui.Text(f"Card {k}"), key=k) for k in cards),
                            key=name,
                            group="g",
                            empty="None",
                            on_move=moved,
                        ),
                        cls="w-64 shrink-0",
                        key=f"col-{name}",
                    )
                    for name, cards in self.lists.items()
                ),
                align="start",
                wrap=False,
            ),
        ]

    def cards(self) -> list[str]:
        return sorted(k for cards in self.lists.values() for k in cards)

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        card = rng.choice(self.cards() or ["a"])
        if roll < 0.40:
            ends = rng.choices(["let go", "Escape", "held"], [8, 1, 1])[0]
            hops = [
                (rng.choice(["todo", "doing", "done"]), rng.random())
                for _ in range(rng.randrange(1, 4))
            ]
            return ("drag", card, hops, ends)
        if roll < 0.62:
            return (
                "step",
                card,
                [rng.choice(["ArrowUp", "ArrowDown"]) for _ in range(rng.randrange(1, 4))],
            )
        if roll < 0.70:
            return ("aside", rng.choice(["x", "yz"]))
        if roll < 0.80:
            return ("take", card)
        if roll < 0.90:
            return ("put", rng.choice(["todo", "doing", "done"]), rng.randrange(6))
        if roll < 0.95:
            return ("fill", rng.choice(["doing", "done"]), rng.random() < 0.6)
        return ("pass", card, rng.choice(["todo", "doing", "done"]))

    def grip(self, card: str) -> str:
        return f"document.querySelector('[data-sortable-row$=\"/{card}\"] [data-sortable-grip]')"

    async def do_drag(self, p: Person, card: str, hops: list[tuple[str, float]], ends: str) -> None:
        # What was asked before is through first, for this to be told from it.
        await self.settled(p)
        # What someone else did a moment ago may not be on the screen yet.
        if time.monotonic() - self.others > 2:
            self.others = 0.0
        start = await p.at(self.grip(card))
        if start is None:
            return
        await p.mouse("mousePressed", *start)
        x, y = start
        for name, down in hops:
            box = await p.read(
                f"(() => {{ const r = {node(name)}.querySelector('[data-sortable]').getBoundingClientRect();"
                " return [r.x, r.y, r.width, Math.max(r.height, 30)]; })()"
            )
            to = (box[0] + 20, box[1] + box[3] * down)
            for n in range(1, 5):
                at = (x + (to[0] - x) * n / 4, y + (to[1] - y) * n / 4)
                await p.mouse("mouseMoved", *at, buttons=1)
                await asyncio.sleep(0.012)
            x, y = to
        # The gap follows by the next frame.
        await asyncio.sleep(0.06)
        gap = await p.read(GAP)
        before = {name: list(cards) for name, cards in self.lists.items()}
        if ends == "Escape":
            await p.key("Escape", 27)
        elif ends == "held":
            await asyncio.sleep(0.3)
        moves = self.moves
        await p.mouse("mouseReleased", x, y)
        if ends == "held" or gap is None:
            return
        await self.settled(p)
        if self.others > 0 or self.full:
            self.others = 0.0
            return
        source = next((n for n, cards in before.items() if card in cards), None)
        if source is None or self.moves - moves > 1:
            return
        if ends == "let go":
            before[source].remove(card)
            before[gap[0]].insert(gap[1], card)
            # It waits for the moves before it, which can have been on a slower
            # line than there is now.
            for _ in range(150):
                if self.lists == before or self.others > 0:
                    break
                await asyncio.sleep(0.02)
            if self.others > 0:
                self.others = 0.0
                return
        self.expect(
            f"{card} was let go at {gap} ({ends}, {self.moves - moves} moves)", self.lists, before
        )

    async def settled(self, p: Person) -> None:
        """Until the handler is done with what it was told."""
        if self.world.cut_at > time.monotonic() - 3:
            # What was on its way as the line was cut is said again.
            await p.until("line.open.size === 1", 5)
            await asyncio.sleep(0.6)
        up, down = await p.read("[line.up, line.down]")
        # Of the keys that were pressed in a row, each waits for the one
        # before it, so it is over once nothing has come for a while.
        for _ in range(6):
            moves = self.moves
            await asyncio.sleep((up + down) / 1000 + self.world.slow + 0.25)
            if self.moves == moves:
                break

    async def do_step(self, p: Person, card: str, keys: list[str]) -> None:
        if not await p.read(
            f"(() => {{ const g = {self.grip(card)}; g?.focus(); return !!g; }})()"
        ):
            return
        for key in keys:
            await p.key(key, 38 if key == "ArrowUp" else 40, modifiers=1)
            await asyncio.sleep(0.02)

    async def do_aside(self, p: Person, text: str) -> None:
        if not await p.press(inside(node("aside"), "input")):
            return
        was = await p.read(f"{node('aside')}.querySelector('input').value")
        await p.type(text, 0.03)
        now = await p.read(f"{node('aside')}.querySelector('input').value")
        if len(now) != len(was) + len(text):
            self.wrong.append(f"{text!r} was typed into {was!r} and it says {now!r}")

    async def do_take(self, p: Person, card: str) -> None:
        """Someone else takes a card away."""
        self.others = time.monotonic()
        for cards in self.lists.values():
            if card in cards:
                cards.remove(card)
        self.world.changed.fire()

    async def do_put(self, p: Person, name: str, at_: int) -> None:
        if len(self.cards()) > 9:
            return
        self.others = time.monotonic()
        self.made += 1
        self.lists[name].insert(at_, f"n{self.made}")
        self.world.changed.fire()

    async def do_pass(self, p: Person, card: str, name: str) -> None:
        self.others = time.monotonic()
        source = next((c for c in self.lists.values() if card in c), None)
        if source is not None:
            source.remove(card)
            self.lists[name].append(card)
            self.world.changed.fire()

    async def do_fill(self, p: Person, name: str, on: bool) -> None:
        (self.full.add if on else self.full.discard)(name)

    async def check(self, p: Person) -> None:
        self.expect("the page shows", await p.read(LISTS), self.lists)
        left = await p.read(f"[document.querySelectorAll('.mw-sortable-copy').length, {GAP}]")
        self.expect("what is left of a drag", left, [0, None])


# ---------------------------------------------------------------- a table


@stage
class ATable(Stage):
    """Rows that are sorted, chosen, typed over and acted on, while someone
    else adds, changes and takes them."""

    name = "table"
    # How it is sorted is the tab's.
    reloads = False

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.rows: list[dict[str, Any]] = [
            {"id": n, "name": name, "n": x, "ok": n % 2 == 0}
            for n, (name, x) in enumerate(
                [("fig", 3), ("ash", 1.5), ("oak", 20), ("elm", 3), ("yew", 0)]
            )
        ]
        self.chosen: list[int] = []
        self.made = 10
        self.meant: dict[tuple[int, str], Any] = {}

    def draw(self, s: mw.Session) -> list[ui.Component]:
        async def edit(s: mw.Session, e: ui.CellEdit) -> None:
            await asyncio.sleep(self.world.slow)
            for row in self.rows:
                if row["id"] == e.key:
                    row[e.column] = e.value
            self.world.changed.fire()

        async def select(s: mw.Session, keys: list[int]) -> None:
            await asyncio.sleep(self.world.slow)
            self.chosen = list(keys)
            self.world.changed.fire()

        async def act(s: mw.Session, action: ui.RowAction) -> None:
            await asyncio.sleep(self.world.slow)
            if action.action == "delete":
                self.rows = [r for r in self.rows if r["id"] != action.key]
                self.chosen = [k for k in self.chosen if k != action.key]
            self.world.changed.fire()

        return [
            ui.Table(
                rows=[dict(r) for r in self.rows],
                columns=[
                    ui.Column(key="name", editable=True),
                    ui.Column(key="n", format="number", editable=True),
                    ui.Column(key="ok", format="bool"),
                ],
                selection="rows",
                selected=list(self.chosen),
                search=True,
                row_actions=[ui.MenuItem(id="delete", label="Delete")],
                on_edit=edit,
                on_select=select,
                on_action=act,
                key="t",
            )
        ]

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        ids = [r["id"] for r in self.rows] or [0]
        if roll < 0.25:
            column = rng.choice(["name", "n"])
            text = rng.choice(["7", "0.05", "12.5"] if column == "n" else ["new", "a b", "z"])
            return (
                "edit",
                rng.choice(ids),
                column,
                text,
                rng.choice(["Enter", "Tab", "Escape", "away"]),
            )
        if roll < 0.42:
            return ("tick", rng.choice(ids))
        if roll < 0.52:
            return ("sort", rng.choice(["name", "n"]))
        if roll < 0.60:
            return ("act", rng.choice(ids))
        if roll < 0.66:
            return ("search", rng.choice(["", "", "a", "o"]))
        if roll < 0.80:
            return ("add", rng.choice(["bay", "ivy", "ash"]), rng.randrange(9), rng.randrange(6))
        if roll < 0.90:
            return ("change", rng.choice(ids), rng.choice(["nut", "pea"]))
        return ("take", rng.choice(ids))

    async def place(self, p: Person, key: int) -> bool:
        """Lay hold of a row on the page, which can move from here on. Rows
        are told apart by what they show, so one that shows what another
        does is left alone."""
        said = {r["id"]: self.shows(r) for r in self.rows}
        if key not in said or list(said.values()).count(said[key]) != 1:
            return False
        # A row that is gone can still be there, and say the same.
        if sorted(await p.read(CELLS)) != sorted(said.values()):
            return False
        return bool(
            await p.read(
                f"(() => {{ const n = {CELLS}.findIndex((c) => c.join('|') === {json.dumps('|'.join(said[key]))});"
                " window.row = [...document.querySelectorAll('tbody tr')].filter((r) => r.children.length > 3)[n];"
                " return !!window.row; })()"
            )
        )

    @staticmethod
    def shows(row: dict[str, Any]) -> list[str]:
        return [str(row["name"]), f"{row['n']:,g}" if row["n"] is not None else "\u2013"]

    @staticmethod
    def cell(column: int) -> str:
        return f"window.row?.children[{column}]"

    async def do_edit(self, p: Person, key: int, column: str, text: str, how: str) -> None:
        here = self.cell(1 if column == "name" else 2)
        if not await self.place(p, key) or not await p.press(here):
            return
        field = f"{here}?.querySelector('input')"
        if not await p.until(f"{field} && document.activeElement === {field}", 1.5):
            # A press puts the keyboard on the cell, and a key opens it.
            await p.key("Enter", 13)
            if not await p.until(f"{field} && document.activeElement === {field}", 1.5):
                return
        await p.all()
        await p.type(text)
        if how == "away":
            await p.press(inside(node("ping"), "button"))
        else:
            await p.key(how, {"Enter": 13, "Tab": 9, "Escape": 27}[how])
        self.meant.pop((key, column), None)
        if how != "Escape":
            self.meant[key, column] = float(text) if column == "n" else text
        await p.read("void document.activeElement?.blur()")

    async def do_tick(self, p: Person, key: int) -> None:
        if await self.place(p, key):
            await p.press(self.cell(0) + "?.querySelector('[role=checkbox]')")

    async def do_sort(self, p: Person, column: str) -> None:
        await p.press(
            f"[...document.querySelectorAll('thead button')].find((b) => b.textContent.trim() === '{column}')"
        )

    async def do_act(self, p: Person, key: int) -> None:
        if not await self.place(p, key) or not await p.press(
            self.cell(4) + "?.querySelector('button')"
        ):
            return
        item = saying("[role=menuitem]", "Delete")
        if not await p.until(f"!!{item}", 2):
            self.wrong.append("the menu of a row does not open")
            return
        await asyncio.sleep(0.15)
        if not await p.press(item):
            await p.key("Escape", 27)
        await p.until("!document.querySelector('[role=menu]')", 2)

    async def do_search(self, p: Person, text: str) -> None:
        if await p.press("document.querySelector('input[placeholder=Search]')"):
            await p.all()
            await (p.type(text) if text else p.key("Backspace", 8))

    async def do_add(self, p: Person, name: str, n: int, at_: int) -> None:
        if len(self.rows) < 12:
            self.made += 1
            self.rows.insert(at_, {"id": self.made, "name": name, "n": n, "ok": True})
            self.world.changed.fire()

    async def do_change(self, p: Person, key: int, name: str) -> None:
        for row in self.rows:
            if row["id"] == key:
                self.meant.pop((key, "name"), None)
                row["name"] = name
                self.world.changed.fire()

    async def do_take(self, p: Person, key: int) -> None:
        self.rows = [r for r in self.rows if r["id"] != key]
        self.chosen = [k for k in self.chosen if k != key]
        self.world.changed.fire()

    async def check(self, p: Person) -> None:
        await self.do_search(p, "")
        await p.page.rest(2000)
        rows = list(self.rows)
        sorting = await p.read(
            "[...document.querySelectorAll('thead th')].filter((h) => h.ariaSort).map((h) => [h.textContent.trim(), h.ariaSort])"
        )
        for column, way in reversed(sorting):
            rows.sort(key=lambda r: r[column], reverse=way == "descending")
            if way == "descending":
                # Rows that are the same keep their order both ways.
                rows = [
                    r
                    for v in dict.fromkeys(r[column] for r in rows)
                    for r in self.rows
                    if r[column] == v
                ]
        self.expect(
            f"the rows, sorted by {sorting}", await p.read(CELLS), [self.shows(r) for r in rows]
        )
        ticked = await p.read(
            "[...document.querySelectorAll('tbody [role=checkbox]')].map((c) => c.ariaChecked)"
        )
        self.expect(
            "the ticks", ticked, ["true" if r["id"] in self.chosen else "false" for r in rows]
        )
        for (key, column), value in self.meant.items():
            row = next((r for r in self.rows if r["id"] == key), None)
            if row is not None:
                self.expect(f"the {column} of row {key} was typed over", row[column], value)


CELLS = "[...document.querySelectorAll('tbody tr')].filter((r) => r.children.length > 3).map((r) => [r.children[1].textContent, r.children[2].textContent])"


# ------------------------------------------------------------------ a chat


@stage
class AChat(Stage):
    """Messages that are sent, stopped, changed and answered again, with the
    line cut now and then. The model is the thread as Python holds it."""

    name = "chat"
    # A message that was not sent is the tab's.
    reloads = False

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.sent: list[str] = []
        self.count = 0

    def draw(self, s: mw.Session) -> list[ui.Component]:
        async def answer(s: mw.Session, turn: mw.ChatTurn) -> None:
            async with turn.reply() as reply:
                for n in range(8):
                    await reply.text(f"w{n} ")
                    await asyncio.sleep(0.02 + self.world.slow / 4)

        return [ui.Chat(key="chat", cls="h-[32rem]", on_message=answer, waiting="dots")]

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        if roll < 0.45:
            return ("send", rng.random() < 0.5)
        if roll < 0.57:
            return ("stop",)
        if roll < 0.69:
            return ("again",)
        if roll < 0.82:
            return ("edit", rng.choice(["changed", "other"]))
        if roll < 0.87:
            return ("clear",)
        return ("wait", rng.choice([0.05, 0.2, 0.5]))

    async def do_send(self, p: Person, by_key: bool) -> None:
        box = "document.querySelector('[data-node$=\"/chat\"] textarea')"
        if not await p.press(box):
            return
        self.count += 1
        text = f"m{self.count}"
        await p.all()
        await p.type(text)
        if by_key:
            await p.key("Enter", 13, text="\r")
        else:
            await p.press("document.querySelector('button[aria-label=Send]')")
        # It is sent when the box lets go of it, and it stays when the chat is busy.
        if await p.until(f"{box}.value === ''", 0.3):
            self.sent.append(text)

    async def do_stop(self, p: Person) -> None:
        await p.press(saying("[data-node$='/chat'] button", "Stop"))

    async def do_again(self, p: Person) -> None:
        await p.press(
            "[...document.querySelectorAll('button[aria-label=\"Try again\"], button[aria-label=Regenerate]')].at(-1)"
        )

    async def do_edit(self, p: Person, text: str) -> None:
        if not await p.press("[...document.querySelectorAll('button[aria-label=Edit]')].at(-1)"):
            return
        box = "[...document.querySelectorAll('[data-node$=\"/chat\"] textarea')].at(0)"
        await p.read(f"void {box}.focus()")
        await p.all()
        await p.type(text)
        if not await p.press(saying("[data-node$='/chat'] button", "Send")):
            await p.press(saying("[data-node$='/chat'] button", "Save"))

    async def do_clear(self, p: Person) -> None:
        s = self.session
        if s is not None and not s.chat("chat").busy:
            s.chat("chat").clear()
            self.sent.clear()
            self.world.changed.fire()

    async def check(self, p: Person) -> None:
        assert self.session is not None
        thread = self.session.chat("chat")
        for _ in range(200):
            if not thread.busy:
                break
            await asyncio.sleep(0.05)
        else:
            self.wrong.append("a reply never ends")
        # An edit that is still open is not said yet.
        while await p.press(saying("[data-node$='/chat'] button", "Cancel")):
            pass
        await p.page.rest(3000)
        page = await p.read(
            "[...document.querySelectorAll('[data-slot=message]')].map((m) => m.innerText.trim())"
        )
        held = [m.text.strip() for m in thread.messages]
        self.expect("the transcript", page, held)
        self.expect(
            "a reply is still on its way",
            await p.read("!!document.querySelector('[data-node$=\"/chat\"] [role=status]')"),
            False,
        )


# ----------------------------------------------------------------- windows


@stage
class Windows(Stage):
    """Dialogs, sheets, questions and menus that are opened and closed by the
    person, by Escape, by a press outside and by someone else."""

    name = "windows"

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.open = {"one": False, "two": False, "side": False}
        self.word = "start"
        self.asked = 0
        self.answers: list[bool] = []
        self.typed = "start"

    def draw(self, s: mw.Session) -> list[ui.Component]:
        def turn(name: str, on: bool) -> Any:
            async def turned(s: mw.Session, _: Any) -> None:
                await asyncio.sleep(self.world.slow)
                self.open[name] = on
                self.world.changed.fire()

            return turned

        async def ask(s: mw.Session, _: None) -> None:
            self.asked += 1
            self.answers.append(await s.confirm("Sure?"))

        def keep(s: mw.Session, text: str) -> None:
            self.word = text

        return [
            ui.Row(
                ui.Button("Open one", on_click=turn("one", True), key="b1"),
                ui.Button("Open side", on_click=turn("side", True), key="b3"),
                ui.Button("Ask", on_click=ask, key="ask"),
                ui.DropdownMenu(
                    trigger=ui.Button("Menu"),
                    items=[
                        ui.MenuItem(id="one", label="Menu one"),
                        ui.MenuItem(id="ask", label="Menu ask"),
                    ],
                    on_select=lambda s, i: (
                        turn("one", True)(s, None) if i == "one" else ask(s, None)
                    ),
                    key="menu",
                ),
                ui.Tooltip(ui.Button("Over"), content="Tip"),
            ),
            ui.Dialog(
                ui.Input(value=self.word, on_change=keep, key="word"),
                ui.Select(options=WOODS, default="ash", key="pick"),
                ui.Button("Open two", on_click=turn("two", True), key="b2"),
                ui.Button("Ask in one", on_click=ask, key="ask1"),
                title="One",
                open=self.open["one"],
                on_close=turn("one", False),
                key="one",
            ),
            ui.Dialog(
                ui.Text("Second"),
                title="Two",
                open=self.open["two"],
                on_close=turn("two", False),
                key="two",
            ),
            ui.Sheet(
                ui.Text("Beside"),
                title="Side",
                open=self.open["side"],
                on_close=turn("side", False),
                key="side",
            ),
        ]

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        if roll < 0.42:
            return (
                "press",
                rng.choice(
                    ["Open one", "Open side", "Ask", "Menu", "Open two", "Ask in one", "Close"]
                ),
            )
        if roll < 0.52:
            return ("answer", rng.choice(["OK", "Cancel"]))
        if roll < 0.68:
            return ("escape",)
        if roll < 0.75:
            return ("outside",)
        if roll < 0.82:
            return ("menu", rng.choice(["Menu one", "Menu ask"]))
        if roll < 0.90:
            return ("word", rng.choice(["x", "word"]))
        return ("turn", rng.choice(list(self.open)), rng.random() < 0.5)

    async def do_press(self, p: Person, label: str) -> None:
        await p.press(saying("button", label))

    async def do_answer(self, p: Person, label: str) -> None:
        await p.press(saying("[role=alertdialog] button", label))

    async def do_escape(self, p: Person) -> None:
        await p.key("Escape", 27)

    async def do_outside(self, p: Person) -> None:
        await p.mouse("mousePressed", 4, 790)
        await p.mouse("mouseReleased", 4, 790)

    async def do_menu(self, p: Person, label: str) -> None:
        if await p.press(saying("button", "Menu")):
            item = saying("[role=menuitem]", label)
            await p.until(f"!!{item}", 1)
            await asyncio.sleep(0.12)
            await p.press(item)

    async def do_word(self, p: Person, text: str) -> None:
        field = "document.querySelector('[role=dialog] input[data-slot=input]')"
        if await p.press(field):
            await p.all()
            await p.type(text, 0.01)

    async def do_turn(self, p: Person, name: str, on: bool) -> None:
        self.open[name] = on
        self.world.changed.fire()

    async def check(self, p: Person) -> None:
        titles = "[...document.querySelectorAll('[role=dialog] h2, [role=dialog] [data-slot=dialog-title], [role=dialog] [data-slot=sheet-title]')].map((e) => e.textContent)"
        # A word that is typed in a window as it closes is told of.
        there = sorted(set(await p.read(titles)) - set(NOTICES))
        names = {"one": "One", "two": "Two", "side": "Side"}
        self.expect(
            "the windows that are open",
            there,
            sorted(names[n] for n, on in self.open.items() if on),
        )
        open_questions = self.asked - len(self.answers)
        self.expect(
            "the questions that are open",
            await p.read("document.querySelectorAll('[role=alertdialog]').length"),
            open_questions,
        )
        # Everything is closed, one after another, and the page is the page again.
        for _ in range(open_questions + sum(self.open.values()) + 1):
            await p.key("Escape", 27)
            await asyncio.sleep(0.25)
        await p.page.rest(3000)
        self.expect(
            "open after enough of Escape",
            [self.open, self.asked - len(self.answers)],
            [dict.fromkeys(self.open, False), 0],
        )
        await p.until(
            "!document.querySelector('[role=dialog], [role=alertdialog], [role=menu]')", 3
        )


# ------------------------------------------------------------ several pages


@stage
class Pages(Stage):
    """Pages that are gone to by a link, by the browser's own buttons and by
    a handler, each with something of its own."""

    name = "pages"
    PLACES: ClassVar[list[str]] = ["one", "two", "three"]

    def __init__(self, world: World, files: Path) -> None:
        super().__init__(world, files)
        self.counts = dict.fromkeys(["", *self.PLACES], 0)
        self.notes = dict.fromkeys(["", *self.PLACES], "")
        self.odd: list[str] = []

    def draw(self, s: mw.Session) -> list[ui.Component]:
        here = s.params.get("place", "")
        base = f"/at/{s.params['n']}"

        async def more(s: mw.Session, _: None) -> None:
            if s.params.get("place", "") != here:
                self.odd.append(f"a press on {here!r} is heard on {s.params.get('place', '')!r}")
            await asyncio.sleep(self.world.slow)
            self.counts[here] += 1

        async def note(s: mw.Session, text: str) -> None:
            self.notes[here] = text

        async def on(s: mw.Session, _: None) -> None:
            await asyncio.sleep(self.world.slow)
            at_ = self.PLACES.index(here) if here else -1
            s.navigate(f"{base}/{self.PLACES[(at_ + 1) % 3]}")

        @ui.lazy
        def part(name: str) -> ui.Component:
            return ui.Text(f"{name} of {here}")

        return [
            ui.Text(f"Page {here or 'home'}", variant="title", key="title"),
            ui.Row(
                ui.Link(label="to home", href=base),
                *(ui.Link(label=f"to {name}", href=f"{base}/{name}") for name in self.PLACES),
                ui.Link(label="to asked", href=f"{base}/two?view=all"),
            ),
            ui.Text(f"asked {s.query.get('view', 'nothing')}", key="asked"),
            ui.Button(f"More {self.counts[here]}", on_click=more, key="more"),
            ui.Input(value=self.notes[here], on_change=note, key="note"),
            ui.Button("On", on_click=on, key="on"),
            ui.Tabs(
                ui.Tab(part("A"), id="a", label="A"),
                ui.Tab(part("B"), id="b", label="B"),
                key="tabs",
            ),
        ]

    def next(self, rng: random.Random) -> Action:
        roll = rng.random()
        if roll < 0.34:
            return ("link", rng.choice(["to home", "to one", "to two", "to three", "to asked"]))
        if roll < 0.50:
            return ("history", rng.choice(["back", "back", "forward"]))
        if roll < 0.68:
            return ("more", rng.randrange(1, 3))
        if roll < 0.78:
            return ("on",)
        if roll < 0.90:
            return ("note", rng.choice(["x", "word"]))
        if roll < 0.96:
            return ("tab", rng.choice(["A", "B"]))
        return ("reload",)

    async def do_link(self, p: Person, label: str) -> None:
        await p.press(saying("a", label))

    async def do_history(self, p: Person, way: str) -> None:
        # Not past the first page, where the tab was on something else.
        if way == "back" and await p.read(
            "!!window.history.state && navigation.currentEntry.index <= window.first"
        ):
            return
        await p.read(
            f"void (window.first ??= navigation.currentEntry.index, navigation.currentEntry.index > (sessionStorage.first ?? 1e9) || '{way}' === 'forward' ? history.{way}() : 0)"
        )

    async def do_more(self, p: Person, times: int) -> None:
        for _ in range(times):
            await p.press(inside(node("more"), "button"))

    async def do_on(self, p: Person) -> None:
        await p.press(inside(node("on"), "button"))

    async def do_note(self, p: Person, text: str) -> None:
        if await p.press(inside(node("note"), "input")):
            await p.all()
            await p.type(text)

    async def do_tab(self, p: Person, name: str) -> None:
        await p.press(saying("[role=tab]", name))

    async def do_reload(self, p: Person) -> None:
        await p.page.go(await p.read("location.pathname + location.search"), 1500)

    async def check(self, p: Person) -> None:
        assert self.session is not None
        s = self.session
        self.wrong += self.odd
        # A field shows what Python holds once the keyboard has left it.
        await p.read("void document.activeElement?.blur()")
        await asyncio.sleep(0.4)
        await p.page.rest(2000)
        here = s.params.get("place", "")
        self.expect("the address", await p.read("location.pathname + location.search"), s.path)
        self.expect(
            "the page", await p.read(f"{node('title')}?.textContent"), f"Page {here or 'home'}"
        )
        self.expect(
            "the count", await p.read(f"{node('more')}?.textContent"), f"More {self.counts[here]}"
        )
        self.expect(
            "the note",
            await p.read(f"{node('note')}?.querySelector('input')?.value"),
            self.notes[here],
        )
        tab = await p.read("document.querySelector('[role=tab][aria-selected=true]')?.textContent")
        self.expect(
            "the open tab shows",
            await p.read(
                "[...document.querySelectorAll('[role=tabpanel]')].filter((e) => e.checkVisibility()).map((e) => e.textContent)"
            ),
            [f"{tab} of {here}"],
        )
        # Which one is open is the tab's, and is not kept when it is loaded again.
        await self.do_tab(p, "A")
        await p.page.rest(1000)


# ---------------------------------------------------------- the command line


async def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--stage", choices=sorted(STAGES), action="append")
    parser.add_argument("--seed", type=int, help="one seed, and nothing made smaller")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--minutes", type=float, help="go on for this long")
    parser.add_argument("--keep", type=int, default=5, help="failures to make smaller")
    parser.add_argument("--verbose", action="store_true")
    asked = parser.parse_args()
    kinds = asked.stage or sorted(STAGES)
    seeds = [asked.seed] if asked.seed is not None else None
    began = time.monotonic()
    ran, failures = 0, 0
    with tempfile.TemporaryDirectory() as folder:
        files = Path(folder)
        for name in ("a.txt", "b.txt", "c.txt"):
            (files / name).write_text(name)
        (files / "big.txt").write_text("x" * 1_100_000)
        fuzzer = Fuzzer(files, asked.verbose)
        async with fuzzer.running() as page:
            seed = asked.start
            while True:
                if seeds is not None:
                    if ran >= len(kinds):
                        break
                    seed = seeds[0]
                elif asked.minutes is not None:
                    if time.monotonic() - began > asked.minutes * 60:
                        break
                elif seed >= asked.start + asked.seeds:
                    break
                for kind in kinds:
                    ran += 1
                    got = await fuzzer.scenario(page, STAGES[kind], seed, asked.steps)
                    if not got.wrong:
                        continue
                    failures += 1
                    print(
                        f"\n{kind} {seed}: " + "\n    ".join(w[:600] for w in got.wrong), flush=True
                    )
                    if seeds is None and failures <= asked.keep:
                        small = await fuzzer.smaller(page, got)
                        again = await fuzzer.scenario(page, STAGES[kind], seed, 0, small.actions)
                        print(f"  comes to ({'again' if again.wrong else 'not every time'}):")
                        print("    " + "\n    ".join(map(repr, small.actions)))
                        print("    " + "\n    ".join(w[:600] for w in small.wrong), flush=True)
                seed += 1
    took = time.monotonic() - began
    print(f"\n{ran} scenarios, {failures} failed, {took:.0f} s", flush=True)
    return 1 if failures else 0


def stopped(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    # Stopped by a signal, it still closes the browser it started, which would
    # go on by itself for as long as the machine is up.
    signal.signal(signal.SIGTERM, stopped)
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(130)

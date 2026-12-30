"""A fuzzer for what a person does on a page, in a real browser.

A person types, presses, drags and chooses files, faster than the line is.
Meanwhile someone else changes what is on the page, handlers take their time
or refuse, and the connection is slow or drops. What they do is chosen at
random from a seed. A ``Stage`` is a kind of page together with a model of
it: what the page should hold after everything that was done.

What makes it a test is what is asked once everything has come to rest. The
handler got what the person put in, and nothing else. The page shows what the
app holds, and shows the same when it is loaded again. The keyboard is where
the person put it, no window is left open or half closed, nothing failed in
the browser, and the server refused nothing a tab of its own had sent.

The browser runs in real time, so a seed gives the same actions and not the
same moments. A scenario that fails is run again and made smaller, and one
that does not fail twice is reported as such.

This is the base. The stages and the command line are in ``page_fuzz.py``."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from browser import WINDOW, Page

import millwork as mw
from millwork import ui
from millwork.shot import ShotError

Action = tuple[Any, ...]

# What the browser runs before the page: a line between the tab and the
# server that is slow both ways and can be cut, and a note of what fails.
LINE = """(() => {
  const Real = window.WebSocket;
  const line = (window.line = { up: 0, down: 0, open: new Set() });
  // A page that is loaded again with something on its way asks first, which
  // nobody is there to answer.
  addEventListener("beforeunload", (e) => window.asks || e.stopImmediatePropagation(), true);
  window.failed = [];
  const note = (what) => window.failed.length < 20 && window.failed.push(String(what).slice(0, 400));
  // Two notices that come at once are measured in one go, which a browser
  // remarks on and nobody sees.
  addEventListener("error", (e) => e.message.startsWith("ResizeObserver loop") || note(e.message));
  addEventListener("unhandledrejection", (e) => note("a promise: " + (e.reason?.message ?? e.reason)));
  // A press that is aimed at something and lands beside it, since the page
  // moved in that moment, does nothing, and the one who aimed is told.
  window.aim = null;
  window.hit = false;
  for (const kind of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"])
    addEventListener(kind, (e) => {
      if (!window.aim || !e.isTrusted) return;
      // What is on its way in a form at the moment it is saved, and a moment
      // later, when what was refused right before is off the screen as well.
      if (kind === "click") {
        // Whether it was on as it was pressed, for what can be on or off. A
        // press on a label is one on its control as well, after it.
        const at = window.aim;
        if (window.before === undefined)
          window.before = at.ariaChecked ?? at.ariaPressed ?? (at.control ? String(at.control.checked) : null);
        const going = () => [...document.querySelectorAll("form span")].map((s) => s.textContent).filter((s) => s.endsWith("\u2026"));
        window.going = window.gone = going();
        setTimeout(() => { window.gone = going(); }, 40);
      }
      if (kind === "pointerdown") window.before = window.clicked = undefined;
      if (kind === "click" && window.aim.contains(e.target)) window.clicked = true;
      if (window.aim.contains(e.target)) window.hit ||= kind === "pointerdown" || kind === "click" ? kind : false;
      else if (!window.hit) { e.stopImmediatePropagation(); e.preventDefault(); }
    }, true);
  const say = console.error;
  console.error = (...a) => { note(a.map((x) => x?.message ?? x).join(" ")); say(...a); };
  window.WebSocket = class extends Real {
    constructor(...a) {
      super(...a);
      this.sent = { last: 0, due: [] };
      this.heard = { last: 0, due: [] };
      line.open.add(this);
      super.onclose = (e) => this.shut(e);
      // While the line is off there is no getting through, also not for a
      // server that is quicker than the browser.
      if (line.off) {
        this.cut = true;
        setTimeout(() => this.drop());
      }
    }
    // One after another, each as late as the line is slow, none past another.
    later(way, ms, what) {
      const line = this[way];
      line.last = Math.max(line.last, performance.now() + ms);
      line.due.push([line.last, what]);
      if (line.due.length === 1) this.next(line);
    }
    next(line) {
      setTimeout(() => {
        while (line.due.length && line.due[0][0] <= performance.now()) line.due.shift()[1]();
        if (line.due.length) this.next(line);
      }, line.due[0][0] - performance.now());
    }
    send(data) { this.later("sent", line.up, () => this.readyState === 1 && !this.cut && super.send(data)); }
    set onmessage(f) {
      super.onmessage = (e) => this.later("heard", line.down, () => {
        // The line goes as a message of this kind is on its way.
        if (!this.cut && line.breaks && String(e.data).includes(`"${line.breaks}"`)) {
          line.breaks = null;
          this.drop();
        }
        if (!this.cut) f(e);
      });
    }
    set onclose(f) { this.closed = f; }
    shut(e) {
      if (!line.open.delete(this)) return;
      this.later("heard", 0, () => this.closed?.(e));
    }
    drop() {
      this.cut = true;
      this.shut(new CloseEvent("close", { code: 1006 }));
      super.close();
    }
  };
})()"""

# The words and the values on the page, for one page to be held against another.
SHOWN = """(() => {
  const out = [];
  const walk = (el) => {
    if (el.nodeType === 3) { if (el.data.trim()) out.push(el.data.trim()); return; }
    if (el.nodeType !== 1 || el.matches("script, style, [data-slot=toast-viewport]")) return;
    const css = getComputedStyle(el);
    if (css.display === "none" || css.visibility === "hidden") return;
    for (const a of ["aria-checked", "aria-pressed", "aria-selected", "aria-expanded", "disabled"])
      if (el.hasAttribute(a)) out.push(a + "=" + el.getAttribute(a));
    if ("value" in el && el.matches("input, textarea")) out.push("value=" + el.value);
    for (const kid of el.childNodes) walk(kid);
  };
  walk(document.body);
  return out;
})()"""


class World:
    """What the app and the fuzzer share. The app is served from another
    thread, so what is here is read and written whole."""

    def __init__(self) -> None:
        self.changed = mw.Signal()
        self.stage: Stage | None = None
        # How long a handler takes, and how often the line was cut.
        self.slow = 0.0
        self.cuts = 0
        self.cut_at = 0.0


class Person:
    """Hands and eyes on a page, that do not wait for it."""

    def __init__(self, page: Page) -> None:
        self.page = page

    async def read(self, script: str) -> Any:
        return await self.page.read(script)

    async def call(self, method: str, **params: Any) -> dict[str, Any]:
        return await self.page.tab.call(method, **params)

    async def at(self, find: str) -> tuple[float, float] | None:
        """Where an element is, when a press there would land on it. ``find``
        is a script that gives the element."""
        found = await self.read(
            f"(() => {{ const e = {find}; if (!e) return null; e.scrollIntoView({{ block: 'nearest' }});"
            " const r = e.getBoundingClientRect(); const x = r.x + r.width / 2, y = r.y + r.height / 2;"
            " const top = document.elementFromPoint(x, y);"
            " return top && (e === top || e.contains(top) || top.contains(e)) && !e.disabled ? [x, y] : null; })()"
        )
        return tuple(found) if found else None

    async def mouse(self, kind: str, x: float, y: float, **more: Any) -> None:
        how = {"button": "left", "clickCount": 1, **more}
        await self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, **how)

    async def press(self, find: str, *, click: bool = False) -> bool:
        """Press something, and say whether that landed. A ``click`` is a press
        that also came up on it: the page can move in between, and a box is
        ticked by a click alone."""
        at = await self.at(find)
        if at is None:
            return False
        await self.read(f"void (window.hit = false, window.aim = {find})")
        await self.mouse("mousePressed", *at)
        await self.mouse("mouseReleased", *at)
        landed = "window.clicked" if click else "window.hit"
        hit = await self.read(f"(window.aim = null, !!{landed})")
        return bool(hit)

    async def key(self, name: str, code: int, **more: Any) -> None:
        for kind in ("keyDown", "keyUp"):
            await self.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key=name,
                code=name,
                windowsVirtualKeyCode=code,
                **more,
            )

    async def all(self) -> None:
        """Select everything in the field the keyboard is in."""
        key = {"key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2}
        await self.call("Input.dispatchKeyEvent", type="keyDown", commands=["selectAll"], **key)
        await self.call("Input.dispatchKeyEvent", type="keyUp", **key)

    async def type(self, text: str, pause: float = 0.0) -> None:
        for c in text:
            if c == "\n":
                await self.key("Enter", 13, text="\r")
            else:
                await self.call("Input.dispatchKeyEvent", type="keyDown", text=c, key=c)
                await self.call("Input.dispatchKeyEvent", type="keyUp", key=c)
            if pause:
                await asyncio.sleep(pause)

    async def choose(self, find: str, files: list[Path]) -> bool:
        """Files from the disk for a place that takes them."""
        got = await self.call(
            "Runtime.evaluate",
            expression=f"(() => {{ const e = {find}; return e && !e.disabled ? e : null; }})()",
        )
        handle = got["result"].get("objectId")
        if handle is None:
            return False
        await self.call("DOM.setFileInputFiles", objectId=handle, files=[str(f) for f in files])
        return True

    async def until(self, script: str, at_most: float = 8.0) -> bool:
        end = time.monotonic() + at_most
        while time.monotonic() < end:
            if await self.read(script):
                return True
            await asyncio.sleep(0.03)
        return False


def node(key: str) -> str:
    return f"document.querySelector('[data-node$=\"/{key}\"]')"


def inside(find: str, selector: str) -> str:
    return f"{find}?.querySelector({json.dumps(selector)})"


def saying(selector: str, text: str) -> str:
    """The element that says a text, of what a selector finds, the last one:
    what opened last lies on top."""
    return f"[...document.querySelectorAll({json.dumps(selector)})].findLast((e) => e.textContent.trim() === {json.dumps(text)})"


class Stage:
    """A kind of page and the model of it."""

    name: ClassVar[str]
    # Whether the page shows the same when it is loaded again, which a page
    # that keeps something in the tab does not.
    reloads: ClassVar[bool] = True

    def __init__(self, world: World, files: Path) -> None:
        self.world = world
        self.files = files
        self.wrong: list[str] = []
        self.session: mw.Session | None = None

    def draw(self, s: mw.Session) -> list[ui.Component]:
        raise NotImplementedError

    def next(self, rng: random.Random) -> Action:
        """The next thing that happens."""
        raise NotImplementedError

    async def do(self, p: Person, action: Action) -> None:
        """Do it, by the method of its name."""
        await getattr(self, f"do_{action[0]}")(p, *action[1:])

    async def check(self, p: Person) -> None:
        """Hold the page and the app against the model, once all is at rest."""

    def expect(self, what: str, got: Any, wanted: Any) -> None:
        if got != wanted:
            self.wrong.append(f"{what}: {got!r} and not {wanted!r}")


STAGES: dict[str, type[Stage]] = {}


def stage(kind: type[Stage]) -> type[Stage]:
    STAGES[kind.name] = kind
    return kind


# What the line does, on every stage.
def of_the_line(rng: random.Random) -> Action:
    return rng.choice(
        [
            ("line", rng.choice([0, 0, 40, 150, 400]), rng.choice([0, 0, 40, 150, 400])),
            ("slow", rng.choice([0.0, 0.0, 0.05, 0.3])),
            ("wait", rng.choice([0.02, 0.1, 0.3, 0.6])),
            ("drop",),
        ]
    )


async def by_the_line(p: Person, world: World, action: Action) -> bool:
    match action:
        case ("line", up, down):
            await p.read(f"void Object.assign(line, {{ up: {up}, down: {down} }})")
        case ("slow", seconds):
            world.slow = seconds
        case ("wait", seconds):
            await asyncio.sleep(seconds)
        case ("drop",):
            world.cuts += 1
            world.cut_at = time.monotonic()
            await p.read("void [...line.open].forEach((s) => s.drop())")
        case _:
            return False
    return True


class Listener(logging.Handler):
    """What the framework says went wrong."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.said: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            text += f" ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
        self.said.append(text)


# What is said of an app in development and is no failure.
FINE = (
    # Someone else took it as the person pressed it.
    "which it does not have",
    "the row is not in the list it is said to come from",
    "changed nothing the page shows",
    "is not drawn while a handler runs",
    "is slow",
    "took ",
    "held its turn",
)


@dataclass
class Outcome:
    seed: int
    stage: str
    actions: list[Action]
    wrong: list[str] = field(default_factory=list)


class Fuzzer:
    """One app and one browser, for as many scenarios as are asked."""

    def __init__(self, files: Path, verbose: bool = False) -> None:
        self.files = files
        self.verbose = verbose
        self.world = World()
        self.app = mw.App("fuzz", public=None, components=None)
        self.listener = Listener()
        self.opened = 0
        # A button on every page, to see that it still takes a press.
        self.pressed = 0

        @self.app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return ui.Page(ui.Text("here"))

        # A page, and more of them behind it for a stage that has several.
        # What was asked for by a tab that is long gone is told so.
        def drawn(s: mw.Session) -> ui.Component:
            made = self.world.stage
            if made is None or s.params["n"] != str(self.opened):
                return ui.Page(ui.Text("over"))
            made.session = s
            return ui.Page(
                *made.draw(s), ui.Button(f"Pressed {self.pressed}", on_click=self.press, key="ping")
            )

        def follow(s: mw.Session, **_: str) -> None:
            s.follow(self.world.changed)

        for path in ("/at/{n}", "/at/{n}/{place}"):
            self.app.page(path)(drawn)
        for page in self.app.pages:
            if page.path.startswith("/at/"):
                page.on_connect = follow

    def press(self, s: mw.Session, _: None) -> None:
        self.pressed += 1

    @contextlib.asynccontextmanager
    async def running(self) -> Any:
        log = logging.getLogger("millwork")
        log.addHandler(self.listener)
        try:
            async with Page(self.app) as page:
                await page.tab.call("Page.addScriptToEvaluateOnNewDocument", source=LINE)
                yield page
        finally:
            log.removeHandler(self.listener)

    async def rest(self, p: Person) -> None:
        """Let everything that is under way come in."""
        self.world.slow = 0.0
        await p.read("void Object.assign(line, { up: 0, down: 0 })")
        # What was sent while the line was slow is still on it.
        await asyncio.sleep(0.45)
        await p.until("line.open.size === 1 && [...line.open][0].readyState === 1")
        await p.page.rest(3000)
        await asyncio.sleep(0.35)
        await p.page.rest(3000)

    async def scenario(
        self,
        page: Page,
        kind: type[Stage],
        seed: int,
        steps: int,
        given: list[Action] | None = None,
    ) -> Outcome:
        rng = random.Random(f"{kind.name}{seed}")
        world = self.world
        world.slow = 0.0
        made = world.stage = kind(world, self.files)
        p = Person(page)
        self.opened += 1
        self.listener.said.clear()
        await p.read("void sessionStorage.clear()")
        await page.go(f"/at/{self.opened}", 3000)
        await page.tab.call("Emulation.setDeviceMetricsOverride", **WINDOW)
        done: list[Action] = []
        outcome = Outcome(seed, kind.name, done)
        try:
            for n in range(len(given) if given is not None else steps):
                if given is not None:
                    action = given[n]
                else:
                    action = of_the_line(rng) if rng.random() < 0.22 else made.next(rng)
                done.append(action)
                if self.verbose:
                    print("   ", action, flush=True)
                if not await by_the_line(p, world, action):
                    await made.do(p, action)
                await asyncio.sleep(0)
            await self.rest(p)
            await made.check(p)
            pressed = self.pressed
            if not await p.press(node("ping") + "?.querySelector('button')"):
                made.wrong.append("the page takes no press")
            elif not await p.until(f"{node('ping')}?.textContent === 'Pressed {pressed + 1}'", 4):
                made.wrong.append("a press at the end is not heard")
            failed = await p.read("window.failed")
            made.wrong += [f"in the browser: {x}" for x in failed]
            left = await p.read(
                "document.body.style.pointerEvents + document.body.style.cursor + document.body.style.userSelect"
            )
            if left:
                made.wrong.append(f"the page is left with {left!r}")
            if kind.reloads and not made.wrong:
                await p.read("void document.activeElement?.blur()")
                await self.rest(p)
                before = await p.read(SHOWN)
                await page.go(await p.read("location.pathname + location.search"), 3000)
                after = await p.read(SHOWN)
                if before != after:
                    there = [(a, b) for a, b in zip(before, after, strict=False) if a != b][:3]
                    made.wrong.append(
                        f"loaded again it differs ({len(before)} and {len(after)}): {there}"
                    )
        except ShotError as exc:
            made.wrong.append(f"the browser: {exc}")
        except Exception:
            made.wrong.append("the fuzzer itself: " + traceback.format_exc(limit=-3))
        made.wrong += [
            f"on the server: {x}" for x in self.listener.said if not any(f in x for f in FINE)
        ]
        outcome.wrong = list(made.wrong)
        return outcome

    async def smaller(self, page: Page, outcome: Outcome, tries: int = 40) -> Outcome:
        """A shorter way to the same failure, found by leaving parts out."""
        kind = STAGES[outcome.stage]

        async def fails(actions: list[Action]) -> Outcome | None:
            got = await self.scenario(page, kind, outcome.seed, 0, actions)
            return got if got.wrong else None

        best = outcome
        size = max(1, len(best.actions) // 2)
        while tries > 0:
            at = 0
            cut = False
            while at < len(best.actions) and tries > 0:
                tries -= 1
                less = best.actions[:at] + best.actions[at + size :]
                if less and (got := await fails(less)):
                    got.actions = less
                    best, cut = got, True
                else:
                    at += size
            if size == 1 and not cut:
                break
            size = max(1, size // 2)
        return best

"""A page of an app in a real browser, for the tests of what only a browser
shows."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import millwork as mw
from millwork.shot import _SETTLE, STILL, ShotError, _served, _Tab, find_browser, find_browsers


def _browser() -> str | None:
    try:
        return find_browser()
    except ShotError:
        return None


needs_a_browser = pytest.mark.skipif(
    _browser() is None, reason="no Chromium-family browser on this machine"
)

# For the checks that go through the whole catalog in a browser, which take
# minutes. They look at the built bundle, and that is the same file on every
# system.
on_one_system = pytest.mark.skipif(
    sys.platform != "linux", reason="the bundle is the same on every system"
)

# The window every page opens in. A browser's own window differs from one
# system to the next, and below 768 pixels a page is laid out for a phone.
WINDOW = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}
# The keys held with a press, as the browser's own protocol numbers them.
ALT, SHIFT = 1, 8
# Whether the app has drawn its page, waited for as long as an app and a
# browser get to start. Before that the tab holds its shell and nothing of
# the page, and a shell can stand still for longer than a page is taken to
# need to come to rest: the first page a browser loads is its slowest.
DRAWN = """new Promise((done) => {
  const until = performance.now() + 30000;
  const look = () => {
    if (document.querySelector("[data-node]")) done(true);
    else if (performance.now() > until) done(false);
    else setTimeout(look, 25);
  };
  look();
})"""


class Page:
    """A page of an app in a browser, for as long as the block runs."""

    def __init__(self, app: mw.App) -> None:
        self.app = app
        self.tab = _Tab(find_browsers())

    async def __aenter__(self) -> Page:
        self._served = _served(self.app)
        base = await self._served.__aenter__()
        try:
            await self.tab.__aenter__()
        except BaseException:
            await self._served.__aexit__(None, None, None)
            raise
        try:
            await self.tab.call("Page.enable")
            await self.tab.call("Emulation.setDeviceMetricsOverride", **WINDOW)
            await self.tab.call("Page.navigate", url=base + "/")
            assert await self.tab.value(DRAWN), "the app did not draw its page"
            await self.rest()
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *exc: object) -> None:
        try:
            await self.tab.__aexit__(*exc)
        finally:
            await self._served.__aexit__(*exc)

    async def rest(self, at_most: int = 5000) -> None:
        """Wait for the page to stop changing, for ``at_most`` milliseconds.
        A page with a spinner on it never does, and is waited for that long."""
        await self.tab.value(_SETTLE % {"timeout": at_most, "still": STILL}, at_most / 1000)

    async def go(self, path: str, at_most: int = 5000) -> None:
        """Load another page of the app, and wait for that one: the one that
        is left stands there, drawn, for a moment more."""
        url = await self.read(f"(window.left = true, location.origin + {json.dumps(path)})")
        await self.tab.call("Page.navigate", url=url)
        for _ in range(200):
            try:
                if not await self.read("!!window.left"):
                    break
            except ShotError:
                pass  # Between the two there is no page to ask.
            await asyncio.sleep(0.02)
        assert await self.tab.value(DRAWN), f"{path} is not drawn"
        await self.rest(at_most)

    async def read(self, script: str) -> Any:
        return await self.tab.value(script)

    async def fields(self) -> list[str]:
        """The place of every field the form has drawn."""
        found: list[str] = await self.read(
            "[...document.querySelectorAll('[data-field]')].map((e) => e.dataset.field)"
        )
        return found

    async def press(self, label: str, nth: int = 0) -> None:
        """Press the button that says ``label``, in words or to a screen
        reader, or the ``nth`` of them."""
        pressed = await self.read(
            "(() => { const b = [...document.querySelectorAll('button')]"
            ".filter((b) => (b.textContent.trim() || b.getAttribute('aria-label'))"
            f" === {json.dumps(label)})[{nth}];"
            " if (!b) return false; b.click(); return true; })()"
        )
        assert pressed, f"no button says {label!r}"
        await self.rest()

    async def click(
        self, selector: str, text: str | None = None, at_most: int = 5000, *, shift: bool = False
    ) -> None:
        """Click with the mouse on what ``selector`` finds, the one that says
        ``text`` when there are several. A press and a release at its
        middle, which is what opens a select."""
        says = "true" if text is None else f"e.textContent.trim() === {json.dumps(text)}"
        at = await self.read(
            f"(() => {{ const e = [...document.querySelectorAll({json.dumps(selector)})]"
            f".find((e) => {says}); if (!e) return null;"
            " const r = e.getBoundingClientRect();"
            " return [r.x + r.width / 2, r.y + r.height / 2]; })()"
        )
        assert at, f"nothing at {selector} says {text!r}"
        for kind in ("mousePressed", "mouseReleased"):
            await self.tab.call(
                "Input.dispatchMouseEvent",
                type=kind,
                x=at[0],
                y=at[1],
                button="left",
                clickCount=1,
                modifiers=SHIFT if shift else 0,
            )
        await self.rest(at_most)

    async def on_top(self, selector: str, text: str | None = None) -> bool:
        """Whether what ``selector`` finds, the one that says ``text``, is
        what a press at its middle would land on."""
        says = "true" if text is None else f"e.textContent.trim() === {json.dumps(text)}"
        found: bool | None = await self.read(
            f"(() => {{ const e = [...document.querySelectorAll({json.dumps(selector)})]"
            f".find((e) => {says}); if (!e) return null;"
            " const r = e.getBoundingClientRect();"
            " const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);"
            " return !!at && (e === at || e.contains(at)); })()"
        )
        assert found is not None, f"nothing at {selector} says {text!r}"
        return found

    async def middle(self, selector: str) -> tuple[float, float]:
        """The middle of what ``selector`` finds, in the window."""
        at = await self.read(
            f"(() => {{ const e = document.querySelector({json.dumps(selector)});"
            " if (!e) return null; const r = e.getBoundingClientRect();"
            " return [r.x + r.width / 2, r.y + r.height / 2]; })()"
        )
        assert at, f"nothing at {selector}"
        return at[0], at[1]

    async def drag(
        self, selector: str, to: tuple[float, float], *, let_go: bool = True, steps: int = 6
    ) -> None:
        """Press the mouse on what ``selector`` finds, carry it to a point
        of the window in a few steps, and let go there."""
        x0, y0 = await self.middle(selector)
        mouse = {"button": "left", "clickCount": 1}
        await self.tab.call("Input.dispatchMouseEvent", type="mousePressed", x=x0, y=y0, **mouse)
        for i in range(1, steps + 1):
            x, y = x0 + (to[0] - x0) * i / steps, y0 + (to[1] - y0) * i / steps
            await self.tab.call(
                "Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, buttons=1, **mouse
            )
        if let_go:
            await self.let_go(to)

    async def let_go(self, at: tuple[float, float]) -> None:
        await self.tab.call(
            "Input.dispatchMouseEvent",
            type="mouseReleased",
            x=at[0],
            y=at[1],
            button="left",
            clickCount=1,
        )
        await self.rest()

    async def choose(self, nth: int, files: list[Path]) -> None:
        """Choose files from the disk for the nth place that takes them, as
        the dialog of the system does."""
        page = await self.tab.call("DOM.getDocument")
        found = await self.tab.call(
            "DOM.querySelectorAll", nodeId=page["root"]["nodeId"], selector="input[type=file]"
        )
        await self.tab.call(
            "DOM.setFileInputFiles", nodeId=found["nodeIds"][nth], files=[str(f) for f in files]
        )

    async def carry(self, selector: str, files: list[Path], *, let_go: bool = True) -> None:
        """Carry files from the disk to the middle of what ``selector``
        finds, and let go of them there."""
        x, y = await self.middle(selector)
        data = {"items": [], "files": [str(f) for f in files], "dragOperationsMask": 1}
        for kind in ("dragEnter", "dragOver", "dragOver", *(["drop"] if let_go else [])):
            await self.tab.call("Input.dispatchDragEvent", type=kind, x=x, y=y, data=data)

    async def key(self, name: str, code: int, *, alt: bool = False, shift: bool = False) -> None:
        """Press a key that types nothing, such as Escape, where the keyboard is."""
        for kind in ("keyDown", "keyUp"):
            await self.tab.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key=name,
                code=name,
                windowsVirtualKeyCode=code,
                modifiers=(ALT if alt else 0) | (SHIFT if shift else 0),
            )
        await self.rest()

    async def type(self, field: str, text: str) -> None:
        """Type into a field, by its place in the form."""
        selector = json.dumps(f'[data-field="{field}"] input')
        focused = await self.read(
            f"(() => {{ const i = document.querySelector({selector});"
            " if (!i) return false; i.focus(); return true; })()"
        )
        assert focused, f"no field at {field}"
        await self.tab.call("Input.insertText", text=text)

    async def said_at(self, field: str | None) -> list[str]:
        """What is wrong, as it is said at a field, or at the foot of the form."""
        where = (
            f"document.querySelector({json.dumps(f'[data-field="{field}"]')})"
            if field is not None
            else "document.querySelector('form')"
        )
        own = "[data-slot=field-error]" if field is None else ":scope > [data-slot=field-error]"
        if field is None:
            # The foot: what is said in the form and under no field of it.
            script = (
                f"[...{where}.querySelectorAll('{own}')]"
                ".filter((e) => !e.closest('[data-field]')).map((e) => e.textContent)"
            )
        else:
            script = f"[...{where}.querySelectorAll('{own}')].map((e) => e.textContent)"
        said: list[str] = await self.read(script)
        return said


async def turns(page: Page, script: str, within: float = 5) -> bool:
    """Whether what the script asks comes to be so, given a few seconds."""
    for _ in range(round(within * 20)):
        if await page.read(script):
            return True
        await asyncio.sleep(0.05)
    return False


async def holds(so: Callable[[], object], within: float = 5) -> bool:
    """Whether something of the test's own is so in time, such as what a
    handler was given."""
    end = time.monotonic() + within
    while not so():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.02)
    return True

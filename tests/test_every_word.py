"""Every word the framework says of its own comes from the theme.

All components are drawn with every string of the theme in brackets, also
what they open. A word on the page that is in no bracket, and that the app
did not give, is one an app in another language could not set."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from browser import Page, needs_a_browser, on_one_system
from gallery import ALONE, CATALOG, NOT_HERE, OPENS, WORDS, Gallery, cells_of
from test_every_option import ELSEWHERE

import millwork as mw
from millwork import ui
from millwork.theme import STRINGS, Theme

pytestmark = [needs_a_browser, on_one_system]

MARKED = {key: f"[{said}]" for key, said in STRINGS.items()}
WORD = re.compile(r"[^\W\d_]{2,}")
# What the browser says in the locale of the theme, and names nobody turns
# into another language.
BY_LOCALE = """[...Array(12).keys()].flatMap((m) => ["long", "short"].flatMap((how) =>
  [...Array(7).keys()].map((d) => new Date(2026, m, d + 1).toLocaleDateString("nl",
    { month: how, weekday: how, day: "numeric", year: "numeric" })))).join(" ")"""
NAMES = "PDF gallery"


def strange(said: list[str], given: str) -> list[str]:
    """The words that are neither the theme's nor the app's."""
    known = set(WORD.findall(given.lower()))
    left = [re.sub(r"\[[^\]]*\]", " ", text) for text in said]
    return [text for text in left if set(WORD.findall(text.lower())) - known]


PARTS = 4


@pytest.mark.parametrize("part", range(PARTS))
async def test_every_word_on_the_page_is_the_themes_or_the_apps(part: int, tmp_path: Path) -> None:
    gallery = Gallery(tmp_path, MARKED)
    found: dict[str, list[str]] = {}
    async with gallery.drawing() as page:
        dates = await page.read(BY_LOCALE)
        for name in sorted(set(CATALOG) - NOT_HERE)[part::PARTS]:
            gallery.cells, _ = cells_of(name, ELSEWHERE)
            if name in ALONE:
                gallery.cells = gallery.cells[:1]
            await gallery.looks(page, name)
            said = await page.read(f"({WORDS})(document.body)")
            if name in OPENS:
                said += (await gallery.opened(page, 0, name, WORDS))[1]
            assert gallery.session is not None and gallery.session.tree is not None
            nodes = gallery.session.tree.nodes.values()
            given = json.dumps([n.props for n in nodes], default=str, ensure_ascii=False)
            given = given.replace("\\n", " ")
            if left := strange(said, f"{given} {dates} {NAMES} Hello Hi found look"):
                found[name] = left
    assert found == {}


async def test_the_words_of_work_under_way_are_the_themes(tmp_path: Path) -> None:
    app = mw.App("work", public=None, components=None, theme=Theme(strings=MARKED))
    go = asyncio.Event()

    async def works() -> None:
        with mw.progress().step("one"):
            await go.wait()

    async def breaks() -> None:
        raise ValueError("three")

    tasks: list[mw.Task] = []

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        if not tasks:
            tasks.append(s.task(works, label="one"))
            tasks.append(s.later(60, works, label="two"))
            tasks.append(s.task(breaks, label="three"))
            tasks.append(s.task(works, label="four"))
            tasks[-1].cancel()
        return ui.Page(*[ui.Progress(task=t) for t in tasks], *[ui.Steps(task=t) for t in tasks])

    said = f"({WORDS})(document.body)"
    async with Page(app) as page:
        await asyncio.sleep(0.3)
        given = "one two three four work"
        first = await page.read(said)
        assert "[Running]" in first and "[Waiting]" in first
        assert strange(first, given) == []
        go.set()
        await asyncio.sleep(0.3)
        assert strange(await page.read(said), given) == []

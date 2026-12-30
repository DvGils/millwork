"""Every option of every component does something that a person can see.

Each component is drawn once as it is and once for every other value of each
of its options, and what a browser makes of the two is held side by side:
the text, what is said to a screen reader, how it looks, and what it opens.
An option that changes none of that fails, unless it is in ``ELSEWHERE``
with what it does instead."""

from __future__ import annotations

from pathlib import Path

import pytest
from browser import needs_a_browser, on_one_system
from gallery import CATALOG, CHARTS, NOT_HERE, OPENS, Gallery, cells_of

pytestmark = [needs_a_browser, on_one_system]

# Options that change nothing to look at, with what they do instead.
ELSEWHERE = {
    "Chat.max_chars": "the longest message",
    "Chat.max_messages": "how long the thread can get",
    "Chat.commands": "what a slash opens",
    "Chat.waiting": "a reply on its way",
    **{f"{c}.animate": "how it appears" for c in (*CHARTS, "PieChart")},
    **{f"{c}.multiple": "how many can be chosen" for c in ("Accordion", "ToggleGroup")},
    **{f"{c}.debounce_ms": "when what is typed is sent" for c in ("Input", "Textarea")},
    **{f"{c}.clear_on_submit": "what Enter leaves behind" for c in ("Input", "Textarea")},
    **{f"Download.{o}": "the file that is saved" for o in ("filename", "content", "mime")},
    **{f"FileUpload.{o}": "which files are taken" for o in ("max_files", "max_size_mb")},
    "NumberInput.step": "how far an arrow key goes",
    "Floating.resizable": "whether its edges can be pulled",
    "Split.collapsible": "whether a pane can be pulled shut",
    "Tab.id": "what the tab is known by",
    "Table.row_key": "what a row is known by",
    "Combobox.allow_custom": "a text that is none of its options",
    "Code.language": "what the code is written in, which nothing goes by yet",
    "FileCard.file": "a file of a session, drawn in test_in_a_browser.py",
    "Form.model": "another form",
    "Progress.task": "a task of a session, drawn in test_every_word.py",
    "Steps.task": "a task of a session, drawn in test_every_word.py",
    "Sortable.group": "where its rows can go",
    "Sortable.takes": "whether rows can come into it",
    "Row.wrap": "a phone, in test_in_a_browser.py",
}


PARTS = 8


@pytest.mark.parametrize("part", range(PARTS))
async def test_every_option_of_every_component_does_something(part: int, tmp_path: Path) -> None:
    gallery = Gallery(tmp_path)
    silent: list[str] = []
    async with gallery.drawing() as page:
        for name in sorted(set(CATALOG) - NOT_HERE)[part::PARTS]:
            gallery.cells, unknown = cells_of(name, ELSEWHERE)
            silent += [f"{at} has no other value here" for at in unknown]
            looks = await gallery.looks(page, name)
            assert looks[0] == looks[1], f"{name} is not drawn the same twice"
            plain = 0
            opened: dict[int, object] = {}
            for n, (option, how) in enumerate(gallery.cells):
                if option.endswith("?"):
                    plain = n
                elif option != gallery.cells[plain][0].rstrip("?"):
                    plain = 0
                if not option or option.endswith("?") or looks[n] != looks[plain]:
                    continue
                if name in OPENS:
                    for cell in {plain, n} - set(opened):
                        opened[cell] = await gallery.opened(page, cell, name)
                    if opened[plain] != opened[n]:
                        continue
                silent.append(f"{name}.{option}={how[option]!r}")
    assert not silent, "\n".join(silent)

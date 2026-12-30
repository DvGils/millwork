---
title: Lists and keys
order: 2
description: Components generated from data, handlers that know their entry, and the key that gives a component its identity.
related: /state/organizing, /components/data
---

# Lists and keys
<!-- keywords: loop, for each, foreach, map over a list, dynamic list, render items, conditional rendering, key prop -->

A page does not always know how many components it needs. A button adds
a card with inputs each time it is pressed, a file arrives with one input
per column, a search returns rows with a control each. The state holds
one entry per piece in a dict or a list, the page renders a component per
entry, and each handler carries which entry it belongs to. The identity
travels with the handler, so nothing has to be looked up by a string
later, and `key` gives each component an identity across renders, which
the second half of this page is about.

```python live
from functools import partial

from pydantic import BaseModel


class Note(BaseModel):
    title: str = ""
    text: str = ""


class Board(BaseModel):
    notes: dict[int, Note] = {}
    next_id: int = 1


ROOM = 12


def add(s, _):
    board = s.state.board
    if len(board.notes) >= ROOM:
        return
    board.notes[board.next_id] = Note()
    board.next_id += 1


def edit(s, value, note_id, field):
    setattr(s.state.board.notes[note_id], field, value)


def remove(s, _, note_id):
    del s.state.board.notes[note_id]


def example(s):
    board = s.state.board
    return ui.Stack(
        ui.Button("Add a note", variant="outline", on_click=add, disabled=len(board.notes) >= ROOM),
        *(
            ui.Card(
                ui.Input(value=note.title, placeholder="Title", max_length=80, on_change=partial(edit, note_id=i, field="title")),
                ui.Textarea(value=note.text, placeholder="Text", rows=2, max_length=500, on_change=partial(edit, note_id=i, field="text")),
                footer=ui.Button("Remove", size="sm", variant="ghost", on_click=partial(remove, note_id=i)),
                key=str(i),
            )
            for i, note in board.notes.items()
        ),
        ui.Text(
            f"{len(board.notes)} notes, {sum(1 for n in board.notes.values() if n.title)} with a title"
            + (", and that is the room there is here" if len(board.notes) >= ROOM else ""),
            variant="muted",
        ),
        gap=3,
    )
```

`partial` binds the entry as a keyword, so the handler still takes the
session and the payload first. The example stops at a dozen notes, and
each field caps what can be typed with `max_length`, which is the shape
of any list a visitor can grow: a page that renders on every keystroke
should not be asked to render a thousand cards.

A handler gets what was bound when the page was drawn. So bind what says
which entry it is, an id for instance, and read what can change from
`s.state` in the handler. Text that someone types right before a press is in
the state by then, and not in what was bound.

## Keys
<!-- keywords: name a component, show and hide, conditional, visibility -->

Every component takes a `key`, which is its identity across renders. A
keyed node keeps its browser-side state when the tree around it changes,
whether that is what was typed, which tab is open or where a list is
scrolled. A list of keyed rows that gets reordered moves the rows instead
of redrawing them. Siblings without keys are told apart by position, which
is right for a fixed layout and wrong for a list built from data.

A row that goes makes room for the next one, so the second click of a double
click on its Delete can land on that. A Delete with `confirm=` asks first.

```python live
from pydantic import BaseModel


class Todo(BaseModel):
    items: list[str] = ["Read the manual", "Build a page", "Ship it"]


def drop(s, item):
    s.state.todo.items.remove(item)


def example(s):
    st = s.state.todo
    return ui.Stack(
        *(
            ui.Row(
                ui.Text(item),
                ui.Button(icon="x", size="sm", variant="ghost", on_click=lambda s, _, i=item: drop(s, i)),
                justify="between",
                key=item,
            )
            for item in st.items
        ),
        ui.Button(
            "Put them back",
            size="sm",
            variant="outline",
            on_click=lambda s, _: setattr(st, "items", Todo().items),
        ),
        gap=2,
    )
```

A key is also a component's name. `s.reset(key)` returns a browser-owned
control to its `default`, with the keyboard still in it when it was.
`s.focus(key)` puts the keyboard in a component, as
[Inputs](/components/inputs) shows, and `s.highlight(key)` puts a frame
around one, as [Feedback](/components/feedback) shows.
`ui.Button(form=key)` finds its form.
A key that several components have names them all: a reset reaches each
of them, and the keyboard goes to the first on the page.
A key is any text, a path or an address included. A slash in it is part
of the key, so `audit` does not name a component keyed `nav/audit`.

`hidden=True` keeps a component in the tree without showing it, so its
browser-side state survives. It is sent to the browser all the same, so
it is no way to keep something from the person: what they may not see is
left out of the page. `cls` adds Tailwind classes for a spacing or sizing
tweak.

What the browser keeps of a page ends when the person goes to another
path: the text typed into a form, an input the page does not hold, the
open tab of a strip, how a table is sorted. `/orders/1` and `/orders/2`
are two paths, though one page function draws both. A sidebar, an
assistant and the page's header keep theirs.

Everything is kept when the path is the same and only its query changed.
A list that should stay as it is while the detail beside it changes
keeps which one is chosen in state and stays on its page, and a draft
that should outlive its page is kept in state too.

The fields of such a detail need the id of the record in their `key`, as in
`key=f"note-{order.id}"`. Without it the field of one record is the field of
the next one, and what is typed while the next one is on its way is stored
there. One key on the component around them, a `ui.Stack` or a `ui.Card`,
does it for all of them.

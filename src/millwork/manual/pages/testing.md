---
title: Testing
order: 4
description: TestApp drives a session without a browser. Find, act, answer, and read what the tab would have seen.
related: /state/state-and-handlers, /running/development
---

# Testing
<!-- keywords: pytest, unit test, end to end, automation, assert -->

A page is a function of state, handlers change state, and the wire is a
list of messages. That lets a test run the real session, dispatcher, tasks
and render with no socket and no browser. `millwork.testing.TestApp` opens
a page, the test clicks and types through the real event path, and then
reads the state and the messages a tab would have received.

How a page looks is not a test's to say. `millwork shot` saves a picture
of one, as [Development](/running/development#a-picture-of-a-page)
describes.

## A test

```python
from millwork import ui
from millwork.testing import TestApp


async def test_a_click_counts(app):
    async with TestApp(app).open("/") as page:
        assert page.find("count").props["content"] == "count 0"
        await page.click("more")
        assert page.state.n == 1
        assert page.find("count").props["content"] == "count 1"
        assert page.last_patch is not None
```

Tests are `async def`, run by pytest-asyncio in auto mode. millwork does
not bring pytest-asyncio along, so the app's project adds it to its test
dependencies and sets the mode in `pyproject.toml`.

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

`open(path)`
runs the page's `connect` and the first render and yields a `Page`.
The first `open` of a `TestApp` runs the app's `on_startup` hooks first,
as a server does when it starts, so a hook that warms up a client or
opens a connection does that in a test too.
Leaving the block closes the session, `close` hook included, and a hook
that raises fails the test there. `open(path,
user=User(...))` signs a person in. Without one, a gated page raises
`Forbidden`. So does a page whose `allow=` rule refuses that user, and a
`connect` that raises `NotFound` or `Forbidden` raises it from `open`
too, which makes a test of its own. `open(path,
state=State(...))` starts from a prepared state and skips `connect`.
`open(path, visitor="a")` opens the page from a browser with that visitor
id, in an app that [identifies its visitors](/pages/visitors).

## Finding things

`page.find(ui.Table)` is the first node of a type, `page.find("more")` the
node with that key, and `find_all` every one of them. `within=` looks
inside one node only, so `page.find("save", within="orders")` is the save
button of the card with the key `orders` when every card has one.
Any other keyword is a prop the node has to have, so
`page.find(ui.Button, label="Delete")` is the button that says Delete.
`page.find_all(ui.Custom)` finds the app's own components, and the `type`
of each is the name it goes by. Its `props` are the ones the component
was given in `props=`, side by side with the catalogue's own, so
`page.find(ui.Custom, chosen="5")` finds it by one of them, and each of
its events shows as `on_<name>: True`. A found node has `id`, `type`, `props` as
they would go to the tab, `children`, which are the ids of the nodes under it, and, on a table, `rows`. A chart
has no `rows`. What it sends to the tab is in `props["data"]`, where the
column named by `x=` goes by `x` and the others keep their names. `page.text()` is every string a person can read on the page, for a quick
"is it there". That takes in what is not shown at the moment, such as
the inside of a closed sheet. The name of an icon, a size, where a link goes and what
is in `cls` are not among them. `page.state` is the live state and `page.session` the session
itself.

A [lazy part](/components/layout#lazy-parts) in a tab that is not open is
found as it was last drawn, which is what a browser holds. A test opens
the tab first, with `change`.

## Acting

Each action is an event through the real dispatcher, followed by the real
render. There is `click(node)`, `change(node, value)`, `submit(form,
draft)` with a dict or a model instance, `select(table, keys)`,
`choose(menu, item)` for an item of a `DropdownMenu` by its id or label,
`action(node, id, key)` for a row or card action and for an action
under an answer in a `Chat`, where the key is the message, `move(row, to,
into=)` for a row of a `Sortable` dragged to a place in its list or in
another, `move_row(table, key, to)` for a row of a `Table`, `edit(table, key,
column, value)` for a cell of one that is typed over, `upload(node, path,
field=)`, which runs every check an upload gets and returns the `FileRef`,
which for a form is the value of its file field in the draft,
`send(chat, text, files=)`, `stop(chat)`, `navigate(path)`, and `event(node,
name, payload)` for anything else. A draft that is refused does not
raise in the test. The form is told, as in a tab, and `page.issues()`
has what it was told as `(pointer, message)` pairs, empty when the draft
was taken. `cancel(form)` presses a form's cancel button.
On an `Input` or a `Textarea`, `submit(field, text)` types the text and
enters it, with Enter or with Ctrl+Enter in a `Textarea`, and sends what
a tab sends then. That is the text to `on_change` when the field has
one, the text to `on_submit`, and from a field with `clear_on_submit`
its new, empty value to `on_change`.
On `ui.Tabs`, `change(tabs, "history")` opens the tab with that id. A
click on a `Checkbox` or a `Switch` with `checked` turns it to its other
value. One with `default_checked` keeps its value in the browser, where
a test cannot read it, so the test says what it turns to with `change`.

An action the page does not take fails the test with a `LookupError`
that names the node. That is an event for a node that has no handler for
it, anything sent to a node that is disabled, hidden, in something
hidden or in a closed dialog or sheet, a value its component could not
have sent, a click on a button that is loading, and a submit of a
read-only form. In a browser
such an action does nothing, so a test that passed on one would have
checked nothing. A custom component is the exception to hidden. A tab
keeps it running while it does not show, so `page.event` with an event
it emits is taken. A disabled `Chat` still takes `stop`, feedback and a
message's actions, and a disabled or read-only `Form` that has a Cancel
still takes `cancel`.

A click on a `Button` with `form=` submits that form in a browser. The
draft is the test's to give, so the test calls `submit(form, draft)`.
The draft goes through the check a tab's does. A field the form does not
show holds what `initial` held, whatever the draft says. The rows of a
list are the rows the form opened with, in their order, with any further
ones new. A test that removes or moves rows says which row each one was
with `"@row"`, counted from 0, so `{"@row": 2, "title": "C"}` alone is a
form that lost its first two rows.

A click on a link to a path that `app.route` or `app.mount` serves
leaves the session on its page. The browser is told to ask for the
address, with the command named `load`, and its path is
`page.commands[-1].args["path"]`. The route itself is tested with
Starlette's `TestClient`.

`request(node, name, payload)` asks a handler and returns its answer as
the tab would get it. That is what a custom component does with
`request`, and what a `Combobox` with `on_search` does as someone types,
under the name `"search"` with the text typed.
`await page.request("who", "search", "ad")` is the list of options the
search found. A request the page does not take raises `LookupError`.

A file that is refused raises `millwork.files.Reject`, whose message is
the reason. A `FileUpload` with `on_reject` is told first, with the
reason a browser would show. What a browser could not send is refused
the same way: a file for a form field that takes none, and a file sent
to a `Chat` without `attachments`. A `FileUpload` without `on_upload`
keeps the file and sends no event, as in a browser, and a disabled one
takes no file, which is a `LookupError` like any action on a disabled
node.

An event of a custom component is sent by its name, with the payload the
component would emit.

```python
async def test_picking_a_card_keeps_it(app):
    async with TestApp(app).open("/") as page:
        await page.event("deck", "pick", "5")
        assert page.state.picked == "5"
        assert page.find("deck").props["chosen"] == "5"
```

```python
async def test_the_form_rejects_a_short_name(app):
    async with TestApp(app).open("/") as page:
        form = page.find(ui.Form)
        await page.submit(form, {"project_name": "x"})
        assert [pointer for pointer, _ in page.issues()] == ["/project_name"]
        assert page.state.settings is None
```

## Questions and tasks

A click on a `Download` is the download its button starts. The file is
in the session by the id the tab was told, so its text is
`page.session.files.get(page.commands[-1].args["id"]).path.read_text()`.
What a handler put on the clipboard with `s.clipboard` is the command
named `clipboard`, and its text is `page.commands[-1].args["text"]`.
A handler that calls `s.confirm` or `s.ask` stops and waits. The test sees
the dialog on the page and answers it with `page.answer(value)`, `False`,
or `None` for a dismissal. The question is the dialog's `title`, and the
text under it is a `ui.Text` in the dialog, so `page.text()` has both.
A row action or a menu item with `confirm` asks the same way. So
`page.action` and `page.choose` return with the question on the page,
and the handler runs once `page.answer(True)` has answered it.
A reply that calls `reply.ask` waits the same way. `page.send` returns
with the question open, `page.outline(as_text=True)` has it with its
options, and `page.answer("yes")` presses the option with that value.
A task started by a handler has run by the time
the action returns, and `page.session.tasks[-1]` has its `ok`, `result`
and `progress`. A chat turn's chunks are in `page.stream`, in order, in
the AI SDK's UI message stream format, where each
`{"type": "text-delta", "delta": ...}` carries some of the reply's words.
The finished reply is easier to check on the thread, as
`page.session.chat(key).messages[-1].text`.

What stands under a message is pressed by its event, with the message's
id in the payload. An action of the app's own has `page.action` as well.

```python
async def test_what_is_under_a_message(app):
    async with TestApp(app).open("/") as page:
        await page.send("chat", "hi")
        asked, answer = page.session.chat("chat").messages
        await page.action("chat", "save", answer)
        rated = {"id": answer.id, "value": "down", "comment": "Too short"}
        await page.event("chat", "feedback", rated)
        await page.event("chat", "regenerate", {"id": answer.id})
        await page.event("chat", "edit", {"id": asked.id, "text": "hello"})
```

The `value` of feedback is `"up"`, `"down"` or `None` to take it back.
`page.find(ui.Dialog)` finds the first dialog of the page, open or not.
In a page with a dialog of its own, `page.find(ui.Dialog, open=True)`
finds the question.

An event that names no message of the chat, or an action the chat does
not have, fails the test like any other the page does not take.

```python
async def test_wiping_asks_first(app):
    async with TestApp(app).open("/") as page:
        await page.click("wipe")
        assert page.find(ui.Dialog).props["title"] == "Wipe?"
        await page.answer(False)
        assert page.state.count == 0
        await page.click("wipe")
        await page.answer(True)
        assert page.state.count == -1
```

## Routes

A route of the app's own has no session, so it is tested with
Starlette's `TestClient`, on `app.asgi`. A recent Starlette runs that
client on `httpx2`, which goes into the project's test dependencies.
With only the `httpx` that millwork brings, it warns that `httpx` is
deprecated.

```python
from starlette.testclient import TestClient


def test_the_export_is_its_makers_alone(app):
    with TestClient(app.asgi) as client:
        assert client.get("/reports/1.pdf").status_code == 404
```

The client starts and stops the app, unless a page of `TestApp` is open.
Then the app is running already, and a test can call a route and see what
the page makes of it.

## What the tab would have seen

`page.messages` is every message the server sent. `patches`,
`last_patch`, `commands` (toasts, downloads, navigations, form issues),
`toasts` as plain text, `notices` as toasts that each have a `message`,
a `tone` and a `title`, as in `page.notices[-1].tone`,
`stream` and `errors` are views on it.
`toast_action("Undo")` presses the button of the latest toast that has
one. `settle()` waits until the session has nothing left to do. Running
tasks and spawned work are awaited, the coalesced render runs at once,
and a handler waiting on an open question is left for `answer`. A quiet
task is not waited for, since it waits for something outside the session,
and after ten seconds `settle` gives up and names what still runs. Every
action settles before it returns, so a test can read the result on the
next line.

A test of what a page shows while a task runs starts the action as work
of its own and waits for the page to catch up, as a tab would.

```python
async def test_an_import_can_be_canceled(app, tmp_path):
    big = tmp_path / "big.csv"
    big.write_text(big_csv())
    async with TestApp(app).open("/import") as page:
        started = asyncio.create_task(page.upload("file", big))
        while not page.find_all("cancel"):
            await asyncio.sleep(0.01)
        await page.click("cancel")
        await started
        assert page.session.tasks[-1].status == "cancelled"
```

A task that fails and that no handler awaits is reported like a handler
that raised, so a strict harness raises it in the test, and `strict=False`
lists it in `page.failures` next to the toast a running app would show.

What the app's own code raises, in a page function, a handler or a hook,
is raised in the test, with a note saying where, so the traceback points
at the cause rather than at a failure page or a toast. `TestApp(app,
strict=False)` leaves such failures in the log and in `page.failures`,
which is how a running app treats them.

`page.outline()` is the page as data, as the app's own `s.outline()`
gives it, for a test of what an assistant is told. `page.marks` is the
highlights the tab has. `page.touch(name)` gets to a highlighted
component as a person does, and `page.time_out(name)` lets the time of
one run out.

## Two sessions

One `TestApp` opens as many pages as the test asks for, each a session
of its own. What one of them changes for the others, with a
[signal](/state/accessing-the-session), is there once they have settled.

```python
async def test_an_order_shows_for_everyone(app):
    t = TestApp(app)
    async with t.open("/orders") as ada, t.open("/orders") as cy:
        await ada.submit("new", {"customer": "Kestrel Books", "amount": 980})
        await cy.settle()
        assert len(cy.find("orders").rows) == 1
```

A page opened with `state=` skips its `connect` hook and so follows
nothing. `await t.shutdown()` stops what the app spawned for itself and
then runs its shutdown hooks, as a served app does when it stops.

## Running one here

The manual can run a test on itself. The button below builds a small app,
opens it through `TestApp`, clicks, and reports what the assertions said.

```python live
import millwork as mw
from pydantic import BaseModel
from millwork.testing import TestApp


class Count(BaseModel):
    n: int = 0


def tiny_app() -> mw.App:
    app = mw.App("tiny", state=Count, public=None)

    @app.page("/")
    def home(s):
        return ui.Page(
            ui.Text(f"count {s.state.n}", key="count"),
            ui.Button("more", key="more", on_click=lambda s, _: setattr(s.state, "n", s.state.n + 1)),
        )

    return app


class Outcome(BaseModel):
    text: str = "Not run yet."


async def run_test(s, _):
    try:
        async with TestApp(tiny_app()).open("/") as page:
            assert page.find("count").props["content"] == "count 0"
            await page.click("more")
            assert page.state.n == 1
            assert page.find("count").props["content"] == "count 1"
            ops = [op.op for op in page.last_patch.ops]
        s.state.outcome.text = f"Passed. The click produced a patch with {ops}."
    except AssertionError as exc:
        s.state.outcome.text = f"Failed: {exc}"


def example(s):
    return ui.Row(
        ui.Button("Run the test", icon="play", on_click=run_test),
        ui.Text(s.state.outcome.text, variant="muted"),
        gap=4,
    )
```

"""Drive an app from a test: the real session, dispatcher, tasks and render, no socket.

``TestApp(app).open(path)`` yields a ``Page`` whose
actions are events through ``Session.dispatch``; what the server would have
sent to a tab is collected in ``messages``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import mimetypes
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, get_args, get_origin
from zoneinfo import ZoneInfo

from millwork import offers
from millwork.auth import Forbidden
from millwork.connection import Connection
from millwork.files import FileRef, Reject, _read_chunks, fits
from millwork.forms import START, marked, unmarked
from millwork.nodes import Component
from millwork.protocol import (
    Command,
    Event,
    Mount,
    Patch,
    Reply,
    Request,
    ServerError,
    Stream,
    server_message,
)
from millwork.scope import Scope
from millwork.session import Session, names
from millwork.ui import Button, Checkbox, Custom, Input, Link, Switch, Tabs, Textarea
from millwork.ui.chat import Chat
from millwork.ui.files import Download, FileUpload
from millwork.ui.form import Form
from millwork.visitors import Visitor

if TYPE_CHECKING:
    from millwork.app import App
    from millwork.protocol import Node

# How long to let a handler run between looks at whether it is waiting on the user.
_TICK = 0.01


class Found:
    """A node of the current tree, with the component that produced it."""

    def __init__(self, node: Node, component: Component | None) -> None:
        self.id = node.id
        self.type = node.type
        self.props = node.props
        if node.type == "Form":
            # What the form opens with, as the page gave it. On the wire each
            # row also says which row it is and the start which start it is,
            # which ``submit`` sees to.
            given = getattr(component, "initial", None) is not None
            self.props = {
                **node.props,
                "initial": unmarked(node.props.get("initial")) if given else None,
                "schema": unmarked(node.props.get("schema")),
            }
        self.children = node.children
        self.component = component

    @property
    def rows(self) -> list[dict[str, Any]]:
        """A Table's rows as the tab receives them."""
        rows = self.props.get("rows")
        return list(rows) if isinstance(rows, list) else []

    def __repr__(self) -> str:
        return f"<{self.type} {self.id}>"


class Page:
    """One open session, driven from the test and observed on its wire."""

    def __init__(self, session: Session[Any], strict: bool = True) -> None:
        self.session = session
        self.messages: list[Any] = []
        self.failures: list[tuple[str, BaseException]] = []
        """What the app's code raised, in order: ``(where, exception)``."""
        self._strict = strict
        self._tab: asyncio.Task[Any] | None = None
        self._conn: Connection | None = None
        session.on_failure = self._failed
        session.on_unheard = self._unheard
        self._deaf: list[tuple[str, str]] = []
        self._tagged = 0
        self._requests = 0

    def _said_goodbye(self) -> bool:
        return self._tab is None or self._tab.done()

    def _heard_everything(self) -> bool:
        conn = self._conn
        if conn is None or conn.closed:
            return True
        return conn.cursor == self.session.outbox.seq and not conn._lane

    def _failed(self, where: str, exc: BaseException) -> None:
        self.failures.append((where, exc))

    def _unheard(self, event: Event, why: str) -> None:
        self._deaf.append((event.node, why))

    def _in_reach(self, found: Found) -> None:
        """Raise for a node that takes nothing: one that is hidden or in
        something hidden, or in a dialog or a sheet that is closed. A
        custom component goes on running while it is hidden, as a tab
        keeps it there, and what it emits is its own doing and no press of
        a person's. Everything else is acted on by someone who has to see it."""
        tree = self.session.tree
        own = isinstance(found.component, Custom)
        why = offers.veiled(tree, found.id, own) if tree is not None else None
        if why is not None:
            raise LookupError(f"{found!r} {why}")

    async def _send(self, found: Found, *events: tuple[str, Any]) -> None:
        """Events for one node through the real dispatcher, then everything
        they set off. One the page does not take raises ``LookupError``."""
        self._in_reach(found)
        seen = len(self._deaf)
        # A component of the app's own waits to hear of what it emits, as
        # it does in a tab, so the session says ``heard`` for each.
        own = isinstance(found.component, Custom)
        for name, payload in events:
            tag = None
            if own:
                self._tagged += 1
                tag = f"t{self._tagged}"
            self.session.event(Event(node=found.id, name=name, payload=payload, tag=tag))
        await self.settle()
        for node_id, why in self._deaf[seen:]:
            if node_id == found.id:
                raise LookupError(f"{found!r} {why}")

    def _raise_failures(self) -> None:
        """In a strict harness, what the app raised is raised in the test, where the
        traceback points at the cause instead of at a failure page or a toast."""
        if not self._strict or not self.failures:
            return
        where, exc = self.failures[0]
        exc.add_note(f"raised by {where}")
        raise exc

    # ------------------------------------------------------------- reading

    @property
    def tree(self) -> dict[str, Node]:
        return self.session.tree.nodes if self.session.tree is not None else {}

    @property
    def state(self) -> Any:
        return self.session.state

    def find_all(
        self,
        what: type[Component] | str,
        *,
        within: Found | str | None = None,
        **props: Any,
    ) -> list[Found]:
        """Every node of a component type, or with a key (or a full id).

        A type finds its subclasses too, so ``ui.Custom`` finds every custom
        component, and ``found.type`` says which one each is. ``within``
        narrows the search to what is inside one node, for a key that several
        cards or rows each have. Any other keyword is a prop the node has to
        have with that value: ``find_all(ui.Button, label="Delete")``."""
        tree = self.session.tree
        if tree is None:
            return []
        inside = None
        if within is not None:
            scope = within if isinstance(within, Found) else self.find(within)
            inside = scope.id + "/"
        out = []
        for node_id, node in tree.nodes.items():
            if inside is not None and not node_id.startswith(inside):
                continue
            component = tree.components.get(node_id)
            if isinstance(what, str):
                hit = names(what, node_id, component, tree.above)
            else:
                hit = isinstance(component, what) or node.type == what.type
            if hit and all(_has(node, component, k, v) for k, v in props.items()):
                out.append(Found(node, component))
        return out

    def find(
        self,
        what: type[Component] | str,
        *,
        within: Found | str | None = None,
        **props: Any,
    ) -> Found:
        """The first node of a component type, or with a key; raises when
        there is none. ``within`` looks inside one node only, and any other
        keyword is a prop it has to have: ``find(ui.Button, label="Delete")``."""
        found = self.find_all(what, within=within, **props)
        if not found:
            name = what if isinstance(what, str) else what.__name__
            having = "".join(f" with {k}={v!r}" for k, v in props.items())
            where = "on the page" if within is None else f"in {within!r}"
            raise LookupError(f"no {name}{having} {where}")
        return found[0]

    def outline(self, **how: Any) -> Any:
        """The page as data, as ``s.outline()`` gives it to the app."""
        return self.session.outline(**how)

    def text(self) -> str:
        """Every string prop of the tree, for a quick "is it there" check. A
        prop that picks from a fixed set, a variant or an alignment, is not
        text and is left out. So is the name of an icon, a size such as a
        width, where a link goes and ``cls``, none of which a person reads
        on the page. Of a form it has what stands at the fields: the labels,
        the help, the placeholders and the choices."""
        parts: list[str] = []
        built = self.session.tree
        components = built.components if built is not None else {}
        for node in self.tree.values():
            component = components.get(node.id)
            fields = type(component).model_fields if component is not None else {}
            for name, value in node.props.items():
                if name in _NOT_READ or not isinstance(value, str):
                    continue
                if name == "name" and node.type == "Icon":
                    # Which icon it is. A file's name, in the same prop, is read.
                    continue
                if not _is_choice(fields.get(name)):
                    parts.append(value)
            schema = node.props.get("schema")
            if node.type == "Form" and isinstance(schema, dict):
                parts.extend(_form_text(schema.get("fields", [])))
        return "\n".join(parts)

    @property
    def patches(self) -> list[Patch]:
        return [m for m in self.messages if isinstance(m, Patch)]

    @property
    def last_patch(self) -> Patch | None:
        patches = self.patches
        return patches[-1] if patches else None

    @property
    def commands(self) -> list[Command]:
        return [m for m in self.messages if isinstance(m, Command)]

    @property
    def toasts(self) -> list[str]:
        return [n.message for n in self.notices]

    @property
    def notices(self) -> list[Notice]:
        """Every toast shown, as a ``Notice`` with its ``message``, ``tone``
        and ``title``."""
        return [
            Notice(
                str(c.args.get("message", "")),
                str(c.args.get("tone") or "default"),
                c.args.get("title") if isinstance(c.args.get("title"), str) else None,
            )
            for c in self.commands
            if c.name == "toast"
        ]

    @property
    def stream(self) -> list[dict[str, Any]]:
        """Every chunk the chats on the page streamed, in order, in the AI SDK's
        UI message stream format. A reply runs from ``{"type": "start"}`` to
        ``{"type": "finish"}``, and its words are the ``delta`` of each
        ``{"type": "text-delta"}`` chunk.

        The finished reply is easier to read off the thread, as
        ``page.session.chat(key).messages[-1].text``."""
        return [m.chunk for m in self.messages if isinstance(m, Stream)]

    @property
    def errors(self) -> list[str]:
        return [m.message for m in self.messages if isinstance(m, ServerError)]

    # ------------------------------------------------------------- acting

    async def event(self, node: Found | str, name: str, payload: Any = None) -> None:
        """One event through the real dispatcher, then everything it set off.

        An event the page does not take raises ``LookupError``: one for a
        node that has no handler for it, or that is disabled. In a tab that
        is a press that does nothing, so a test that passes on one has
        checked nothing."""
        found = node if isinstance(node, Found) else self.find(node)
        await self._send(found, (name, payload))

    async def click(self, node: Found | str) -> None:
        """Click it. A ``Download``'s button starts the download, so that is
        what clicking one does here, and a ``Link`` or a button with an
        ``href`` to a page of the app takes the session there. One to a
        route or a mount of the app leaves the session where it is, with a
        ``load`` command for the tab. One that
        leaves the app does nothing here, as the session sees nothing of it.
        A ``Checkbox`` or a ``Switch`` whose value the page holds goes to the
        other of its two values. One that keeps its own value takes
        ``change`` with the value, since what a tab holds is not known here."""
        found = node if isinstance(node, Found) else self.find(node)
        component = found.component
        self._in_reach(found)
        for off in ("disabled", "loading"):
            if getattr(component, off, False):
                raise LookupError(f"{found!r} is {off}")
        if isinstance(component, Checkbox | Switch):
            if "checked" not in component.model_fields_set:
                raise LookupError(
                    f"{found!r} keeps its own value, in the tab, which a test does not "
                    "have: say what it turns to with page.change(node, True or False)"
                )
            await self.change(found, not component.checked)
            return
        if isinstance(component, Button) and component.form and component.on_click is None:
            raise LookupError(
                f"{found!r} submits the form {component.form}, "
                "whose draft is the test's to give: use page.submit(form, draft)"
            )
        href = getattr(found.component, "href", None)
        if isinstance(found.component, Button | Link) and href is not None:
            inside = href.startswith("/") and not href.startswith(("/_mw/", "/public/"))
            if inside and found.component.target == "_self":
                await self.navigate(href)
            return
        name = "download" if isinstance(found.component, Download) else "click"
        await self.event(found, name)

    async def request(self, node: Found | str, name: str, payload: Any = None) -> Any:
        """Ask a handler of a node and give its answer as the tab would get
        it: what a custom component does with ``request(name, payload)``,
        and a ``Combobox`` with ``"search"`` and the text typed. The page is
        not drawn for it.

        A request the page does not take raises ``LookupError``: one for a
        node that has no handler by that name, or that is disabled or
        hidden. A handler that raises fails the test, and in a harness that
        is not strict it raises ``RuntimeError`` here with what the tab is
        told."""
        found = node if isinstance(node, Found) else self.find(node)
        self._in_reach(found)
        if getattr(found.component, "disabled", False):
            raise LookupError(f"{found!r} is disabled")
        conn = self.session.conn
        if conn is None:
            raise LookupError("the session has no tab to answer")
        self._requests += 1
        asked = f"test-{self._requests}"
        self.session.request(
            conn, Request(node=found.id, name=name, request=asked, payload=payload), None
        )
        await self.settle()
        for message in reversed(self.messages):
            if isinstance(message, Reply) and message.request == asked:
                if message.error == "unknown request":
                    raise LookupError(f"{found!r} takes no {name!r} request")
                if message.error is not None:
                    raise RuntimeError(message.error)
                return message.payload
        raise RuntimeError(f"the {name!r} request to {found!r} got no answer")

    async def toast_action(self, label: str) -> None:
        """Press the button of the latest toast that has one with this label."""
        for command in reversed(self.commands):
            action = command.args.get("action") if command.name == "toast" else None
            if isinstance(action, dict) and action.get("label") == label:
                token = action["id"]
                break
        else:
            raise LookupError(f"no toast with a {label!r} button")
        if token not in self.session._toast_actions:
            raise LookupError(f"the {label!r} button was already pressed, or its toast is gone")
        self.session.event(Event(node=f"toast:{token}", name="action"))
        await self.settle()

    async def change(self, node: Found | str, value: Any) -> None:
        """An input's new value, as the tab would send it. On ``Tabs`` it is
        the tab to open, by its id: the tab's ``on_change`` runs, and the
        lazy parts under it go by the new choice as they do in a browser."""
        found = node if isinstance(node, Found) else self.find(node)
        tabs = found.component
        if not isinstance(tabs, Tabs):
            await self._send(found, ("change", value))
            return
        if value not in tabs.open_tabs():
            raise LookupError(f"{found!r} has no tab {value!r} that can be chosen")
        events: list[tuple[str, Any]] = []
        if tabs.on_change is not None or "value" in tabs.model_fields_set:
            events.append(("change", value))
        if "value" not in tabs.model_fields_set:
            # Tabs that own their choice say which one is open.
            events.append(("@show", value))
        await self._send(found, *events)

    async def submit(self, node: Found | str, draft: Any) -> None:
        """Submit a form's draft (a dict or a model instance) as the tab would.
        The rows of a list are taken as the rows the form opened with, in
        their order, so a row keeps what it held unshown, such as its id.
        A row with ``"@row"`` is the row of that place instead, counted
        from 0, which is how a draft says that rows were removed or moved.

        On an ``Input`` or a ``Textarea`` the draft is the text, typed just
        before and entered with Enter, or Ctrl+Enter in a ``Textarea``. The
        field gets what a tab sends then. That is the text for ``on_change``
        when there is one, the text for ``on_submit``, and from a field
        with ``clear_on_submit`` its new, empty value for ``on_change``."""
        found = node if isinstance(node, Found) else self.find(node)
        field = found.component
        if isinstance(field, Input | Textarea):
            if not isinstance(draft, str):
                raise TypeError(f"{found!r} is submitted with the text typed into it")
            if field.on_submit is None:
                # In a tab the Enter does nothing, and nothing is sent.
                raise LookupError(f"{found!r} has no handler for submit")
            typed = [("change", draft)] if field.on_change is not None else []
            emptied = [("change", "")] if typed and field.clear_on_submit else []
            await self._send(found, *typed, ("submit", draft), *emptied)
            return
        if hasattr(draft, "model_dump"):
            draft = draft.model_dump(mode="json", by_alias=True)
        spec = found.props.get("schema")
        if isinstance(spec, dict) and isinstance(draft, dict):
            # A tab sends each row of a list with the row it was when the
            # form opened, and the draft with the start it was made from.
            # Here the rows are those in their order, any further ones are
            # new, and the start is the form's as it is.
            draft = marked(spec.get("fields", []), draft)
            drawn = self.session.tree.nodes.get(found.id) if self.session.tree else None
            opened = drawn.props.get("initial") if drawn is not None else None
            if isinstance(opened, dict) and START in opened:
                draft.setdefault(START, opened[START])
        await self.event(found, "submit", draft)

    def issues(self, form: Found | str | None = None) -> list[tuple[str, str]]:
        """What a form was told is wrong with the draft it was last sent, as
        ``(pointer, message)`` pairs: what its model refused and what its
        handler raised as ``FormIssues``. Empty when the draft was taken.
        Without ``form`` it is the form that was submitted last."""
        node = None
        if form is not None:
            node = (form if isinstance(form, Found) else self.find(form)).id
        for command in reversed(self.commands):
            if command.name == "form_issues" and node in (None, command.args.get("node")):
                return [(i["pointer"], i["message"]) for i in command.args["issues"]]
        return []

    async def cancel(self, form: Found | str) -> None:
        """Press a form's cancel button."""
        await self.event(form, "cancel", None)

    async def select(self, table: Found | str, keys: list[Any]) -> None:
        """Select rows of a table by key. A key that no row has raises, as
        a person has no such row to press."""
        found = table if isinstance(table, Found) else self.find(table)
        rows = [*(found.props.get("keys") or []), *(found.props.get("selected") or [])]
        for key in keys:
            if key not in rows:
                raise LookupError(f"{found!r} has no row {key!r}")
        await self.event(found, "select", keys)

    async def choose(self, menu: Found | str, item: str) -> None:
        """Choose an item of a ``DropdownMenu``, by its id or its label. An
        item with ``confirm`` then waits for ``answer``, like a button."""
        found = menu if isinstance(menu, Found) else self.find(menu)
        items = getattr(found.component, "items", None) or []
        match = next((i for i in items if i.id == item), None) or next(
            (i for i in items if i.label == item), None
        )
        if match is None:
            raise LookupError(f"{found!r} has no item {item!r}")
        if match.disabled:
            raise LookupError(f"the item {item!r} of {found!r} is disabled")
        await self.event(found, "select", match.id)

    async def edit(self, table: Found | str, key: Any, column: str, value: Any) -> None:
        """Type ``value`` over the cell of a ``Table`` in the row that has
        this key and the column that has this one. The value is what the
        handler gets: a text, a number, or a yes or no."""
        await self.event(table, "edit", {"key": key, "column": column, "value": value})

    async def move_row(self, table: Found | str, key: Any, to: int) -> None:
        """Drag the row of a ``Table`` that has this key to another place,
        counted from 0 among the other rows."""
        await self.event(table, "move", {"key": key, "to": to})

    async def move(self, row: Found | str, to: int, *, into: Found | str | None = None) -> None:
        """Drag a row of a ``Sortable`` to another place: ``to`` among the
        other rows of its list, or of the list ``into`` names, counted
        from 0."""
        found = row if isinstance(row, Found) else self.find(row)
        source = next(
            (n for n in self.tree.values() if n.type == "Sortable" and found.id in n.children), None
        )
        if source is None:
            raise LookupError(f"{found!r} is no row of a Sortable")
        target = (
            source.id if into is None else (into if isinstance(into, Found) else self.find(into)).id
        )
        await self.event(target, "move", {"key": found.id, "source": source.id, "to": to})

    async def action(self, node: Found | str, action: str, key: Any = None) -> None:
        """A row action on a Table (``action`` and the row's key), a card
        action (``action``), or an action under an answer in a Chat
        (``action`` and the message or its id). A row action with
        ``confirm`` then waits for ``answer``, like a button."""
        found = node if isinstance(node, Found) else self.find(node)
        if isinstance(found.component, Chat):
            message = getattr(key, "id", key)
            await self.event(found, "action", {"id": message, "action": action})
            return
        await self.event(found, "action", [action, key] if key is not None else action)

    def _store(self, node_id: str, path: Path | str, field: str | None = None) -> FileRef:
        """Store a file for a node under what the node allows, as an upload
        from a tab is stored. Raises ``Reject``."""
        p = Path(path)
        accept, max_bytes = self.session.upload_spec(node_id, field)
        fits(p.stat().st_size, max_bytes)
        return self.session.app.files.store(
            self.session,
            p.name,
            _read_chunks(p),
            mime=mimetypes.guess_type(p.name)[0],
            max_bytes=max_bytes,
            accept=accept,
            node=node_id,
        )

    async def upload(
        self, node: Found | str, path: Path | str, *, field: str | None = None
    ) -> FileRef:
        """Put a file into the session for a node, as an upload from a tab
        would, with every check that one gets.

        For a ``FileUpload`` with ``on_upload`` the ``upload`` event follows.
        For a ``Form`` the file is stored for the form and returned, to go
        into a draft at ``field``'s pointer; the submit then resolves it.

        A file that is refused raises ``millwork.files.Reject`` with the
        reason. A ``FileUpload`` with ``on_reject`` is told first, as a tab
        tells it.
        """
        found = node if isinstance(node, Found) else self.find(node)
        component = found.component
        if isinstance(component, Form):
            if field is None:
                raise ValueError("uploading to a Form takes field=, the file field's pointer")
        elif not isinstance(component, FileUpload | Chat):
            raise TypeError(f"{found.type} takes no uploads")
        # Before the file is stored, as a tab offers no way to send one.
        self._in_reach(found)
        if getattr(component, "disabled", False):
            raise LookupError(f"{found!r} is disabled")
        try:
            ref = self._store(found.id, path, field)
        except Reject as refused:
            if isinstance(component, FileUpload) and component.on_reject is not None:
                reason = refused.reason
                if refused.key:
                    reason = self.session.text(refused.key, **refused.vars)
                await self.event(found, "reject", {"name": Path(path).name, "reason": reason})
            raise
        if isinstance(component, FileUpload) and component.on_upload is not None:
            await self.event(found, "upload", [ref.model_dump(mode="json")])
        return ref

    async def send(
        self,
        chat: Found | str,
        text: str = "",
        *,
        files: Iterable[Path | str] = (),
        command: str | None = None,
    ) -> None:
        """A chat turn: the message event with text, attachments and a command."""
        found = chat if isinstance(chat, Found) else self.find(chat)
        self._in_reach(found)
        refs = [self._store(found.id, p) for p in files]
        payload = {
            "text": text,
            "files": [r.model_dump(mode="json") for r in refs],
            "command": command,
        }
        await self.event(found, "message", payload)

    async def stop(self, chat: Found | str) -> None:
        """Press stop on a chat's running reply."""
        await self.event(chat, "stop")

    @property
    def marks(self) -> list[dict[str, Any]]:
        """The highlights the tab has, as it was last given them. Each has
        the ``id`` of its component, the ``field`` of a form when it is on
        one, its ``color`` and ``style``, and its ``step`` when it has one.
        One that waits for the steps before it has ``waits``."""
        for message in reversed(self.messages):
            if isinstance(message, Command) and message.name == "marks":
                return [dict(mark) for mark in message.args.get("list") or []]
            if isinstance(message, Mount):
                # A page that is put on the tab brings its marks.
                return [dict(mark) for mark in message.marks]
        return []

    def _mark(self, name: str) -> dict[str, Any]:
        spot = self.session._spot(name)
        for mark in self.marks:
            if spot == (mark["id"], mark.get("field"), mark.get("part")):
                return mark
        raise LookupError(f"nothing is highlighted at {name!r}")

    async def touch(self, name: str) -> None:
        """Get to a highlighted component as a person does: point at it,
        press it or type in it. Its highlight goes, with the steps before
        it. On one that waits for the steps before it, this is the press."""
        mark = self._mark(name)
        payload = {"n": mark["n"], "what": "touched"}
        self.session.event(Event(node=mark["id"], name="@mark", payload=payload))
        await self.settle()

    async def time_out(self, name: str) -> None:
        """Let the time of a highlight that has ``seconds`` run out."""
        mark = self._mark(name)
        if "seconds" not in mark or mark.get("waits"):
            raise LookupError(f"the highlight at {name!r} has no time running")
        payload = {"n": mark["n"], "what": "timed out"}
        self.session.event(Event(node=mark["id"], name="@mark", payload=payload))
        await self.settle()

    async def answer(self, payload: Any = None) -> None:
        """Answer the open ``ask``: ``True``/``False`` press OK or Cancel, a dict
        or model submits the form inside, ``None`` closes the dialog. With no
        dialog open, a question a chat's reply asks is answered with the
        value of one of its options."""
        asks = [a for a in self.session._asks.values() if not a.future.done()]
        if not asks:
            await self._answer_reply(payload)
            return
        ask = asks[-1]
        prefix = self.session._ask_root(ask.request)
        inside = [n for n in self.tree.values() if n.id == prefix or n.id.startswith(prefix + "/")]
        if payload is True or payload is False:
            label = "ok" if payload else "cancel"
            button = next((n for n in inside if n.id.rsplit("/", 1)[-1] == label), None)
            if button is None:
                raise LookupError(f"the ask has no {label} button")
            await self.event(button.id, "click")
            return
        if payload is None:
            await self.event(prefix, "close")
            return
        form = next((n for n in inside if n.type == "Form"), None)
        if form is None:
            raise LookupError("the ask has no form to answer")
        await self.submit(form.id, payload)

    async def _answer_reply(self, value: Any) -> None:
        """Press an option of the question a reply asked last."""
        asked = [
            (ask_id, a)
            for thread in self.session._threads.values()
            for ask_id, a in thread.asked.items()
            if not a.future.done()
        ]
        if not asked:
            raise LookupError("nothing is being asked")
        ask_id, last = asked[-1]
        if value not in last.values:
            raise LookupError(
                f"the question {last.data['question']!r} is answered with one of "
                f"{sorted(last.values)}, not with {value!r}"
            )
        await self.event(last.node, "answer", {"id": ask_id, "value": value})

    async def navigate(self, path: str) -> None:
        """Take the session to another page, and wait for it to connect and render."""
        await self.session.navigate_to(path)
        await self.settle()

    async def settle(self, timeout: float = 10.0) -> None:
        """Wait until the session has nothing left to do, or is waiting on the user.

        Running tasks and spawned work are awaited; a handler blocked on an
        open ``ask`` is left there for ``answer``. A quiet task is not waited
        for: it waits for something outside the session, a change made
        elsewhere, and would never let a test go on. The coalesced render
        runs at once rather than after its timer. After ``timeout`` seconds
        the wait gives up and names what is still running.
        """
        s = self.session
        deadline = asyncio.get_running_loop().time() + timeout
        drawn_late = False
        while True:
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            asking = any(not a.future.done() for a in s._asks.values()) or any(
                thread.asking for thread in s._threads.values()
            )
            # Delayed tasks (``s.later``) are not waited for; a running task or
            # handler that is blocked on an open ask is left for ``answer``.
            running = [t for t in s.tasks if t.status == "running" and not t.quiet]
            # What else the session has under way: handlers in or waiting for
            # their turn, requests, a reply, a page being connected.
            # A child counts until the scope has seen it out, which is a
            # moment after it finished: only then is its turn given back.
            # The work this very wait is part of does not count: a click
            # that a test runs as work of the session, to answer the
            # question it opens, would wait for itself.
            bodies = {t._child for t in s.tasks}
            me = asyncio.current_task()
            working = [c for c in s.scope.children if c not in bodies and c is not me]
            # A page being left or opened, which the session's life does.
            switching = not s.over and (not s.ready or bool(s._wanted))
            late = asyncio.get_running_loop().time() > deadline
            names = [f"task {t.label!r}" for t in running] + [f"{c.get_name()!r}" for c in working]
            if switching:
                names.append("a page switch")
            if s.over and not s.gone.done():
                names.append("the page being closed")
            # Late with nothing left to do is settled: a page that took long
            # to draw has been drawn. One that is due again after a drawing
            # that was late already is asked for without an end.
            if late and (names or (drawn_late and s._render_due)):
                raise RuntimeError(
                    f"the session did not settle in {timeout:g} s; still running: "
                    + (
                        ", ".join(names)
                        or "drawings of the page, which is asked for again each time"
                    )
                )
            if running:
                # The harness waiting is not the app observing the task, so a
                # failure nobody awaits still gets its toast and its report.
                _, still = await asyncio.wait([t._future for t in running], timeout=_TICK)
                if not (still and asking):
                    continue
            if working:
                _, still = await asyncio.wait(working, timeout=_TICK)
                if not (still and asking):
                    continue
            if switching:
                await asyncio.sleep(_TICK)
                continue
            if s.over and not (s.gone.done() and self._said_goodbye()):
                # Over: settled when its page is closed and its tab was told.
                await asyncio.sleep(_TICK)
                continue
            if s._render_due:
                # At once, where a running app waits out its timer.
                drawn_late = late
                s.flush()
                if not s._render_due:
                    continue
            if not self._heard_everything():
                # What the session said is on its way to the tab.
                await asyncio.sleep(0)
                continue
            self._raise_failures()
            return


class _Tab:
    """The harness's end of a connection: what the session says is kept on
    the page, and nothing is ever said back over it."""

    def __init__(self, page: Page) -> None:
        self._page = page
        self._closed: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def send_text(self, data: str) -> None:
        self._page.messages.append(server_message.validate_python(json.loads(data)["msg"]))

    async def send_bytes(self, data: bytes) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        await self._closed
        return {"type": "websocket.disconnect"}

    async def close(self, code: int = 1000) -> None:
        if not self._closed.done():
            self._closed.set_result(None)


@dataclass(frozen=True)
class Notice:
    """A toast as the page showed it."""

    message: str
    tone: str
    title: str | None = None


_MISSING: Any = object()


def _has(node: Node, component: Component | None, name: str, value: Any) -> bool:
    """Whether a node has a prop with this value: as it goes to the tab, or as
    the component holds it, which differ where the wire form is another shape."""
    if node.props.get(name, _MISSING) == value:
        return True
    return component is not None and getattr(component, name, _MISSING) == value


# Props that hold a string nobody reads on the page: which icon, how wide,
# how it is styled, where a link goes, which field tells a table's rows
# apart, the id a button elsewhere submits a form by.
_NOT_READ = frozenset(
    {
        "wrap",
        "icon",
        "prefix_icon",
        "cls",
        "href",
        "row_key",
        "form_id",
        "width",
        "height",
        "max_width",
        "max_height",
        "min_width",
        "min_height",
    }
)


def _form_text(fields: list[dict[str, Any]]) -> list[str]:
    """What a person reads at a form's fields, in the order they stand: each
    field's label, help, tooltip and placeholder, the name of its group, its choices,
    and the same of the fields under it."""
    out: list[str] = []
    groups: set[str] = set()
    for f in fields:
        if f.get("widget") == "hidden":
            continue
        group = f.get("group")
        if group and group not in groups:
            groups.add(group)
            out.append(group)
        out.extend(str(f[k]) for k in ("label", "help", "tooltip", "placeholder") if f.get(k))
        out.extend(str(o["label"]) for o in f.get("options", []) if o.get("label"))
        out.extend(_form_text(f.get("fields", [])))
        item = f.get("item")
        if item:
            # A row has no label of its own. Its fields have.
            out.extend(_form_text(item.get("fields", [])))
            variants = item.get("variants", [])
        else:
            variants = f.get("variants", [])
        for v in variants:
            out.append(str(v["label"]))
            out.extend(_form_text(v["fields"]))
    return out


def _is_choice(field: Any) -> bool:
    """Whether a field's type is a Literal, or a union with one in it."""
    if field is None:
        return False
    annotation = field.annotation
    options = get_args(annotation) if get_origin(annotation) is not Literal else (annotation,)
    return any(get_origin(a) is Literal for a in (*options, annotation))


class TestApp:
    """Build the app once; open pages as sessions without a socket."""

    __test__ = False  # not a pytest collectable, despite the name

    def __init__(self, app: App, *, strict: bool = True) -> None:
        """``strict`` raises in the test what the app's code raised: a page
        function, a handler, a hook. ``strict=False`` leaves it in the log and
        in ``page.failures``, the way a running app treats it."""
        self.app = app
        self.strict = strict
        self._started = False

    async def startup(self) -> None:
        """Run the app's startup hooks, once, before the first page opens."""
        if self._started:
            return
        self._started = True
        self.app._begin()
        for fn in self.app._startup:
            result = fn()
            if asyncio.iscoroutine(result):
                await result

    async def shutdown(self) -> None:
        """Stop what the app spawned for itself and run its shutdown hooks,
        in the order a served app does."""
        self.app.background.cancel()
        await self.app.background.wait(1.0)
        for fn in self.app._shutdown:
            result = fn()
            if asyncio.iscoroutine(result):
                await result
        self._started = False

    @contextlib.asynccontextmanager
    async def open(
        self,
        path: str = "/",
        *,
        user: Any = None,
        state: Any = None,
        visitor: str | None = None,
        timezone: str | None = None,
    ) -> AsyncIterator[Page]:
        """Open a page as a new session: connect (unless ``state`` is given), mount, yield.

        ``visitor`` is the id of the browser the page is opened from, in an
        app that identifies visitors. Two pages opened with the same one are
        two tabs of one browser, and a page opened without is a browser of
        its own.

        ``timezone`` is the time zone of that browser by its name, such as
        ``"Asia/Tokyo"``, for ``s.timezone``. Without it the session has
        none."""
        if visitor is not None and self.app.visitors is None:
            raise ValueError("visitor= needs App(identify_visitors=True)")
        await self.startup()
        resolved = self.app.locate(path)
        if resolved is None:
            raise LookupError(f"no page at {path}")
        page_def, params = resolved
        if self.app.auth is not None and not page_def.public and user is None:
            raise Forbidden("Sign in to continue.")
        verdict = self.app.may(user, page_def, params)
        if not verdict.ok:
            raise Forbidden(verdict.message or self.app.theme.text("forbidden_text"))
        session: Session[Any] = Session(self.app, page_def, params, path)
        session.user = user
        if timezone is not None:
            session.timezone = ZoneInfo(timezone)
        if visitor is not None:
            session.visitor = Visitor(visitor)
        # What a page refuses with is raised in the test, where a running app
        # would land on its page for that.
        session.falls_back = False
        # Drawings wait for the test to settle, and are not made as a handler
        # ends: what a test sees does not depend on how fast it runs.
        session.answers_at_once = False
        page = Page(session, strict=self.strict)
        if state is not None:
            session.state = state
            session.runs_connect = False
        scope = Scope("test harness")
        conn = Connection(_Tab(page), "test")

        async def close() -> None:
            # The page's close hook runs as the session ends.
            try:
                session.dismiss()
                await session.gone
                conn.close()
                await scope.wait(1.0)
            finally:
                self.app.pages_in_a_test -= 1

        if not self.app.admit(session):
            raise RuntimeError("the app has no room for another session")
        self.app.pages_in_a_test += 1
        session.attached(conn, 0)
        page._conn = conn
        page._tab = scope.start(conn.run(), "tab")
        try:
            refused = await session.opened
            if refused is not None:
                raise refused
            # From here the session behaves as in a running app: a page it
            # navigates to runs its connect, and lands on the app's page for
            # what a connect refuses.
            session.falls_back = session.runs_connect = True
            await page.settle()
            yield page
            await page.settle()
        except BaseException:
            await close()
            raise
        # What the close hook raises is the app's code failing like any other.
        seen = len(page.failures)
        await close()
        if self.strict and len(page.failures) > seen:
            where, exc = page.failures[seen]
            exc.add_note(f"raised by {where}")
            raise exc


__all__ = ["Found", "Notice", "Page", "TestApp"]

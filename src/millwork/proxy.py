"""A reverse proxy in front of the app.

With ``App(proxied=True)``, or ``millwork run --proxied``, the process is
behind a reverse proxy and believes what that proxy says: the visitor's
address and scheme from ``X-Forwarded-For`` and ``X-Forwarded-Proto``, and
the visitor's identity from the headers an ``auth.Headers`` provider names.
Whoever can reach the process can then send those headers, so a proxied
app listens where only its proxy connects: a unix socket, a loopback port,
a container network.

Without the switch the headers are ignored, which suits a process that
browsers reach directly, as in development. The middleware records the
switch in the scope as ``millwork.proxied`` for the auth layer.

A process that browsers reach directly also looks at the name it was asked
for. Another site's page can give a name of its own the address of this
machine, and a browser then takes this app for a part of that site: the
page reads it and presses its buttons. So such a process answers to an
address, to a name no public DNS can hold, to its machine's own name and
to the names in ``App(hosts=...)``. Behind a proxy the names are the
proxy's to keep, since the proxy may give the app a name of its own.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from typing import Any

log = logging.getLogger("millwork.proxy")

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Any]]
Send = Callable[[Any], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class Proxied:
    """ASGI middleware: see through the proxy when the app says there is one.

    ``proxied`` is read on every connection, so the switch can be set after
    the app was built, as the CLI does."""

    def __init__(
        self,
        app: ASGIApp,
        proxied: Callable[[], bool],
        serve: ASGIApp | None = None,
        names: Callable[[], Iterable[str]] = tuple,
    ) -> None:
        # ``app`` is the Starlette object, there for whoever reaches for it.
        # ``serve`` is what a connection is handed to, when that is the app
        # with something more in front of it.
        self.app = app
        self.serve = serve or app
        self.proxied = proxied
        self.names = names
        self._own = socket.gethostname().lower()
        self._said_name = False
        self._bad_root: str | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            # The app's own root, noted before any routing: something the app
            # mounts sees a root with the mount's path added, and the cookie's
            # name and the app's URLs go by this one.
            scope["millwork.root"] = scope.get("root_path") or ""
            if not self._root_ok(scope):
                await _refuse(scope, send)
                return
            trusted = bool(self.proxied())
            scope["millwork.proxied"] = trusted
            if trusted:
                _see_through(scope)
            elif not self._answers_to(scope):
                await _misdirected(scope, send)
                return
        await self.serve(scope, receive, send)

    def _answers_to(self, scope: Scope) -> bool:
        """Whether the name a browser asked for is one of this app's."""
        asked = next((v for k, v in scope["headers"] if k == b"host"), b"").decode("latin-1")
        if known_name(asked, self.names(), self._own):
            return True
        if not self._said_name:
            self._said_name = True
            log.warning(
                "a request for %r was refused, and so is every other for a name this "
                "app does not know. Name it in App(hosts=[...]). An app behind a proxy "
                "runs as proxied, and is asked for by any name the proxy lets through",
                asked[:200],
            )
        return False

    def _root_ok(self, scope: Scope) -> bool:
        """The prefix the server was given must be plain path segments; one that
        is not would fail inside every handler, the error page included."""
        from millwork.shell import check_prefix

        root = scope.get("root_path", "")
        if root == self._bad_root:
            return False
        try:
            check_prefix(root)
        except ValueError as exc:
            self._bad_root = root
            log.error("every request refused: %s", exc)
            return False
        return True


# Names under these are in no public DNS, so no site can give one of them
# an address. The last three are what home routers and offices hand out.
_PRIVATE = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".test",
    ".lan",
    ".home",
    ".corp",
)


def host_name(name: str) -> str:
    """A name an app is told it answers to, as it is compared: ``example.com``,
    or ``*.example.com`` for every name under one."""
    plain = name.strip().lower().rstrip(".")
    under = plain.removeprefix("*.")
    wrong = not under or any(c in under for c in "/:@*? ") or under.startswith(".")
    # A browser asks for a name with other letters in its ASCII form, the
    # one that starts with xn--, and that is the form to give here.
    if wrong or not under.isascii():
        raise ValueError(
            f"hosts takes names such as 'app.example.com' or '*.example.com', in "
            f"ASCII, with no scheme and no port, and {name!r} is not one"
        )
    return plain


def known_name(asked: str, names: Iterable[str], own: str = "") -> bool:
    """Whether a ``Host`` header names this app, for a process that browsers
    reach directly. An address does, and so does a name that only this
    machine's own network can resolve: one without a dot, or one under a
    domain kept for private use. Any other name is one of ``names``, where
    ``*.example.com`` stands for every name under it, or the machine's own."""
    name = asked.strip().lower()
    if not name:
        # No browser asks without a name.
        return True
    if name.startswith("["):
        name, _, port = name[1:].partition("]")
    else:
        name, _, port = name.partition(":")
    if port and not (port[0] == ":" and port[1:].isdigit()) and not port.isdigit():
        return False
    name = name.rstrip(".")
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:
        return True
    if "." not in name or name.endswith(_PRIVATE) or name == own:
        return True
    return any(name.endswith(n[1:]) if n.startswith("*.") else name == n for n in names)


async def _misdirected(scope: Scope, send: Send) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    body = (
        b"millwork: this server does not answer to the name it was asked for. "
        b"Name it in App(hosts=[...]). An app behind a proxy runs as proxied."
    )
    await send(
        {
            "type": "http.response.start",
            "status": 421,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"x-content-type-options", b"nosniff"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _see_through(scope: Scope) -> None:
    """The scheme and the visitor's address as the proxy forwarded them. A proxy
    appends the address it saw to ``X-Forwarded-For``, so the last one is the
    proxy's word and anything before it is whatever the browser sent."""
    proto: bytes | None = None
    forwarded: list[bytes] = []
    for name, value in scope["headers"]:
        if name == b"x-forwarded-proto":
            proto = value
        elif name == b"x-forwarded-for":
            forwarded.append(value)
    if proto is not None:
        scheme = proto.decode("latin-1").strip().lower()
        if scheme in ("http", "https", "ws", "wss"):
            if scope["type"] == "websocket":
                scheme = scheme.replace("http", "ws")
            scope["scheme"] = scheme
    if forwarded:
        last = b", ".join(forwarded).decode("latin-1").split(",")[-1].strip()
        host, port = _host_port(last)
        if host:
            scope["client"] = (host, port)


def _host_port(value: str) -> tuple[str, int]:
    """``host``, ``host:port`` or ``[v6]:port``; anything else is kept as given."""
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return value, 0
        rest = value[end + 1 :]
        if rest[:1] == ":" and rest[1:].isdigit():
            return value[1:end], int(rest[1:])
        return value[1:end], 0
    if value.count(":") == 1:
        host, port = value.rsplit(":", 1)
        if port.isdigit():
            return host, int(port)
    return value, 0


def network_of(address: str) -> str:
    """What an address counts as where visitors are counted by address. An
    IPv6 address counts as its /64 network, which is one household or one
    host as a rule, and whoever has one of its addresses can use any. An
    IPv4 address written as an IPv6 one, which is what a socket that takes
    both kinds gives, counts as the IPv4 address it is. Anything else is
    kept as given."""
    if ":" not in address:
        return address
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if not isinstance(ip, ipaddress.IPv6Address):
        return address
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(ip) >> 64 << 64, 64)))


async def _refuse(scope: Scope, send: Send) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1011})
        return
    body = b"millwork: the server's root path is not a valid prefix; see the log"
    await send(
        {
            "type": "http.response.start",
            "status": 500,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        }
    )
    await send({"type": "http.response.body", "body": body})

"""Running under a path prefix: every URL the server writes is under it, every
path inside the app is not, and the prefix comes from the ASGI scope alone."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

import millwork as mw
from millwork import auth, ui

THEME = {
    "fonts": [{"family": "Inter", "src": "/public/fonts/Inter.woff2", "weights": "100 900"}],
    "logo": {"light": "/public/logo.svg", "dark": "/public/logo-dark.svg"},
    "favicon": "/public/favicon.svg",
    "login_image": "/public/login.jpg",
}


def send(ws: Any, msg: dict[str, Any]) -> None:
    ws.send_text(json.dumps({"seq": 1, "msg": msg}))


def recv(ws: Any) -> dict[str, Any]:
    return json.loads(ws.receive_text())["msg"]


def boot_of(html: str) -> dict[str, Any]:
    start = html.index("window.__mw = ") + len("window.__mw = ")
    return json.loads(html[start : html.index(";</script>", start)])


def make_app(tmp_path: Path, **kw: Any) -> mw.App:
    (tmp_path / "theme.json").write_text(json.dumps(THEME))
    app = mw.App("p", public=None, theme=tmp_path / "theme.json", **kw)

    @app.page("/", title="Home")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Link(label="go", href="/other", key="go"))

    @app.page("/other", title="Other")
    def other(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("other", key="t"))

    return app


def test_the_shell_puts_every_url_under_the_prefix(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi, root_path="/sales") as client:
        # The TestClient scope carries root_path without touching the path, so the
        # page is reached with and without the prefix in the path. uvicorn itself
        # prepends the prefix, which is why the proxy strips it.
        for url in ("/sales/", "/"):
            r = client.get(url)
            assert r.status_code == 200, url
            html = r.text
            assert "/sales/_mw/assets/" in html
            assert '<link rel="icon" href="/sales/public/favicon.svg">' in html
            assert "url(/sales/public/fonts/Inter.woff2)" in html
            boot = boot_of(html)
            assert boot["base"] == "/sales" and boot["ws"] == "/sales/_mw/ws"
            assert boot["path"] == "/"  # the app's own path, never the browser's
            # Image paths stay the app's own: the bundle maps them as it renders.
            assert boot["theme"]["logo"] == {
                "light": "/public/logo.svg",
                "dark": "/public/logo-dark.svg",
            }
            assert boot["theme"]["login_image"] == "/public/login.jpg"
        # Nothing of the prefix leaks into the app's view of a path.
        r = client.get("/sales/nope")
        assert r.status_code == 404 and boot_of(r.text)["path"] == "/nope"
        assert client.get("/sales/favicon.ico", follow_redirects=False).headers["location"] == (
            "/sales/public/favicon.svg"
        )


def test_without_a_prefix_nothing_changes(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        boot = boot_of(client.get("/").text)
        assert boot["base"] == "" and boot["ws"] == "/_mw/ws"
        assert boot["theme"]["logo"]["light"] == "/public/logo.svg"


def test_the_prefix_comes_from_the_server_not_a_header(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi) as client:
        headers = {"X-Forwarded-Prefix": "/evil", "X-Script-Name": "/evil"}
        html = client.get("/", headers=headers).text
        assert boot_of(html)["base"] == "" and "/evil" not in html


def test_the_session_speaks_app_paths_under_a_prefix(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app.asgi, root_path="/sales") as client:
        with client.websocket_connect("/sales/_mw/ws") as ws:
            send(ws, {"type": "hello", "path": "/"})
            info = recv(ws)
            assert info["type"] == "session"
            mount = recv(ws)
            assert mount["nodes"]["root/go"]["props"]["href"] == "/other"
            send(ws, {"type": "navigate", "path": "/other"})
            assert recv(ws)["args"] == {"path": "/other", "title": "Other"}
            session = app.sessions[info["id"]]
            assert session.path == "/other" and session.base == "/sales"


def test_the_query_of_a_page_load_reaches_the_tab_and_the_page(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    seen: list[Any] = []

    @app.page("/list", title="List")
    def listed(s: mw.Session) -> ui.Component:
        seen.append((s.path, s.query.get("view", "all"), s.query.getlist("tag")))
        return ui.Page(ui.Text("list", key="t"))

    @app.not_found
    def lost(s: mw.Session) -> ui.Component:
        seen.append((s.path, s.params["path"]))
        return ui.Page(ui.Text("lost", key="t"))

    def opened(client: TestClient, ws_url: str, path: str) -> Any:
        with client.websocket_connect(ws_url) as ws:
            send(ws, {"type": "hello", "path": path})
            assert recv(ws)["type"] == "session" and recv(ws)["type"] == "mount"
        return seen[-1]

    for root in ("", "/sales"):
        with TestClient(app.asgi, root_path=root) as client:
            # The tab is told the address as it was asked for, and says hello
            # with it, so a reload and a link that was sent to someone open
            # the page as it was.
            asked = "/list?view=open&tag=a&tag=b%20c"
            r = client.get(root + asked)
            assert r.status_code == 200 and boot_of(r.text)["path"] == asked
            assert opened(client, f"{root}/_mw/ws", asked) == (asked, "open", ["a", "b c"])
            # Without a query there is none, and a name that is not there
            # has no values. An empty query is none either.
            for bare in ("/list", "/list?"):
                assert boot_of(client.get(root + bare).text)["path"] == "/list"
            assert opened(client, f"{root}/_mw/ws", "/list") == ("/list", "all", [])
            # A page that is not there is not found by its path alone.
            r = client.get(f"{root}/nope?x=1")
            assert r.status_code == 404 and boot_of(r.text)["path"] == "/nope?x=1"
            assert opened(client, f"{root}/_mw/ws", "/nope?x=1") == ("/nope?x=1", "/nope")


async def test_a_query_is_kept_as_an_address_that_passes_for_a_path(tmp_path: Path) -> None:
    from millwork.auth import _safe_next
    from millwork.testing import TestApp

    app = make_app(tmp_path)
    async with TestApp(app).open("/") as page:
        s = page.session
        # A link built from no parameters ends in a question mark, and is
        # the page without a query.
        await page.navigate("/other?")
        assert s.path == "/other" and dict(s.query) == {}
        # A backslash is nothing a path may hold, where it reads as a
        # slash. In a query it is a character like any other, so it is
        # kept, spelled so that the way back to the page is still taken.
        await page.navigate("/other?file=C:\\temp&n=1#top")
        assert s.path == "/other?file=C:%5Ctemp&n=1"
        assert s.query["file"] == "C:\\temp" and s.query["n"] == "1"
        assert _safe_next(s.path) == s.path
    with TestClient(app.asgi) as client:
        boot = boot_of(client.get("/other?file=C:\\temp").text)
        assert boot["path"] == "/other?file=C:%5Ctemp"


def test_an_address_is_no_longer_than_a_tab_may_name(tmp_path: Path) -> None:
    from pydantic import ValidationError

    from millwork.auth import NEXT_LIMIT, _safe_next
    from millwork.protocol import PATH_LIMIT, unpack_client

    app = make_app(tmp_path)
    fits = "/other?q=" + "a" * (PATH_LIMIT - len("/other?q="))
    with TestClient(app.asgi) as client:
        assert client.get(fits).status_code == 200
        assert client.get(fits + "a").status_code == 414
    for kind in ("hello", "navigate"):
        said = {"seq": 1, "msg": {"type": kind, "path": fits}}
        assert unpack_client(json.dumps(said))[1].path == fits
        said["msg"]["path"] += "a"
        with pytest.raises(ValidationError):
            unpack_client(json.dumps(said))
    # The way back through a sign-in rides in a cookie, which holds less. A
    # long query stays behind, and a path that is too long is not gone
    # back to.
    back = "/other?q=" + "a" * NEXT_LIMIT
    assert _safe_next(back[: NEXT_LIMIT - 2]) == back[: NEXT_LIMIT - 2]
    assert _safe_next(back) == "/other"
    assert _safe_next("/" + "a" * NEXT_LIMIT) == "/"
    # What counts is how long the cookie spells it, and a character
    # outside ASCII is six there.
    assert _safe_next("/other?q=" + "é" * 400) == "/other"
    assert _safe_next("/other?q=" + "é" * 300) == "/other?q=" + "é" * 300
    assert _safe_next("/" + "é" * 400) == "/"


async def test_the_query_is_read_once_for_a_path(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    app = make_app(tmp_path)
    async with TestApp(app).open("/?view=open") as page:
        s = page.session
        first = s.query
        assert first is s.query and first["view"] == "open"
        await page.navigate("/other?view=done")
        assert s.query is not first and s.query["view"] == "done"


def test_auth_redirects_and_callbacks_are_under_the_prefix(tmp_path: Path) -> None:
    def on_login(identity: auth.Identity) -> auth.User:
        return auth.User(id=identity.subject, name=identity.subject)

    app = make_app(
        tmp_path,
        secret="s" * 32,
        auth=auth.Auth(
            [auth.Password(lambda u, p: u == "demian" and p == "pw")], on_login=on_login
        ),
    )
    with TestClient(app.asgi, root_path="/sales") as client:
        r = client.get("/sales/other", follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "/sales/_mw/login?next=%2Fother"
        # The query comes back with the page after the sign-in.
        r = client.get("/sales/other?view=open&q=a%20b", follow_redirects=False)
        assert r.headers["location"] == (
            "/sales/_mw/login?next=%2Fother%3Fview%3Dopen%26q%3Da%2520b"
        )
        login = client.get("/sales/_mw/login?next=/other")
        boot = boot_of(login.text)
        assert boot["base"] == "/sales" and boot["login"]["next"] == "/other"
        r = client.post("/sales/_mw/auth/login", json={"username": "demian", "password": "pw"})
        assert r.status_code == 200
        cookie = r.headers["set-cookie"]
        assert "Path=/sales" in cookie
        r = client.post("/sales/_mw/auth/logout")
        assert "Path=/sales" in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]
    # The OAuth callback URL carries the prefix once, through base_url.
    provider = auth.OAuth(
        id="fake",
        label="Fake",
        client_id="c",
        client_secret="s",
        authorize_url="https://idp.example/authorize",
        token_url="https://idp.example/token",
        userinfo_url="https://idp.example/me",
        scopes=["openid"],
    )
    a = auth.Auth([provider])
    a.bind("s" * 32, False)
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "https",
        "server": ("apps.example", 443),
        "root_path": "/sales",
        "path": "/sales/_mw/auth/oauth/fake",
        "query_string": b"",
        "headers": [(b"host", b"apps.example")],
    }
    assert a._callback_url(Request(scope), provider) == (
        "https://apps.example/sales/_mw/auth/oauth/fake/callback"
    )
    # Under a Starlette Mount the outer app's root is "", and base_url would say
    # so; the callback follows the scope's own root_path.
    assert a._callback_url(Request({**scope, "app_root_path": ""}), provider) == (
        "https://apps.example/sales/_mw/auth/oauth/fake/callback"
    )
    a.bind("s" * 32, False)
    to, _, said = a._login_redirect(Request(scope), "/x", "e").headers["location"].rpartition("=")
    assert to == "/sales/_mw/login?next=%2Fx&error" and a.refusal(said) == "e"
    # Only what the app has said itself.
    assert a.refusal("Call 0900") is None
    # The OAuth state cookie is scoped to the prefix like the auth cookie.
    with TestClient(
        mw.App("o", public=None, secret="s" * 32, auth=a).asgi, root_path="/sales"
    ) as c:
        r = c.get("/sales/_mw/auth/oauth/fake?next=/x", follow_redirects=False)
        assert r.status_code == 302 and "Path=/sales" in r.headers["set-cookie"]


def test_apps_side_by_side_each_read_their_own_cookie(tmp_path: Path) -> None:
    """A root app and a prefixed app name their cookies apart, so whatever the
    browser sends along, each app looks up its own."""
    secret = "s" * 32

    def on_login(identity: auth.Identity) -> auth.User:
        return auth.User(id=identity.subject, name=identity.subject)

    def make(name: str) -> mw.App:
        app = mw.App(
            name,
            public=None,
            secret=secret,
            auth=auth.Auth([auth.Password(lambda u, p: True)], on_login=on_login),
        )

        @app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return ui.Page(ui.Text(name, key="t"))

        return app

    root, sales = make("root"), make("sales")
    with TestClient(root.asgi) as c:
        r = c.post("/_mw/auth/login", json={"username": "ada", "password": "x"})
        assert "mw_auth=" in r.headers["set-cookie"] and "Path=/;" in r.headers["set-cookie"]
        root_token = r.cookies["mw_auth"]
    with TestClient(sales.asgi, root_path="/sales") as c:
        r = c.post("/sales/_mw/auth/login", json={"username": "ada", "password": "x"})
        assert (
            "mw_auth_sales=" in r.headers["set-cookie"] and "Path=/sales" in r.headers["set-cookie"]
        )
        sales_token = r.cookies["mw_auth_sales"]
        c.cookies.clear()
        both = f"mw_auth={root_token}; mw_auth_sales={sales_token}"
        assert c.get("/sales/", headers={"cookie": both}, follow_redirects=False).status_code == 200
        # The root app's token is not a sign-in here, under either name: tokens
        # are signed for their app by name, so one secret serves both safely.
        r = c.get("/sales/", headers={"cookie": f"mw_auth={root_token}"}, follow_redirects=False)
        assert r.status_code == 302
        renamed = {"cookie": f"mw_auth_sales={root_token}"}
        assert c.get("/sales/", headers=renamed, follow_redirects=False).status_code == 302
        r = c.post("/sales/_mw/auth/logout", headers={"cookie": both})
        assert (
            "mw_auth_sales=" in r.headers["set-cookie"] and "Path=/sales" in r.headers["set-cookie"]
        )


def test_an_unstripped_prefix_is_said_once_and_a_bad_one_refused(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app(tmp_path)
    with caplog.at_level(logging.WARNING), TestClient(app.asgi, root_path="/sales") as client:
        # The TestClient does not prepend root_path, so a doubled path is what
        # a proxy that forgot to strip would send.
        assert client.get("/sales/sales/").status_code == 404
        assert client.get("/sales/sales/other").status_code == 404
    said = [r.message for r in caplog.records if "must strip" in r.message]
    assert len(said) == 1 and "/sales/" in said[0]
    with caplog.at_level(logging.ERROR), TestClient(app.asgi, root_path="/ventes été") as client:
        r = client.get("/")
        assert r.status_code == 500 and "root path" in r.text
        assert client.get("/x").status_code == 500
    assert len([r for r in caplog.records if "every request refused" in r.message]) == 1


def test_the_favicon_link_is_always_under_the_prefix(tmp_path: Path) -> None:
    app = mw.App("p", public=None)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("x", key="t"))

    with TestClient(app.asgi, root_path="/sales") as client:
        assert '<link rel="icon" href="/sales/favicon.ico">' in client.get("/").text
        assert client.get("/sales/favicon.ico").status_code in (200, 204)


def test_plain_pages_and_theme_reloads_know_the_prefix(tmp_path: Path) -> None:
    (tmp_path / "nobundle").mkdir()
    app = make_app(tmp_path, bundle_dir=tmp_path / "nobundle")
    with TestClient(app.asgi, root_path="/sales") as client:
        r = client.get("/sales/nope")
        assert r.status_code == 404 and 'href="/sales/"' in r.text
        assert "url(/sales/public/fonts/Inter.woff2)" in r.text
    assert app.theme.css("/sales").startswith("@font-face{font-family:'Inter';src:url(/sales/")
    assert app.theme.boot()["login_image"] == "/public/login.jpg"


def test_next_cannot_leave_the_prefix_or_reach_a_framework_route() -> None:
    from millwork.auth import _safe_next

    for bad in (
        "/../evil",
        "/a/../evil",
        "/%2e%2e/evil",
        "/%2E%2E/evil",
        "/..//evil.example",
        "/./_mw/auth/oauth/x",
        "/_mw/login",
        "/_mw",
        "//evil.example",
        "/\\evil.example",
        "",
        None,
        "https://evil.example/",
    ):
        assert _safe_next(bad) == "/", bad
    for good in ("/", "/other", "/a.b/c..d/.hidden", "/a?x=/../y#z", "/_mwx", "/publication"):
        assert _safe_next(good) == good, good


def test_the_prefix_itself_is_validated() -> None:
    from millwork.cli import main
    from millwork.shell import check_prefix, root_of

    assert check_prefix("") == "" and check_prefix("/sales") == "/sales"
    assert check_prefix("/sales/") == "/sales" and check_prefix("/a/b.c") == "/a/b.c"
    for bad in ('/sa"les', "/sales<b>", "/x/../y", "/./x", "sales", "/sa les", "/x)", "//x"):
        with pytest.raises(ValueError):
            check_prefix(bad)
    assert root_of({"root_path": "/sales/"}) == "/sales" and root_of({}) == ""
    with pytest.raises(ValueError):
        root_of({"root_path": '/sa"les'})
    assert main(["run", "app.py", "--root-path", '/sa"les']) == 2

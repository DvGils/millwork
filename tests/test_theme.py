"""Theme: the file validated, rendered into the shell, strings by locale, Header in the tree."""

import json
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

import millwork as mw
from millwork import ui
from millwork.nodes import build
from millwork.shell import Shell
from millwork.theme import STRINGS, Font, Theme


def test_tokens_are_checked_by_name_and_value() -> None:
    with pytest.raises(ValueError, match="unknown theme token"):
        Theme(tokens={"light": {"brand": "#fff"}})
    with pytest.raises(ValueError, match="CSS cannot take"):
        Theme(tokens={"light": {"primary": "red;}</style>"}})
    with pytest.raises(ValueError, match="CSS cannot take"):
        Theme(tokens={"light": {"primary": "url(https://x)"}})
    with pytest.raises(ValueError, match="src .* or url"):
        Font(family="X", src="/public/x.woff2", url="https://fonts.example/x")
    with pytest.raises(ValueError, match="same-origin path"):
        Theme(logo="//evil.example/logo.svg")
    with pytest.raises(ValueError, match="unknown interface strings"):
        Theme(strings={"hello": "hi"})
    with pytest.raises(ValueError, match="locale"):
        Theme(locale="nl_NL; x")


def test_css_head_and_strings() -> None:
    theme = Theme(
        fonts=[
            Font(family="Montserrat", src="/public/fonts/montserrat.woff2"),
            Font(family="Inter", url="https://fonts.example/inter.css"),
        ],
        tokens={
            "light": {"primary": "oklch(0.52 0.17 150)", "radius": "0.5rem"},
            "dark": {"primary": "#9fd"},
        },
        locale="nl",
        strings={"send": "Stuur"},
        logo="/public/logo.svg",
    )
    css = theme.css()
    assert css.startswith(
        "@font-face{font-family:'Montserrat';src:url(/public/fonts/montserrat.woff2)"
    )
    assert "format('woff2')" in css
    # A color under light is the light scheme's alone. A length is for both.
    assert ":root{--radius:0.5rem}" in css
    assert ":root:where(:not(.dark)){--primary:oklch(0.52 0.17 150)}" in css
    assert css.endswith(".dark{--primary:#9fd}")
    assert theme.head() == (
        '<link rel="preload" as="font" type="font/woff2" href="/public/fonts/montserrat.woff2"'
        ' crossorigin><link rel="stylesheet" href="https://fonts.example/inter.css">'
    )
    assert 'href="/sales/public/fonts/montserrat.woff2"' in theme.head("/sales")
    strings = theme.all_strings()
    assert strings["send"] == "Stuur" and strings["sign_in"] == "Sign in"
    assert set(strings) == set(STRINGS)
    assert theme.boot()["logo"] == {"light": "/public/logo.svg", "dark": None}


def test_shell_renders_theme_mode_script_and_boot(tmp_path: Path) -> None:
    (tmp_path / ".vite").mkdir()
    (tmp_path / ".vite" / "manifest.json").write_text(
        json.dumps(
            {"src/main.tsx": {"file": "main-abc.js", "isEntry": True, "css": ["main-abc.css"]}}
        )
    )
    shell = Shell(tmp_path, prefix="/_mw")
    theme = Theme(
        tokens={"light": {"primary": "#123"}},
        density="compact",
        scrollbars="thin",
        locale="nl",
        favicon="/public/favicon.svg",
        mode="dark",
    )
    html = shell.render(title="T", path="/", theme=theme, user={"id": "u", "name": "U"})
    assert '<html lang="nl" data-density="compact" data-scrollbars="thin">' in html
    assert '<style id="mw-theme">:root:where(:not(.dark)){--primary:#123}</style>' in html
    assert '<link rel="icon" href="/public/favicon.svg">' in html
    assert 'localStorage.getItem("mw:mode")' in html
    boot = json.loads(html.split("window.__mw = ")[1].split(";</script>")[0])
    assert boot["theme"]["mode"] == "dark" and boot["theme"]["strings"]["sign_in"] == "Sign in"
    assert boot["user"] == {"id": "u", "name": "U"}
    # Without a theme the shell still carries the style element the dev push targets.
    plain = shell.render(title="T", path="/")
    assert '<style id="mw-theme"></style>' in plain and 'data-density="comfortable"' in plain


def test_the_themes_stylesheet_is_linked_after_the_theme(tmp_path: Path) -> None:
    (tmp_path / ".vite").mkdir()
    (tmp_path / ".vite" / "manifest.json").write_text(
        json.dumps(
            {"src/main.tsx": {"file": "main-abc.js", "isEntry": True, "css": ["main-abc.css"]}}
        )
    )
    shell = Shell(tmp_path, prefix="/_mw")
    theme = Theme(stylesheet="/public/app.css")
    html = shell.render(title="T", path="/", theme=theme, base="/sales")
    # The bundle's styles, then the theme's tokens, then the app's own rules,
    # so each can overrule the one before. Under the prefix like every path.
    link = '<link rel="stylesheet" id="mw-stylesheet" href="/sales/public/app.css">'
    assert html.index("main-abc.css") < html.index('id="mw-theme"') < html.index(link)
    assert theme.boot()["stylesheet"] == "/public/app.css"
    assert "mw-stylesheet" not in shell.render(title="T", path="/", theme=Theme())
    for bad in ("https://cdn.example/x.css", "//cdn.example/x.css", "app.css", "/public/a b.css"):
        with pytest.raises(ValueError, match="stylesheet must be a same-origin path"):
            Theme(stylesheet=bad)


def test_app_picks_up_public_theme_and_serves_the_favicon(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    (public / "theme.json").write_text(
        json.dumps({"favicon": "/public/favicon.png", "density": "compact", "locale": "nl"})
    )
    app = mw.App("t", public=public, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("hi", key="t"))

    assert app.theme.density == "compact" and app.theme.locale == "nl"
    with TestClient(app.asgi) as client:
        r = client.get("/favicon.ico", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/public/favicon.png"
    with pytest.raises(ValueError, match="not valid JSON"):
        (public / "theme.json").write_text("{nope")
        mw.App("t", public=public, bundle_dir=tmp_path)


async def test_a_theme_file_written_while_the_app_runs_is_read_and_shown(tmp_path: Path) -> None:
    from millwork.testing import TestApp

    public = tmp_path / "public"
    public.mkdir()
    app = mw.App("t", public=public, bundle_dir=tmp_path)

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("hi", key="t"))

    async with TestApp(app).open("/") as page:

        def themes() -> list[dict[str, Any]]:
            return [c.args for c in page.commands if c.name == "theme"]

        # There is no file yet, so there is nothing to read and nothing is sent.
        assert not await app.reload_theme()
        assert app.theme.density == "comfortable" and not themes()
        file = public / "theme.json"
        file.write_text(json.dumps({"density": "compact", "tokens": {"dark": {"primary": "#9fd"}}}))
        assert await app.reload_theme()
        await page.settle()
        assert app.theme.density == "compact"
        (sent,) = themes()
        assert sent["css"] == ".dark{--primary:#9fd}"
        assert sent["boot"]["density"] == "compact"
        # A file that is no theme, or that is gone again, leaves the theme as it was.
        file.write_text(json.dumps({"tokens": {"light": {"primry": "#123"}}}))
        assert not await app.reload_theme()
        file.unlink()
        assert not await app.reload_theme()
        await page.settle()
        assert app.theme.density == "compact" and len(themes()) == 1
    # An app that was given its theme as an object has no file to read.
    assert not await mw.App("o", public=public, theme=Theme()).reload_theme()


def test_header_links_become_slots() -> None:
    page = ui.Page(
        ui.Text("body", key="b"),
        header=ui.Header(
            title="App",
            links=[ui.Link(label="Docs", href="/docs", key="docs"), ui.Link(label="x", href="/x")],
            user_menu=False,
        ),
    )
    tree = build(page, "root")
    header = tree.nodes["root/@header"]
    assert header.type == "Header" and header.props["title"] == "App"
    assert header.props["links"] == [
        {"$node": "root/@header/@links.docs"},
        {"$node": "root/@header/@links.1"},
    ]
    assert tree.nodes["root/@header/@links.docs"].props["href"] == "/docs"
    assert header.props["user_menu"] is False
    assert tree.nodes["root"].props["header"] == {"$node": "root/@header"}


def test_shell_picks_up_a_rebuilt_bundle(tmp_path: Path) -> None:
    """A rebuild under a running process has new hashed names; the next page names them."""
    import json
    import os

    from millwork.shell import Shell

    (tmp_path / ".vite").mkdir()
    manifest = tmp_path / ".vite" / "manifest.json"

    def write(name: str, stamp: float) -> None:
        manifest.write_text(json.dumps({"src/main.tsx": {"file": name, "isEntry": True}}))
        os.utime(manifest, (stamp, stamp))

    write("main-old.js", 1_000)
    shell = Shell(tmp_path, prefix="/_mw")
    assert "main-old.js" in shell.render(title="t", path="/")
    write("main-new.js", 2_000)
    html = shell.render(title="t", path="/")
    assert "main-new.js" in html and "main-old.js" not in html


def test_currency_is_an_iso_code_and_reaches_the_boot() -> None:
    import pytest

    from millwork.theme import Theme

    assert Theme().boot()["currency"] == "EUR"
    assert Theme(currency="USD").boot()["currency"] == "USD"
    with pytest.raises(ValueError, match="ISO 4217"):
        Theme(currency="euro")


def test_the_mark_of_a_tooltip_is_the_themes_and_a_question_mark_unless_it_says() -> None:
    import pytest

    from millwork.theme import Theme

    assert Theme().boot()["tooltip_mark"] == "help"
    assert Theme(tooltip_mark="underline").boot()["tooltip_mark"] == "underline"
    with pytest.raises(ValueError):
        Theme(tooltip_mark="star")


def test_a_font_service_is_let_in_by_the_pages_policy_and_said_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    theme = Theme(
        fonts=[
            Font(family="Inter", url="https://fonts.googleapis.com/css2?family=Inter&test=policy"),
            Font(family="Mona", url="https://fonts.bunny.net/css?family=mona&test=policy"),
            Font(family="Own", src="/public/fonts/own.woff2"),
        ]
    )
    with caplog.at_level("WARNING", logger="millwork.theme"):
        app = mw.App("fonts", public=None, bundle_dir=tmp_path, theme=theme)

        @app.page("/")
        def home(s: mw.Session) -> ui.Component:
            return ui.Page()

        with TestClient(app.asgi) as client:
            policies = {client.get("/").headers["Content-Security-Policy"] for _ in range(3)}
    policy = "; ".join(part for part in policies.pop().split("; ") if "script-src" not in part)
    assert not policies or all("script-src" in p for p in policies)
    # Google keeps its font files on a host of their own, the other service
    # next to its stylesheet.
    google, bunny = "https://fonts.googleapis.com", "https://fonts.bunny.net"
    assert f"style-src 'self' 'unsafe-inline' {google} {bunny};" in policy
    assert f"font-src 'self' data: https://fonts.gstatic.com {bunny};" in policy
    # Said when the theme is read, once for each service, and not at a page view.
    said = [r.getMessage() for r in caplog.records if "on every page view" in r.getMessage()]
    assert len(said) == 2 and "Inter" in said[0] and "Mona" in said[1]

    plain = mw.App("plain", public=None, bundle_dir=tmp_path)
    plain.page("/")(lambda s: ui.Page())
    with TestClient(plain.asgi) as client:
        policy = client.get("/").headers["Content-Security-Policy"]
    assert "style-src 'self' 'unsafe-inline';" in policy and "font-src 'self' data:;" in policy
    # A policy of the app's own is sent as it is written.
    own = mw.App("own", public=None, bundle_dir=tmp_path, theme=theme, csp="default-src 'self'")
    own.page("/")(lambda s: ui.Page())
    with TestClient(own.asgi) as client:
        assert client.get("/").headers["Content-Security-Policy"] == "default-src 'self'"


def test_only_a_plain_host_name_goes_into_the_policy() -> None:
    odd = Theme(
        fonts=[
            Font(family="A", url="https://exa mple.com; script-src *"),
            Font(family="B", url="https://user:pw@fonts.example:8443/x.css"),
            Font(family="C", url="https://fonts.example:port/x.css"),
        ]
    )
    assert odd.font_sources() == (["https://fonts.example:8443"], ["https://fonts.example:8443"])


def test_a_token_that_is_left_open_is_refused() -> None:
    def light(value: str) -> Theme:
        return Theme.model_validate({"tokens": {"light": {"primary": value}}})

    for left_open in ("rgb(255 0 0", "'#ff0000", '"x', "/*", "red */", "#fff)", "a) (b", "'a\""):
        with pytest.raises(ValueError, match="a value CSS cannot take"):
            light(left_open)
    for whole in (
        "rgb(1 2 3)",
        "oklch(0.7 0.1 20 / 50%)",
        "calc((1px + 2px) * 2)",
        "'a (b'",
        "red /* ( */",
    ):
        assert light(whole).tokens["light"]["primary"] == whole


def test_a_tab_that_connects_in_an_older_theme_is_sent_the_one_there_is(tmp_path: Path) -> None:
    from starlette.testclient import TestClient

    look = tmp_path / "theme.json"
    look.write_text("{}")
    app = mw.App("late", public=str(tmp_path))

    @app.page("/")
    def home(s: mw.Session) -> ui.Component:
        return ui.Page(ui.Text("home"))

    def commands(client: TestClient, stamp: str | None) -> list[str]:
        """The commands a tab is sent before its page, when it says it is
        drawn in this theme."""
        with client.websocket_connect("/_mw/ws") as ws:
            hello = {"type": "hello", "path": "/", "theme": stamp}
            ws.send_text(json.dumps({"seq": 1, "msg": hello}))
            said = []
            while (msg := json.loads(ws.receive_text())["msg"])["type"] != "mount":
                said += [msg["name"]] if msg["type"] == "command" else []
            return said

    old = app.theme.stamp()
    assert app.theme.boot()["stamp"] == old == Theme().stamp()
    with TestClient(app.asgi) as client:
        assert "theme" not in commands(client, old)
        app.theme = Theme(currency="USD")
        assert app.theme.stamp() != old
        assert "theme" in commands(client, old)
        assert "theme" not in commands(client, app.theme.stamp())
        # What draws nothing names no theme and is sent none.
        assert "theme" not in commands(client, None)


def test_the_tones_can_be_read_on_the_page_in_both_schemes() -> None:
    import math
    import re

    def light(color: str) -> float:
        """The relative luminance of an oklch color."""
        lightness, chroma, hue = map(float, color.split())
        a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
        long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
        middle = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
        short = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3
        red = 4.0767416621 * long - 3.3077115913 * middle + 0.2309699292 * short
        green = -1.2684380046 * long + 2.6097574011 * middle - 0.3413193965 * short
        blue = -0.0041960863 * long - 0.7034186147 * middle + 1.707614701 * short
        shown = [min(1.0, max(0.0, part)) for part in (red, green, blue)]
        return 0.2126 * shown[0] + 0.7152 * shown[1] + 0.0722 * shown[2]

    css = (Path(__file__).parents[1] / "bundle/src/index.css").read_text()
    for scheme in (0, 1):

        def of(token: str, scheme: int = scheme) -> float:
            return light(re.findall(rf"--{token}: oklch\(([\d. ]+)\)", css)[scheme])

        for one, other in (
            *((tone, "card") for tone in ("success", "warning", "destructive")),
            ("warning-foreground", "warning"),
        ):
            dark, bright = sorted((of(one), of(other)))
            assert (bright + 0.05) / (dark + 0.05) >= 4.5, (one, other, scheme)

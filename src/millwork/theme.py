"""The theme: one JSON file per app, rendered into the HTML shell by the server.

Tokens use the shadcn vocabulary in CSS colour syntax,
plus ``success``, ``warning`` and ``info`` for the catalogue's tones. A
token left out keeps the bundle's default. Fonts are self-hosted from
``public/``; a font service URL is accepted and logged once. The few
interface strings the bundle needs are English here; an app in another
language sets them in its theme file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

log = logging.getLogger("millwork.theme")

# The font service addresses the log has a line for already.
_SAID: set[str] = set()

Mode = Literal["light", "dark", "system"]
Density = Literal["comfortable", "compact"]
Scrollbars = Literal["auto", "thin"]
TooltipMark = Literal["help", "info", "underline"]

COLOUR_TOKENS = (
    "background",
    "foreground",
    "card",
    "card-foreground",
    "popover",
    "popover-foreground",
    "primary",
    "primary-foreground",
    "secondary",
    "secondary-foreground",
    "muted",
    "muted-foreground",
    "accent",
    "accent-foreground",
    "destructive",
    "destructive-foreground",
    "success",
    "success-foreground",
    "warning",
    "warning-foreground",
    "info",
    "info-foreground",
    "border",
    "input",
    "ring",
    "chart-1",
    "chart-2",
    "chart-3",
    "chart-4",
    "chart-5",
    "sidebar",
    "sidebar-foreground",
    "sidebar-primary",
    "sidebar-primary-foreground",
    "sidebar-accent",
    "sidebar-accent-foreground",
    "sidebar-border",
    "sidebar-ring",
)
OTHER_TOKENS = ("radius", "font-sans", "font-mono", "font-heading")
TOKENS = frozenset(COLOUR_TOKENS + OTHER_TOKENS)
_COLOURS = frozenset(COLOUR_TOKENS)

# A token value is one CSS value: colours, lengths, font stacks. Nothing that
# could close the declaration or the style element, and no url().
_VALUE = re.compile(r"^[A-Za-z0-9 #%().,'\"/+*_-]+$")
_FORBIDDEN = re.compile(r"url\s*\(|expression\s*\(|@|\\|</", re.IGNORECASE)
# What says nothing of brackets: a text in quotes, and a comment.
_ASIDE = re.compile(r"'[^']*'|\"[^\"]*\"|/\*.*?\*/")


def _whole(value: str) -> bool:
    """Whether a value ends where it is written: one with a quote, a bracket
    or a comment left open would take the tokens after it along."""
    bare = _ASIDE.sub("", value)
    if "'" in bare or '"' in bare or "/*" in bare or "*/" in bare:
        return False
    depth = 0
    for c in bare:
        depth += (c == "(") - (c == ")")
        if depth < 0:
            return False
    return depth == 0


_PATH = re.compile(r"^/(?!/)[A-Za-z0-9._~/-]+$")

STRINGS: dict[str, str] = {
    "loading": "Loading…",
    "reconnecting": "Reconnecting…",
    "not_sent": "This was not sent.",
    "not_through": "The connection was gone for too long. What you did last may not have come "
    "through.",
    "session_ended": "This session has ended.",
    "reload": "Reload",
    "other_tab": "This page was opened in another tab.",
    "page_out_of_date": "This page is out of date.",
    "copied": "Copied",
    "copy_failed": "Copying failed",
    "working": "Working",
    "thinking": "Thinking",
    "thought": "Thought",
    "not_answered": "Not answered",
    "steps": "{n} steps",
    "one_step": "1 step",
    "send": "Send",
    "stop": "Stop",
    "attach": "Attach",
    "remove": "Remove",
    "copy": "Copy",
    "you": "You",
    "assistant": "Assistant",
    "messages": "Messages",
    "scroll_to_end": "Scroll to end",
    "good_response": "Good response",
    "bad_response": "Bad response",
    "feedback_prompt": "What could be better?",
    "skip": "Skip",
    "regenerate": "Regenerate",
    "edit": "Edit",
    "save": "Save",
    "cancel": "Cancel",
    "ok": "OK",
    "other": "Other",
    "type": "Type",
    "one_row": "1 row",
    "rows": "{n} rows",
    "rows_of": "{shown} of {n} rows",
    "type_message": "Type a message",
    "drop_file": "Drop a file or click to choose",
    "drop_files": "Drop files or click to choose",
    "drop_attach": "Drop to attach",
    # Why an upload was refused. The tab puts the file's name and a colon in
    # front, so these start in lower case and end without a full stop.
    "file_too_large": "the file is larger than {mb} MB",
    "file_too_many": "no more than {n} files",
    "file_too_many_one": "no more than one file",
    "file_empty": "the file is empty",
    "file_not_valid": "the file is not a valid .{ext}",
    "file_locked": "the file may be locked with a password",
    "file_unreadable": "the file could not be read",
    "file_folder": "a folder cannot be uploaded",
    "file_not_text": "the file is not text",
    "file_not_accepted": "this type of file is not accepted; expected {expected}",
    "file_failed": "the upload failed",
    "row_gone": "The row you were typing in is no longer here.",
    "file_gone": "{name} is no longer there. Choose it again.",
    "file_interrupted": "the upload was interrupted",
    "disconnected": "the connection was lost",
    "file_quota": "the session's file quota is used up",
    "file_space": "the server's file space is used up",
    "form_changed": "This form has changed since you began. Load the page again.",
    "form_again": "This form was opened anew and may have changed. What you filled in is still "
    "here. Look it over and save again.",
    "issue_required": "This is required.",
    "issue_too_short": "At least {n} characters.",
    "issue_too_long": "At most {n} characters.",
    "issue_too_long_one": "At most 1 character.",
    "issue_too_few": "The minimum is {n}.",
    "issue_too_many": "The maximum is {n}.",
    "issue_above": "More than {n}.",
    "issue_min": "At least {n}.",
    "issue_below": "Less than {n}.",
    "issue_max": "At most {n}.",
    "issue_whole_number": "Enter a whole number.",
    "issue_number": "Enter a number.",
    "issue_choice": "Choose one of the options.",
    "issue_format": "This is not in the expected format.",
    "issue_date": "Enter a date.",
    "issue_datetime": "Enter a date and a time.",
    "issue_time": "Enter a time.",
    "issue_url": "Enter a web address.",
    "issue_decimals": "At most {n} after the decimal point.",
    "issue_digits": "At most {n} digits in all.",
    "issue_whole_digits": "At most {n} before the decimal point.",
    "issue_multiple": "A multiple of {n}.",
    "issue_past": "Enter a moment in the past.",
    "issue_future": "Enter a moment in the future.",
    "canceled": "Canceled",
    "failed": "Failed",
    "task_failed": "{label} failed: {why}",
    # A bar of work that gives no percentage, under way or still to begin.
    "running": "Running",
    "waiting": "Waiting",
    "actions": "Actions",
    "actions_for": "Actions for {row}",
    "download": "Download",
    "add": "Add",
    # The button under the rows of a list in a form. {item} is the name of a
    # row in lower case, and {Item} is the same as it was written.
    "add_item": "Add {item}",
    "choose": "Choose",
    "choose_file": "Choose file",
    "search": "Search",
    "no_results": "No results",
    "no_rows": "No rows",
    "use_typed": "Use “{text}”",
    "open": "Open",
    "download_failed": "The download failed.",
    "filter": "Filter",
    "all": "All",
    "min": "Min",
    "max": "Max",
    "clear": "Clear",
    # The color picker: what it is called where it shows a swatch alone, its
    # two places to point at, and what the square says of where it is.
    "color": "Color",
    "no_color": "No color",
    "hex_code": "Hex code",
    "hue": "Hue",
    "color_shade": "Saturation and brightness",
    "color_shade_at": "Saturation {s}%, brightness {v}%",
    "select_all": "Select all",
    "select_row": "Select row",
    "select_row_named": "Select row {row}",
    "dismiss": "Dismiss",
    # What a screen reader calls the place the toasts come up in.
    "notifications": "Notifications",
    "close": "Close",
    "minimize": "Minimize",
    "new_reply": "New reply",
    # A list whose rows are dragged: what the grip of a row is called, and
    # what is said of a row the keyboard moved.
    "move_row": "Move",
    "row_moved": "Place {n} of {of}",
    "row_moved_in": "Place {n} of {of} in {list}",
    "toggle_sidebar": "Toggle sidebar",
    "previous": "Previous",
    "next": "Next",
    "wait_for_reply": "Wait for the current reply to finish.",
    "message_too_long": "The message is too long.",
    "reply_failed": "The reply failed.",
    "something_went_wrong": "Something went wrong.",
    "no_page": "No page at {path}.",
    "not_found_title": "Page not found",
    "not_found_text": "There is nothing at {path}.",
    "forbidden_title": "No access",
    "forbidden_text": "You may not open this page.",
    "home": "Home",
    "try_again": "Try again in a moment.",
    "page_failed": "The page failed to start.",
    "render_failed": "The page failed to render.",
    "failed_title": "Something went wrong",
    "failed_text": "This page could not be shown.",
    "retry": "Try again",
    "too_many_sessions": "Too many open sessions.",
    "too_many_actions": "Too many actions at once; wait a moment.",
    "signed_out": "Signed out.",
    "made_room": "This session made room for a newer one.",
    "sign_in": "Sign in",
    "sign_in_hint": "Sign in to continue.",
    "sign_in_failed": "Sign-in failed",
    "sign_in_wrong": "Wrong username or password.",
    "sign_in_missing": "Enter a username and a password.",
    "sign_in_held": "Too many wrong passwords. Try again in a minute.",
    "sign_in_down": "Signing in is not working right now.",
    "sign_in_denied": "Access denied.",
    "sign_in_expired": "Sign-in expired, try again.",
    "sign_in_canceled": "Sign-in was canceled.",
    "sign_in_mismatch": "Sign-in state did not match.",
    "sign_in_provider": "Sign-in failed at the provider.",
    "username": "Username",
    "password": "Password",
    "show_password": "Show password",
    "continue_with": "Continue with {provider}",
    "intent_with": "{intent} with {provider}",
    "or": "or",
    "no_sign_in": "No sign-in method is configured.",
    "proxy_sign_in": "Sign-in happens before this app, and this request carried no identity.",
    "proxy_denied": "You are signed in, but this app does not admit you.",
    "sign_out": "Sign out",
    "theme": "Theme",
    "light": "Light",
    "dark": "Dark",
    "system": "System",
    "menu": "Menu",
    "navigation": "Navigation",
}


def under(base: str, path: str | None) -> str | None:
    """A same-origin path as the browser must ask for it: under the app's prefix
    when the app runs under one. Anything that is not a path is left alone."""
    if base and path and path.startswith("/"):
        return base + path
    return path


def _check_path(value: str, what: str) -> str:
    if not _PATH.match(value):
        raise ValueError(
            f"{what} must be a same-origin path such as /public/logo.svg, got {value!r}"
        )
    return value


class Font(BaseModel):
    """One ``@font-face``, or one stylesheet link when ``url`` is a font service."""

    model_config = ConfigDict(extra="forbid")

    family: str
    src: str | None = None
    url: str | None = None
    weights: str = "100 900"
    style: Literal["normal", "italic"] = "normal"

    @model_validator(mode="after")
    def _one_source(self) -> Font:
        if (self.src is None) == (self.url is None):
            raise ValueError("a font takes src (a file under public/) or url (a font service)")
        if self.src is not None:
            _check_path(self.src, "font src")
        if self.url is not None and not self.url.startswith("https://"):
            raise ValueError("a font url must be https")
        if not re.match(r"^[A-Za-z0-9 _-]+$", self.family):
            raise ValueError(f"font family name {self.family!r} has characters CSS cannot take")
        if not re.match(r"^[0-9 ]+$", self.weights):
            raise ValueError("font weights is a number or a range such as '100 900'")
        return self

    def css(self, base: str = "") -> str:
        assert self.src is not None
        fmt = {"woff2": "woff2", "woff": "woff", "ttf": "truetype", "otf": "opentype"}.get(
            self.src.rsplit(".", 1)[-1].lower(), ""
        )
        src = f"url({under(base, self.src)})" + (f" format('{fmt}')" if fmt else "")
        return (
            f"@font-face{{font-family:'{self.family}';src:{src};"
            f"font-weight:{self.weights};font-style:{self.style};font-display:swap}}"
        )


class Logo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    light: str
    dark: str | None = None

    _light = field_validator("light")(staticmethod(lambda v: _check_path(v, "logo")))
    _dark = field_validator("dark")(staticmethod(lambda v: v and _check_path(v, "logo")))


class Theme(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode = "system"
    fonts: list[Font] = Field(default_factory=list)
    tokens: dict[Literal["light", "dark"], dict[str, str]] = Field(default_factory=dict)
    logo: Logo | None = None
    favicon: str | None = None
    login_image: str | None = None
    scrollbars: Scrollbars = "thin"
    density: Density = "comfortable"
    # What shows that a label or a title has a tooltip: a question mark or
    # an info icon after it, or a dotted line under it.
    tooltip_mark: TooltipMark = "help"
    locale: str = "en"
    currency: str = "EUR"
    strings: dict[str, str] = Field(default_factory=dict)
    # The app's own stylesheet, a file under public/, loaded after the theme.
    stylesheet: str | None = None

    _stylesheet = field_validator("stylesheet")(
        staticmethod(lambda v: v and _check_path(v, "stylesheet"))
    )
    _favicon = field_validator("favicon")(staticmethod(lambda v: v and _check_path(v, "favicon")))
    _image = field_validator("login_image")(
        staticmethod(lambda v: v and _check_path(v, "login_image"))
    )

    @field_validator("logo", mode="before")
    @classmethod
    def _logo_shorthand(cls, v: Any) -> Any:
        return {"light": v} if isinstance(v, str) else v

    @field_validator("tokens")
    @classmethod
    def _known_tokens(cls, tokens: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        for scheme, values in tokens.items():
            for name, value in values.items():
                if name not in TOKENS:
                    raise ValueError(f"unknown theme token {name!r} in {scheme}")
                if not _VALUE.match(value) or _FORBIDDEN.search(value) or not _whole(value):
                    raise ValueError(f"theme token {name} has a value CSS cannot take: {value!r}")
        return tokens

    @field_validator("locale")
    @classmethod
    def _locale(cls, v: str) -> str:
        if not re.match(r"^[a-z]{2}(-[A-Za-z]{2,4})?$", v):
            raise ValueError(f"locale must look like 'nl' or 'en-GB', got {v!r}")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        if not re.match(r"^[A-Z]{3}$", v):
            raise ValueError(f"currency is an ISO 4217 code such as 'EUR' or 'USD', got {v!r}")
        return v

    @field_validator("strings")
    @classmethod
    def _known_strings(cls, strings: dict[str, str]) -> dict[str, str]:
        unknown = set(strings) - set(STRINGS)
        if unknown:
            raise ValueError(f"unknown interface strings: {sorted(unknown)}")
        return strings

    @classmethod
    def load(cls, path: Path) -> Theme:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: not valid JSON ({exc})") from exc
        return cls.model_validate(data)

    # ------------------------------------------------------------- rendering

    def css(self, base: str = "") -> str:
        """The style element's text: font faces, then the token blocks. ``base``
        is the path prefix the app runs under, for the font files."""
        parts = [f.css(base) for f in self.fonts if f.src is not None]
        light = self.tokens.get("light", {})
        dark = self.tokens.get("dark", {})
        # A color under ``light`` is for the light scheme alone, so that the
        # dark one keeps its default: a plain ``:root`` here comes after the
        # default ``.dark`` and weighs the same, and would win in both. Inside
        # ``:where`` the condition adds no weight, so a rule of the app's own
        # stylesheet still wins by coming later. A length or a font has no
        # dark default and is for both schemes.
        colors = {name: value for name, value in light.items() if name in _COLOURS}
        both = {name: value for name, value in light.items() if name not in _COLOURS}
        blocks = ((":root", both), (":root:where(:not(.dark))", colors), (".dark", dark))
        for selector, values in blocks:
            if values:
                body = ";".join(f"--{name}:{value}" for name, value in values.items())
                parts.append(f"{selector}{{{body}}}")
        return "".join(parts)

    def say_font_services(self) -> None:
        """A line in the log for each font that comes from a font service, as
        a reminder that every page view then calls a third party. Said once
        for each address, however often the theme is read again."""
        for f in self.fonts:
            if f.url is not None and f.url not in _SAID:
                _SAID.add(f.url)
                log.warning("theme font %s loads from %s on every page view", f.family, f.url)

    def font_sources(self) -> tuple[list[str], list[str]]:
        """Where the page's security policy has to let stylesheets and font
        files come from for the theme's font services, as two lists of
        origins. A service's stylesheet names its font files, which Google
        keeps on a host of their own and the others next to the stylesheet."""
        styles: list[str] = []
        fonts: list[str] = []
        for f in self.fonts:
            if f.url is None:
                continue
            try:
                parts = urlsplit(f.url)
                host, port = parts.hostname or "", parts.port
            except ValueError:
                continue
            # A name that is no plain host name stays out of the policy.
            if not re.fullmatch(r"[a-z0-9.-]+", host):
                continue
            origin = f"https://{host}" + (f":{port}" if port else "")
            files = "https://fonts.gstatic.com" if host == "fonts.googleapis.com" else origin
            if origin not in styles:
                styles.append(origin)
            if files not in fonts:
                fonts.append(files)
        return styles, fonts

    def head(self, base: str = "") -> str:
        """A preload for each self-hosted font, so it is fetched with the page
        and the text is drawn in it from the first paint, and a stylesheet
        link for each font-service font."""
        links = []
        for f in self.fonts:
            if f.src is not None:
                ext = f.src.rsplit(".", 1)[-1].lower()
                kind = f' type="font/{ext}"' if ext in ("woff2", "woff", "ttf", "otf") else ""
                href = (under(base, f.src) or "").replace('"', "%22")
                links.append(f'<link rel="preload" as="font"{kind} href="{href}" crossorigin>')
            if f.url is not None:
                safe = f.url.replace('"', "%22")
                links.append(f'<link rel="stylesheet" href="{safe}">')
        return "".join(links)

    def all_strings(self) -> dict[str, str]:
        return {**STRINGS, **self.strings}

    def text(self, key: str, **vars: Any) -> str:
        """A message the server sends to a person, in the theme's words."""
        s = self.all_strings()[key]
        for name, value in vars.items():
            s = s.replace("{" + name + "}", str(value))
        return s

    def boot(self) -> dict[str, Any]:
        """What the bundle reads at start. Image paths are the app's own: the
        bundle puts every same-origin path under the prefix when it renders it."""
        said = self._boot()
        return {"stamp": self._stamp(said), **said}

    def stamp(self) -> str:
        """A name for this theme, which another one does not have: a tab says
        which it is drawn in, and is sent the one there is when that is not it."""
        return self._stamp(self._boot())

    def _stamp(self, boot: dict[str, Any]) -> str:
        said = json.dumps([self.css(), boot], sort_keys=True)
        return hashlib.sha256(said.encode()).hexdigest()[:16]

    def _boot(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "logo": self.logo.model_dump() if self.logo else None,
            "favicon": self.favicon,
            "login_image": self.login_image,
            "stylesheet": self.stylesheet,
            "density": self.density,
            "scrollbars": self.scrollbars,
            "tooltip_mark": self.tooltip_mark,
            "locale": self.locale,
            "currency": self.currency,
            "strings": self.all_strings(),
        }


def find_theme(public_dir: Path | None) -> Theme:
    """``public/theme.json`` when the app has one, the default theme otherwise."""
    if public_dir is not None:
        candidate = public_dir / "theme.json"
        if candidate.is_file():
            theme = Theme.load(candidate)
            log.info("theme loaded from %s", candidate)
            return theme
    return Theme()


__all__ = ["Font", "Logo", "STRINGS", "TOKENS", "Theme", "find_theme"]

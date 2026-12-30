"""Forms from Pydantic models: the field spec the bundle renders, and validation.

The spec is derived from the model's JSON Schema, so nested models, lists,
literals, enums, optionals and discriminated unions all come out the same
way. ``json_schema_extra`` carries widget hints: ``widget``, ``choices``,
``group``, ``order``, ``hidden``, ``sortable``, ``swatches``.
"""

from __future__ import annotations

import contextlib
import difflib
import functools
import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from types import MappingProxyType, UnionType
from typing import Any, NamedTuple, Union, get_args, get_origin

from pydantic import AliasChoices, BaseModel, ConfigDict, SecretBytes, SecretStr, ValidationError
from pydantic.json_schema import GenerateJsonSchema
from pydantic_core import PydanticKnownError, to_jsonable_python

from millwork.colors import as_colors
from millwork.files import FileRef
from millwork.icons import check_icon
from millwork.nodes import Whole, exact, wire_value

Widget = str  # input, textarea, password, number, slider, switch, checkbox, select, radio,
# toggle, checkboxes, multiselect, date, datetime, color, fieldset, list, union, file, hidden


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pointer: str
    message: str
    code: str | None = None


class FormIssues(Exception):
    """Raised by a submit handler to reject a valid document on the app's grounds."""

    def __init__(self, issues: list[Issue] | list[tuple[str, str]]) -> None:
        self.issues = [
            i if isinstance(i, Issue) else Issue(pointer=i[0], message=i[1]) for i in issues
        ]
        super().__init__(f"{len(self.issues)} issue(s)")


WIDGETS: tuple[str, ...] = (
    "input",
    "textarea",
    "password",
    "number",
    "slider",
    "switch",
    "checkbox",
    "select",
    "radio",
    "toggle",
    "multiselect",
    "checkboxes",
    "tags",
    "date",
    "datetime",
    "color",
    "file",
    "files",
    "hidden",
)
"""The widgets a form field may take, by ``overrides={"/field": {"widget": ...}}``."""


LABEL_KEYS: tuple[str, ...] = ("label", "help", "placeholder", "tooltip", "choices")
"""What a form's ``labels`` say of a field."""
# The widgets whose value is an answer when nothing is done to them: a no, a
# place on a scale, a list with nothing in it.
SAYS_SOMETHING = frozenset(
    {"switch", "checkbox", "slider", "tags", "checkboxes", "multiselect", "files"}
    | {"fieldset", "list", "union"}
)
FIELD_KEYS: tuple[str, ...] = (
    *LABEL_KEYS,
    "widget",
    "default",
    "required",
    "group",
    "clearable",
    "min",
    "max",
    "step",
    "integer",
    "rows",
    "max_length",
    "counter",
    "min_date",
    "max_date",
    "accept",
    "max_size_mb",
    "max_files",
    "max_items",
    "item_label",
    "sortable",
    "swatches",
    "options",
    "title",
)
"""What a form's ``overrides`` say of a field: the hints a form is drawn from."""


class Stray(NamedTuple):
    """What a form was told about its fields that changes nothing: a ``field``
    it does not have, or a ``key`` that a field is not given there."""

    given_as: str
    field: str
    key: str | None = None


def strays(
    table: Mapping[str, Mapping[str, Any]],
    given_as: str,
    keys: Collection[str],
    names: Collection[str],
) -> Iterator[Stray]:
    """The strays of a form's ``labels`` or ``overrides``. This is asked at
    every drawing, so it only compares. What to say of one is for
    ``about_stray``, which looks for the name that was meant."""
    for field, said in table.items():
        if field not in names:
            yield Stray(given_as, field)
        else:
            for key in said:
                if key not in keys:
                    yield Stray(given_as, field, key)


def about_stray(stray: Stray, names: Collection[str], table: Collection[str]) -> str | None:
    """A stray in words, or None for one that is no mistake. ``names`` are
    what the form's fields go by and ``table`` the fields it was told of.

    A field the form does not have is a mistake in ``fields=``, which is of
    this form alone. A table of labels may serve several forms, so there it is
    one only when it is spelled nearly like a field that the table leaves
    out: next to ``address1``, ``address2`` is no slip for it."""
    given_as, field, key = stray
    if key is None:
        told = {name.lstrip("/") for name in table if name != field}
        meant = _nearest(field, frozenset(n for n in names if n.lstrip("/") not in told))
        if meant is None and given_as != "fields=":
            return None
        return f"{given_as} names {field!r}, which is no field of it" + _or(meant)
    if key in FIELD_KEYS:
        return f"{given_as} gives {field!r} a {key!r}, which only overrides= takes"
    return f"{given_as} gives {field!r} a {key!r}, which no field has" + _or(
        _nearest(key, frozenset(FIELD_KEYS))
    )


def _or(meant: str | None) -> str:
    return f". Did you mean {meant!r}?" if meant else ""


@functools.lru_cache(maxsize=1024)
def _nearest(word: str, names: frozenset[str]) -> str | None:
    # A slip of the keyboard changes a letter or two, so what is much longer
    # or shorter is not looked at. A pointer is looked for among pointers,
    # and a name among names, unless that finds none.
    near = sorted(n for n in names if abs(len(n) - len(word)) <= 2)
    alike = [n for n in near if n.startswith("/") == word.startswith("/")]
    for some in (alike, near):
        found = difflib.get_close_matches(word, some, n=1, cutoff=0.75)
        if found:
            return found[0]
    return None


def names_in(fields: Iterable[Mapping[str, Any]]) -> Iterator[str]:
    """Every name a field goes by in ``labels`` and ``overrides``: its own
    and its pointer, the fields in a model, a row and a variant included, and
    the field that says which variant it is."""
    for f in fields:
        yield f["name"]
        yield f["pointer"]
        for union in (f, f.get("item") or {}):
            if union.get("discriminator"):
                yield union["discriminator"]
                yield f"{f['pointer']}/{union['discriminator']}"
            if union is not f:
                yield from names_in(union.get("fields", []))
            for variant in union.get("variants", []):
                yield from names_in(variant["fields"])
        yield from names_in(f.get("fields", []))


def with_choices(widget: str, named: bool) -> str:
    """The widget of a field that is given ``choices``: a select in place of
    a text or a number that is typed, unless the widget was ``named``."""
    return "select" if widget in ("input", "number") and not named else widget


def pointer_of(loc: tuple[Any, ...], fields: list[dict[str, Any]] | None = None) -> str:
    """A pydantic error ``loc`` as a JSON pointer: ``("a", 0, "b")`` is ``/a/0/b``.

    A discriminated union adds its tag to the loc (``("ops", 0, "bucket",
    "source")``). With the form's ``fields`` the tag is left out right behind
    the union it belongs to, so that the pointer lands on the field the user
    sees, and a field with the name of a tag keeps its place.
    """
    parts: list[str] = []
    at: Mapping[str, Any] = {"fields": fields or []}
    for part in loc:
        of = next((v for v in at.get("variants") or () if str(part) in map(str, tags_of(v))), None)
        if of is not None:
            at = of
        elif isinstance(part, int):
            parts.append(str(part))
            at = at.get("item") or {}
        elif isinstance(part, str):
            if part.startswith("function-after") or part.startswith("tagged-union"):
                continue
            parts.append(part.replace("~", "~0").replace("/", "~1"))
            at = next((f for f in at.get("fields") or () if f["name"] == part), {})
    return "/" + "/".join(parts)


def tags_of(variant: Mapping[str, Any]) -> list[Any]:
    """What a model of a union goes by, which can be more than one name."""
    return list(variant.get("tags") or [variant.get("tag")])


# What went wrong with a field, by the kind of error pydantic names: the theme
# string that says it, and the limit from the error's context it mentions.
_ISSUE_WORDS: dict[str, tuple[str, str | None]] = {
    "missing": ("issue_required", None),
    "string_too_short": ("issue_too_short", "min_length"),
    "string_too_long": ("issue_too_long", "max_length"),
    "too_short": ("issue_too_few", "min_length"),
    "too_long": ("issue_too_many", "max_length"),
    "greater_than": ("issue_above", "gt"),
    "greater_than_equal": ("issue_min", "ge"),
    "less_than": ("issue_below", "lt"),
    "less_than_equal": ("issue_max", "le"),
    "int_parsing": ("issue_whole_number", None),
    "int_from_float": ("issue_whole_number", None),
    "int_type": ("issue_whole_number", None),
    "float_parsing": ("issue_number", None),
    "float_type": ("issue_number", None),
    "decimal_parsing": ("issue_number", None),
    "decimal_type": ("issue_number", None),
    "enum": ("issue_choice", None),
    "literal_error": ("issue_choice", None),
    "string_pattern_mismatch": ("issue_format", None),
    "date_parsing": ("issue_date", None),
    "date_type": ("issue_date", None),
    "date_from_datetime_parsing": ("issue_date", None),
    "date_from_datetime_inexact": ("issue_date", None),
    "datetime_parsing": ("issue_datetime", None),
    "datetime_type": ("issue_datetime", None),
    "datetime_from_date_parsing": ("issue_datetime", None),
    "time_parsing": ("issue_time", None),
    "time_type": ("issue_time", None),
    "decimal_max_places": ("issue_decimals", "decimal_places"),
    "decimal_max_digits": ("issue_digits", "max_digits"),
    "decimal_whole_digits": ("issue_whole_digits", "whole_digits"),
    "multiple_of": ("issue_multiple", "multiple_of"),
    "date_past": ("issue_past", None),
    "date_future": ("issue_future", None),
    "datetime_past": ("issue_past", None),
    "datetime_future": ("issue_future", None),
    "uuid_parsing": ("issue_format", None),
    "uuid_type": ("issue_format", None),
    "url_parsing": ("issue_url", None),
    "url_type": ("issue_url", None),
    "url_scheme": ("issue_url", None),
}


def _issue_message(err: Mapping[str, Any], words: Callable[..., str] | None) -> str:
    """What to tell the person about one validation error.

    A validator of the app's own speaks for itself, without the label pydantic
    puts in front. An error pydantic raised on its own account, in its own
    words, is said in the theme's. Anything else keeps the sentence it came
    with: an error this table does not know, and one whose words are the
    app's even though its kind is one of pydantic's."""
    kind, ctx = str(err.get("type") or ""), err.get("ctx") or {}
    message = str(err["msg"])
    if kind in ("value_error", "assertion_error") and isinstance(ctx.get("error"), Exception):
        return str(ctx["error"]) or message
    if words is None or not _is_pydantics_own(kind, ctx, message):
        return message
    # Nothing was filled in: that is what to say, whatever pydantic made of
    # the nothing it was handed.
    empty = err.get("input") is None or err.get("input") == ""
    if empty and kind.endswith(("_type", "_parsing")):
        return words("issue_required")
    known = _ISSUE_WORDS.get(kind)
    if known is None:
        return message
    key, limit = known
    if limit is None:
        return words(key)
    n = ctx.get(limit)
    if isinstance(n, bool) or not isinstance(n, int | float | Decimal):
        return message
    if key == "issue_too_short" and (n == 1 or empty):
        return words("issue_required")
    if key == "issue_too_long" and n == 1:
        return words("issue_too_long_one")
    return words(key, n=_plain_number(n))


def _is_pydantics_own(kind: str, ctx: Mapping[str, Any], message: str) -> bool:
    """Whether a message is the one pydantic writes for this kind of error.
    An app can raise an error of a kind pydantic has with words of its own,
    and those are not for the theme to replace."""
    try:
        return PydanticKnownError(kind, dict(ctx) or None).message() == message  # type: ignore[arg-type]
    except Exception:
        return False


def _plain_number(n: int | float | Decimal) -> str:
    """A limit as a person writes it: no exponent, no trailing zeros."""
    text = format(Decimal(repr(n)) if isinstance(n, float) else Decimal(n), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def validate(
    model: type[BaseModel], draft: Any, words: Callable[..., str] | None = None
) -> tuple[BaseModel | None, list[Issue]]:
    """Validate a draft. Returns the instance, or the issues by pointer, each
    said in the theme's words when ``words`` looks one up."""
    try:
        return model.model_validate(draft), []
    except ValidationError as exc:
        issues: list[Issue] = []
        seen: set[str] = set()
        fields = field_spec(model)["fields"]
        for err in exc.errors():
            pointer = pointer_of(tuple(err["loc"]), fields)
            if pointer in seen:
                continue
            seen.add(pointer)
            issues.append(
                Issue(pointer=pointer, message=_issue_message(err, words), code=err.get("type"))
            )
        return None, issues


# ---------------------------------------------------------------- what a form offered

# The widgets that hold one of their options, and the ones that hold some.
_ONE_OF = frozenset({"select", "radio", "toggle"})
_SOME_OF = frozenset({"multiselect", "checkboxes"})
_MODELS = frozenset({"fieldset", "union", "list"})
# Where a row of a list says which row it was when the form opened, by its
# place there. What a form opens with goes to the tab with it, and a row the
# person adds has none.
ROW = "@row"
# Where a draft says which start of its form it was made from. A form that
# is drawn again with another ``initial`` has another start, and a draft
# the person is still editing stays the one it was.
START = "@start"
_NOTHING: Any = object()
_NO_FIELDS: list[dict[str, Any]] = []


_DECIMAL = "x-millwork-decimal"


class _Schema(GenerateJsonSchema):
    """A decimal is a number or a text in a schema, as ``float | str`` is.
    This one says which of the two it is."""

    def decimal_schema(self, schema: Any) -> dict[str, Any]:
        return {**super().decimal_schema(schema), _DECIMAL: True}


class _Spec:
    """What a spec says of its models, worked out once each. A list has one
    spec for all of its rows, and a draft may have a great many."""

    def __init__(self) -> None:
        self._levels: dict[int, tuple[Any, ...]] = {}
        self._variants: dict[tuple[int, Any], tuple[list[dict[str, Any]], frozenset[str]]] = {}

    def level(
        self, fields: list[dict[str, Any]]
    ) -> tuple[dict[str, dict[str, Any]], list[tuple[str, Any]], list[dict[str, Any]]]:
        """The fields of one model that a person can fill in, the values the
        form gives the ones it hides, and the fields that hold models."""
        known = self._levels.get(id(fields))
        if known is None:
            shown = _shown(fields)
            own = [
                (f["name"], f["default"])
                for f in fields
                if f["name"] not in shown and "default" in f
            ]
            inside = [f for f in fields if f.get("widget") in _MODELS]
            # The list is kept with what was read off it, so that no other
            # takes its place in memory while this is in use.
            known = self._levels[id(fields)] = (shown, own, inside, fields)
        return known[0], known[1], known[2]

    def variant(
        self, f: Mapping[str, Any], value: Any
    ) -> tuple[list[dict[str, Any]], frozenset[str]]:
        """The fields and the unshown names of the model a union's value says
        it is. A value that names none of them has those of every model, and
        is the model's to refuse."""
        key = f.get("discriminator")
        named = wire_value(value.get(key)) if key and isinstance(value, Mapping) else None
        if not isinstance(named, str | int):
            named = None
        known = self._variants.get((id(f), named))
        if known is None:
            known = self._variants[id(f), named] = _variant(f, named)
        return known


def marked(fields: list[dict[str, Any]], value: Any, spec: _Spec | None = None) -> Any:
    """What a form opens with, each row of its lists saying which row it
    is. A row that says so already is left to say it, and no other row is
    that row then."""
    if not isinstance(value, Mapping):
        return value
    spec = spec or _Spec()
    out = dict(value)
    for f in spec.level(fields)[2]:
        name, widget = f["name"], f.get("widget")
        if name not in out:
            continue
        inside = out[name]
        if widget == "fieldset":
            out[name] = marked(f.get("fields") or _NO_FIELDS, inside, spec)
        elif widget == "union":
            out[name] = marked(spec.variant(f, inside)[0], inside, spec)
        elif isinstance(inside, list | tuple):
            item = f.get("item") or {}
            union = item.get("widget") == "union"
            taken = {r[ROW] for r in inside if isinstance(r, Mapping) and type(r.get(ROW)) is int}
            rows = []
            for i, row in enumerate(inside):
                if isinstance(row, Mapping):
                    of = spec.variant(item, row)[0] if union else item.get("fields") or _NO_FIELDS
                    row = marked(of, row, spec)
                    if ROW not in row and i not in taken:
                        row[ROW] = i
                rows.append(row)
            out[name] = rows
    return out


def mark_defaults(fields: list[dict[str, Any]], spec: _Spec | None = None) -> None:
    """Have the rows of every default in a spec say which rows they are, as
    the rows of what a form opens with do. A field that opens with its
    default, in a form with no start or in a row the person adds, then has
    rows a submit can tell from new ones."""
    spec = spec or _Spec()
    for f in fields:
        widget = f.get("widget")
        if widget not in _MODELS:
            continue
        if "default" in f:
            f["default"] = marked([f], {f["name"]: wire_value(f["default"])}, spec)[f["name"]]
        for of in (f, f.get("item") or {}):
            mark_defaults(of.get("fields") or _NO_FIELDS, spec)
            for variant in of.get("variants") or ():
                mark_defaults(variant.get("fields") or _NO_FIELDS, spec)


def unmarked(value: Any) -> Any:
    """What a form opens with as the page gave it, with nothing said of
    which row a row is or which start it is."""
    if isinstance(value, Mapping):
        return {k: unmarked(v) for k, v in value.items() if k != ROW and k != START}
    if isinstance(value, list):
        return [unmarked(v) for v in value]
    return value


def started(opened: Any) -> str:
    """A name for what a form opens with, the same for the same start."""
    said = json.dumps(opened, separators=(",", ":"), default=str)
    return hashlib.blake2b(said.encode(), digest_size=8).hexdigest()


def offered(
    spec: Mapping[str, Any],
    draft: Any,
    initial: Any,
    words: Callable[..., str] | None = None,
) -> tuple[Any, list[Issue]]:
    """A draft as the form that was drawn could have sent it.

    The tab is not trusted with what the page did not offer. A field the form
    does not show, hidden or left out, holds what ``initial`` held and never
    what the draft says. A row of a list holds the unshown values of the row
    of ``initial`` it says it was, and each of those is one row of the draft
    at most. What a field narrows in its spec is checked here as the tab
    checks it: its choices, a number's ``min`` and ``max``, a date's bounds
    and a text's ``max_length``. A value the field held when the form opened
    passes as it is. The model's own constraints are left to the model.

    ``initial`` is what the draft was made from, which is for the caller to
    know when the form has been drawn with another since."""
    check = _Offer(words)
    fields = spec.get("fields") or _NO_FIELDS
    out = check.level(fields, None, None, draft, _held(initial), "")
    return out, check.issues


@functools.cache
def _names(model: type[BaseModel]) -> dict[str, str]:
    """The name a draft has for each field of a model, which is the one it
    is validated by."""
    names: dict[str, str] = {}
    for name, info in model.model_fields.items():
        by = info.validation_alias
        if isinstance(by, AliasChoices):
            by = next((c for c in by.choices if isinstance(c, str)), None)
        names[name] = by if isinstance(by, str) else info.alias or name
    return names


class _Held(dict[str, Any]):
    """The fields of a model, with those it writes in a way of its own as
    they were shown."""

    written: Mapping[str, Any] = MappingProxyType({})


def _held(value: Any) -> Mapping[str, Any] | None:
    """What ``initial`` has in the place of one model of the draft, by the
    names a draft has for its fields."""
    if isinstance(value, BaseModel):
        names = _names(type(value))
        held = _Held({names.get(k, k): v for k, v in dict(value).items()})
        with contextlib.suppress(Exception):
            said = value.model_dump(mode="json")
            held.written = {
                names.get(k, k): v
                for k, v in said.items()
                if k in held and wire_value(held[names.get(k, k)]) != v
            }
        return held
    return value if isinstance(value, Mapping) else None


# What every secret is shown as.
_STARS = str(SecretStr("x"))


def _secret(value: Any) -> bool:
    """Whether a value is shown as something else than it is."""
    if isinstance(value, list | tuple):
        return any(map(_secret, value))
    return isinstance(value, SecretStr | SecretBytes)


def _is_rows(value: Any) -> bool:
    """Whether a value is what a list of a form holds: rows in an order,
    that can be read more than once."""
    return isinstance(value, Collection) and not isinstance(value, str | bytes | Mapping)


def _said(value: Any) -> str:
    """A value as a tab writes it into text, which is how a widget that lists
    its options hands one back."""
    value = wire_value(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _number(value: Any) -> Decimal | None:
    """A number a tab sent or a spec holds, exactly, or None for what is none."""
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _shown(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The fields a person can fill in. A value the model fixes is among
    them, since the model is what checks it."""
    return {f["name"]: f for f in fields if f.get("widget") != "hidden" or f.get("fixed")}


class _Offer:
    def __init__(self, words: Callable[..., str] | None) -> None:
        self.words = words
        self.issues: list[Issue] = []
        self.spec = _Spec()
        # The choices of a field that can be picked, as a tab says them.
        self._open: dict[int, frozenset[str]] = {}

    def issue(self, at: str, key: str, code: str = "not_offered", **said: Any) -> None:
        message = self.words(key, **said) if self.words else key
        self.issues.append(Issue(pointer=at, message=message, code=code))

    def level(
        self,
        fields: list[dict[str, Any]],
        unseen: frozenset[str] | None,
        tag: str | None,
        draft: Any,
        held: Mapping[str, Any] | None,
        at: str,
    ) -> Any:
        """One model of the draft. ``held`` is what ``initial`` has in its
        place, or None for a row that was added. ``unseen`` names the unshown
        fields this model has, where the spec says, and ``tag`` the field
        that says which model of a union it is."""
        if not isinstance(draft, Mapping):
            return draft
        shown, own, _ = self.spec.level(fields)
        out: dict[str, Any] = {}
        if held is not None:
            for name, value in held.items():
                if name in shown or name == tag or name == ROW:
                    continue
                if unseen is None or name in unseen:
                    out[name] = value
        for name, default in own:
            # A field the form hides and gives a value of its own.
            if name not in out:
                out[name] = default
        if tag is not None and tag in draft:
            out[tag] = draft[tag]
        for name, sent in draft.items():
            f = shown.get(name)
            if f is None:
                continue
            if held is not None and name in held:
                under = held[name]
            elif sent == _STARS == f.get("default"):
                # The model has a secret of its own here, and fills it in.
                continue
            else:
                # A field that ``initial`` leaves out opened with its default.
                under = f.get("default", _NOTHING)
            written = held.written if isinstance(held, _Held) else {}
            shown_as = written.get(name, _NOTHING)
            if shown_as is _NOTHING and _secret(under):
                shown_as = wire_value(under)
            same = shown_as is not _NOTHING and exact(shown_as) == sent
            if same and not self.left_empty(f, sent):
                # Left as it is, and what was shown is not what is there: the
                # stars of a secret, or a value the model writes its own way.
                out[name] = under
                continue
            value = self.field(f, sent, under, f"{at}/{name}")
            if value is not _NOTHING:
                out[name] = value
        return out

    @staticmethod
    def left_empty(f: Mapping[str, Any], value: Any) -> bool:
        """Whether nothing is filled in where something has to be, whatever
        the field opened with. An empty text can be one of the choices."""
        if not f.get("required") or f.get("fixed") or value not in (None, "", []):
            return False
        return value != "" or all(o["value"] != "" for o in f.get("options") or ())

    def field(self, f: Mapping[str, Any], value: Any, held: Any, at: str) -> Any:
        widget = f.get("widget")
        if self.left_empty(f, value):
            self.issue(at, "issue_required", code="missing")
            return value
        if widget == "fieldset" and "fields" in f:
            return self.level(f["fields"], None, None, value, _held(held), at)
        if widget == "union":
            fields, unseen, under = self.model_of(f, value, _held(held))
            return self.level(fields, unseen, f.get("discriminator"), value, under, at)
        if widget == "list" and isinstance(value, list):
            before = list(held) if _is_rows(held) else []
            return self.rows(f.get("item") or {}, value, before, at)
        if widget == "list":
            # Not rows at all, which is the model's to refuse.
            return value
        if _holds_a_model(value):
            # No widget makes one. It is what the field held, sent back, so
            # what the field held is taken, and what is inside it is not the
            # tab's to say.
            return held
        self.check(f, value, held, at)
        return self.whole(f, value)

    def model_of(
        self, f: Mapping[str, Any], value: Any, held: Mapping[str, Any] | None
    ) -> tuple[list[dict[str, Any]], frozenset[str], Mapping[str, Any] | None]:
        """The fields and the unshown names of the model a union's value
        says it is, and what it holds of what the union held. A value that
        has become another model holds what both models keep unshown, such
        as an id, and nothing of what the other one showed."""
        fields, unseen = self.spec.variant(f, value)
        tag = f.get("discriminator")
        if held is not None and tag and isinstance(value, Mapping):
            if wire_value(held.get(tag)) != value.get(tag):
                unseen = unseen & self.spec.variant(f, held)[1]
                # A secret came along in the tab as the stars it is shown as.
                held = {k: v for k, v in held.items() if k in unseen or _secret(v)}
        return fields, unseen, held

    def rows(self, item: Mapping[str, Any], rows: list[Any], before: Any, at: str) -> Any:
        union = item.get("widget") == "union"
        fields = item.get("fields") or _NO_FIELDS
        tag = item.get("discriminator") if union else None
        unseen: frozenset[str] | None = None
        claimed: set[int] = set()
        out: list[Any] = []
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping):
                out.append(row)
                continue
            was, held = row.get(ROW), None
            if type(was) is int and 0 <= was < len(before) and was not in claimed:
                claimed.add(was)
                held = _held(before[was])
            if union:
                fields, unseen, held = self.model_of(item, row, held)
            out.append(self.level(fields, unseen, tag, row, held, f"{at}/{i}"))
        return out

    @staticmethod
    def whole(f: Mapping[str, Any], value: Any) -> Any:
        """A choice that is a number too long for a browser, which came
        written out, as the number it is."""
        long = {o["value"] for o in f.get("options") or () if type(o["value"]) is Whole}
        if not long:
            return value
        if isinstance(value, list):
            return [int(v) if isinstance(v, str) and v in long else v for v in value]
        return int(value) if isinstance(value, str) and value in long else value

    def check(self, f: Mapping[str, Any], value: Any, held: Any, at: str) -> None:
        """One value against what its field offered."""
        if value is None:
            return
        widget, options = f.get("widget"), f.get("options")
        if value == "":
            # A choice that was not made, unless an empty text is one or is
            # what the field opened with.
            as_it_was = held is not _NOTHING and wire_value(held) == ""
            if widget in _ONE_OF and options and not as_it_was:
                if all(o["value"] != "" for o in options):
                    self.issue(at, "issue_required", code="missing")
            return
        if held is not _NOTHING and exact(wire_value(held)) == value:
            # What the field held when the form opened is not the tab's doing.
            return
        if options is not None and widget in _ONE_OF | _SOME_OF:
            # A choice that cannot be picked stays where the field held it.
            open_ = self._open.get(id(f))
            if open_ is None:
                open_ = self._open[id(f)] = frozenset(
                    _said(o["value"]) for o in options if not o.get("disabled")
                )
            before = [] if held is _NOTHING else held if isinstance(held, list | tuple) else [held]
            kept = {_said(v) for v in before}
            picked = value if widget in _SOME_OF and isinstance(value, list) else [value]
            if any(isinstance(v, Mapping | list) for v in picked) or any(
                said not in open_ and said not in kept for said in map(_said, picked)
            ):
                self.issue(at, "issue_choice")
            most = f.get("max_items")
            if widget in _SOME_OF and isinstance(most, int) and len(picked) > most:
                self.issue(at, "issue_too_many", n=most)
        if widget in ("number", "slider") and ("min" in f or "max" in f):
            number, least, top = _number(value), _number(f.get("min")), _number(f.get("max"))
            if number is None:
                self.issue(at, "issue_number")
            elif least is not None and number < least:
                self.issue(at, "issue_min", n=_plain_number(least))
            elif top is not None and number > top:
                self.issue(at, "issue_max", n=_plain_number(top))
        if widget == "date" and (f.get("min_date") or f.get("max_date")):
            first, last = _day(f.get("min_date")), _day(f.get("max_date"))
            day = _day(value) if isinstance(value, str) else None
            if day is None:
                self.issue(at, "issue_date")
            elif first is not None and day < first:
                self.issue(at, "issue_min", n=first.isoformat())
            elif last is not None and day > last:
                self.issue(at, "issue_max", n=last.isoformat())
        most = f.get("max_length")
        if isinstance(value, str) and isinstance(most, int) and len(value) > most:
            self.issue(at, "issue_too_long_one" if most == 1 else "issue_too_long", n=most)


def _holds_a_model(value: Any) -> bool:
    """Whether a value is a mapping, or a list with one in it."""
    if isinstance(value, Mapping):
        return True
    return isinstance(value, list) and any(isinstance(v, Mapping) for v in value)


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        # A moment is the day it is on.
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _variant(f: Mapping[str, Any], named: Any) -> tuple[list[dict[str, Any]], frozenset[str]]:
    """The fields and the unshown names of the model of a union that has a
    tag, or of all of its models for a tag that none has."""
    variants = list(f.get("variants", []))
    chosen = [v for v in variants if named is not None and named in tags_of(v)] or variants
    fields: dict[str, dict[str, Any]] = {}
    for v in chosen:
        for x in v.get("fields", []):
            fields.setdefault(x["name"], x)
    # What the model leaves out of every form, and what this form hides.
    # Where no one model is meant, a field that any of them holds unshown
    # is unshown.
    hidden = {x["name"] for v in chosen for x in v.get("fields", []) if not _shown([x])}
    unseen = frozenset(hidden).union(*(v.get("unseen", ()) for v in chosen))
    return [x for x in fields.values() if x["name"] not in unseen or x.get("fixed")], unseen


# ---------------------------------------------------------------- files in a draft

# What a file looks like on the wire, and in a schema (where the server-only
# fields are present too). The schema's title may be the field's own.
_FILE_KEYS = frozenset({"id", "name", "size", "mime"})
_FILE_SCHEMA_KEYS = _FILE_KEYS | {"path", "session"}


def _is_file_ref(prop: Mapping[str, Any]) -> bool:
    return _FILE_SCHEMA_KEYS <= set(prop.get("properties", {}))


def file_fields(spec: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The file fields of a form spec by pointer, list items without their index."""
    out: dict[str, dict[str, Any]] = {}

    def walk(fields: list[dict[str, Any]]) -> None:
        for f in fields:
            if f["widget"] in ("file", "files"):
                out[f["pointer"]] = f
            walk(f.get("fields", []))
            item = f.get("item") or {}
            walk(item.get("fields", []))
            for v in [*f.get("variants", []), *item.get("variants", [])]:
                walk(v["fields"])

    walk(list(spec.get("fields", [])))
    return out


def files_in(value: Any) -> dict[str, Any]:
    """The files in what a form opens with, by id. One that was written out
    is a file for as long as the session has it, which is not told here."""
    if isinstance(value, FileRef):
        return {value.id: value}
    if isinstance(value, BaseModel):
        value = dict(value)
    found: dict[str, Any] = {}
    if isinstance(value, Mapping):
        if _FILE_KEYS <= set(value) and isinstance(value["id"], str):
            return {value["id"]: None}
        value = value.values()
    elif not _is_rows(value):
        return found
    for inside in value:
        found.update(files_in(inside))
    return found


def file_dicts(draft: Any, at: str = "") -> list[tuple[str, dict[str, Any]]]:
    """The files in a draft as the tab sent them, and where each is, as a
    pointer."""
    if isinstance(draft, dict):
        if _FILE_KEYS <= set(draft) and isinstance(draft.get("id"), str):
            return [(at, draft)]
        inside = [(str(k).replace("~", "~0").replace("/", "~1"), v) for k, v in draft.items()]
    elif isinstance(draft, list):
        inside = [(str(n), v) for n, v in enumerate(draft)]
    else:
        return []
    return [found for k, v in inside for found in file_dicts(v, f"{at}/{k}")]


def resolve_files(draft: Any, lookup: Callable[[str], Any]) -> Any:
    """Replace the tab's file dicts in a draft by what ``lookup`` returns for their id.

    A dict that looks like a file on the wire (``id``, ``name``, ``size``,
    ``mime``) is only ever an upload echoed back; the session's own record
    replaces it, and an id the session does not know becomes ``None`` so
    validation reports the field.
    """
    if isinstance(draft, dict):
        if _FILE_KEYS <= set(draft) and isinstance(draft.get("id"), str):
            return lookup(draft["id"])
        return {k: resolve_files(v, lookup) for k, v in draft.items()}
    if isinstance(draft, list):
        return [resolve_files(v, lookup) for v in draft]
    return draft


# ---------------------------------------------------------------- schema -> fields


def choice(c: Any) -> dict[str, Any]:
    """One choice of a field as the tab takes it, from a bare value, a
    ``(value, label)`` pair, a mapping or a ``ui.Option``. The value keeps
    its type, since it is what the field holds when the choice is made. An
    option's ``icon``, ``description``, ``group`` and ``disabled`` come
    along when they are given, for the widgets that draw them."""
    if isinstance(c, BaseModel):
        c = c.model_dump()
    if isinstance(c, tuple | list) and len(c) == 2:
        return {"value": c[0], "label": str(c[1])}
    if not isinstance(c, Mapping):
        return {"value": c, "label": str(c)}
    if "value" not in c:
        raise ValueError(f"a choice given as a mapping names its value, and {dict(c)!r} has none")
    label = c.get("label")
    out = {"value": c["value"], "label": str(c["value"]) if label is None else str(label)}
    for extra in ("description", "group"):
        if c.get(extra) is not None:
            out[extra] = str(c[extra])
    if c.get("icon") is not None:
        out["icon"] = check_icon(c["icon"])
    if c.get("disabled"):
        out["disabled"] = True
    return out


def humanize(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def field_spec(model: type[BaseModel]) -> dict[str, Any]:
    """The whole form as a spec: ``{"fields": [...], "title": ...}``."""
    schema = model.model_json_schema(schema_generator=_Schema)
    walker = _Walker(schema.get("$defs", {}), factory_defaults(model))
    # The schema of a model that holds itself is a reference to its own
    # definition, which is where its title then is.
    return {"title": walker.resolve(schema).get("title"), "fields": walker.fields(schema, "")}


def _on_a_step(spec: dict[str, Any]) -> None:
    """Have the limits of a number that is a multiple of something be such
    multiples. A browser counts its steps from the lowest value."""
    step = _number(spec["step"])
    if not step or step < 0:
        return
    for limit, rounding in (("min", ROUND_CEILING), ("max", ROUND_FLOOR)):
        at = _number(spec.get(limit))
        # So many steps away that they cannot be counted is as good as none.
        with contextlib.suppress(InvalidOperation):
            if at is not None and at % step:
                on = (at / step).to_integral_value(rounding) * step
                spec[limit] = int(on) if on == on.to_integral_value() else float(on)


def factory_defaults(
    model: type[BaseModel], base: str = "", within: tuple[type[BaseModel], ...] = ()
) -> dict[str, Any]:
    """The defaults the JSON schema leaves out, by pointer, so a form opens with
    today's date filled in. A ``default_factory`` is a default only when it
    makes the same value each time it is called. One that makes a new value per
    call, a uuid or the time of day, is the model's business on submit and
    gives the form nothing, which keeps the spec the same from render to
    render."""
    out: dict[str, Any] = {}
    names = _names(model)
    for name, field in model.model_fields.items():
        pointer = f"{base}/{names[name]}"
        if field.default_factory is not None:
            try:
                first = to_jsonable_python(field.get_default(call_default_factory=True))
                second = to_jsonable_python(field.get_default(call_default_factory=True))
            except Exception:  # noqa: BLE001  a factory that wants validated data, or fails
                pass
            else:
                if first == second:
                    out[pointer] = first
        for inner in _models_of(field.annotation):
            # A model that holds itself has no end to walk to. The walk over
            # its fields is what refuses it, with the place it comes back.
            if inner is not model and inner not in within:
                out.update(factory_defaults(inner, pointer, (*within, model)))
    return out


def _models_of(annotation: Any) -> list[type[BaseModel]]:
    """The models a field holds whole: ``Model``, ``Model | None`` and every
    model in a union, whose fields share the field's pointer."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    if get_origin(annotation) in (Union, UnionType):
        return [m for a in get_args(annotation) for m in _models_of(a)]
    return []


# Where a resolved schema keeps the name of the definition it came from.
_FROM = "$from"


class _Walker:
    def __init__(self, defs: Mapping[str, Any], defaults: Mapping[str, Any] = {}) -> None:
        self.defs = defs
        self.defaults = defaults
        # The models whose fields are being walked, outermost first.
        self.inside: list[str] = []

    def resolve(self, node: Mapping[str, Any]) -> dict[str, Any]:
        """Follow ``$ref`` and merge the referenced schema under the local keys."""
        if "$ref" in node:
            name = node["$ref"].split("/")[-1]
            target = dict(self.defs[name])
            local = {k: v for k, v in node.items() if k != "$ref"}
            target.update(local)
            target[_FROM] = name
            return target
        return dict(node)

    def fields(self, obj: Mapping[str, Any], base: str) -> list[dict[str, Any]]:
        obj = self.resolve(obj)
        model = obj.get(_FROM)
        if model in self.inside:
            # A form is drawn whole, and a model inside itself has no end.
            raise ValueError(
                f"a form cannot show a model inside itself, and {model} comes back at "
                f"{base}. Give each level a model of its own, or leave the field out of "
                "the form with json_schema_extra={'hidden': True}"
            )
        if model is not None:
            self.inside.append(model)
        try:
            required = set(obj.get("required", []))
            out: list[dict[str, Any]] = []
            for name, prop in obj.get("properties", {}).items():
                spec = self.field(name, prop, f"{base}/{name}", name in required)
                if spec is not None:
                    out.append(spec)
            out.sort(key=lambda f: f.get("order", 0))
            return out
        finally:
            if model is not None:
                self.inside.pop()

    def field(
        self, name: str, prop: Mapping[str, Any], pointer: str, required: bool
    ) -> dict[str, Any] | None:
        prop = self.resolve(prop)
        if prop.get("hidden"):
            return None
        spec: dict[str, Any] = {
            "name": name,
            "pointer": pointer,
            "label": prop.get("title") or humanize(name),
            "help": prop.get("description"),
            "tooltip": prop.get("tooltip"),
            "placeholder": (prop.get("examples") or [None])[0],
            "required": required and "default" not in prop and pointer not in self.defaults,
            "group": prop.get("group"),
            "order": prop.get("order", 0),
            "widget": "input",
        }
        if "default" in prop:
            spec["default"] = prop["default"]
        elif pointer in self.defaults:
            spec["default"] = self.defaults[pointer]
        self.classify(prop, spec, name)
        if prop.get("widget"):
            spec["widget"] = prop["widget"]
        if prop.get("swatches"):
            spec["swatches"] = as_colors(prop["swatches"])
        if prop.get("choices"):
            spec["options"] = [self.option(c) for c in prop["choices"]]
            spec["widget"] = with_choices(spec["widget"], named="widget" in prop)
        if prop.get("minItems", 0) > 0:
            spec["min_items"] = prop["minItems"]
        if (spec.get("default") == "" and prop.get("minLength", 0) > 0) or (
            spec.get("default") == [] and "min_items" in spec
        ):
            # Empty is what it starts as, and not what the model takes.
            spec["required"] = True
        return spec

    def option(self, c: Any) -> dict[str, Any]:
        return choice(c)

    def classify(self, prop: Mapping[str, Any], spec: dict[str, Any], name: str) -> None:
        # Optional[X] is anyOf [X, null]; unwrap and mark clearable.
        if "anyOf" in prop and "discriminator" not in prop:
            branches = [self.resolve(b) for b in prop["anyOf"]]
            non_null = [b for b in branches if b.get("type") != "null"]
            if non_null and len(non_null) < len(branches):
                spec["clearable"] = True
                # Some types are more than one in a schema, a decimal say. What
                # the field is told, its limits and its widget, is beside them.
                one = non_null[0] if len(non_null) == 1 else {"anyOf": non_null}
                if "const" in one:
                    # It or nothing is a choice.
                    one = {**{k: v for k, v in one.items() if k != "const"}, "enum": [one["const"]]}
                said = {k: v for k, v in prop.items() if k != "anyOf"}
                self.classify({**one, **said}, spec, name)
                return
        if "oneOf" in prop or ("anyOf" in prop and "discriminator" in prop):
            self.union(prop, spec)
            return
        if prop.get(_DECIMAL):
            # A number that keeps its digits, in a schema a number or a text.
            # The app can have made something else of it.
            branches = prop.get("anyOf") or [prop]
            number = next((b for b in branches if b.get("type") == "number"), None)
            if number is not None:
                one = {**number, **{k: v for k, v in prop.items() if k != "anyOf"}}
                del one[_DECIMAL]
                self.classify(one, spec, name)
                spec["exact"] = True
                return
        if "enum" in prop:
            spec["widget"] = "select"
            spec["options"] = [self.option(v) for v in prop["enum"]]
            return
        if "const" in prop:
            spec["widget"] = "hidden"
            spec["default"] = prop["const"]
            # The one value the model takes here, which a row that becomes
            # another variant does not bring along.
            spec["fixed"] = True
            return
        t = prop.get("type")
        fmt = prop.get("format")
        if t == "string":
            if fmt == "password" or prop.get("writeOnly"):
                spec["widget"] = "password"
            elif fmt == "date":
                spec["widget"] = "date"
                # Pydantic puts no bounds for dates in the schema; the hints do.
                for k in ("min_date", "max_date"):
                    if k in prop:
                        spec[k] = prop[k]
            elif fmt == "date-time":
                spec["widget"] = "datetime"
            elif (prop.get("maxLength") or 0) > 200:
                spec["widget"] = "textarea"
            else:
                spec["widget"] = "input"
            if "maxLength" in prop:
                spec["max_length"] = prop["maxLength"]
            if "pattern" in prop:
                spec["pattern"] = prop["pattern"]
        elif t in ("integer", "number"):
            spec["widget"] = "number"
            spec["integer"] = t == "integer"
            for src, dst in (
                ("minimum", "min"),
                ("maximum", "max"),
                ("exclusiveMinimum", "min"),
                ("exclusiveMaximum", "max"),
                ("multipleOf", "step"),
            ):
                if src in prop:
                    spec[dst] = prop[src]
            if "step" in spec:
                _on_a_step(spec)
        elif t == "boolean":
            spec["widget"] = "switch"
        elif t == "array":
            items = self.resolve(prop.get("items", {}))
            if "enum" in items:
                spec["widget"] = "checkboxes"
                spec["options"] = [self.option(v) for v in items["enum"]]
                if "maxItems" in prop:
                    spec["max_items"] = prop["maxItems"]
                if prop.get("sortable"):
                    spec["sortable"] = True
            elif _is_file_ref(items):
                spec["widget"] = "files"
                for k in ("accept", "max_size_mb", "max_files"):
                    if k in prop:
                        spec[k] = prop[k]
            elif (
                items.get("type") == "object"
                or "properties" in items
                or "oneOf" in items
                or "discriminator" in items
            ):
                spec["widget"] = "list"
                # Fields of an item carry the list's pointer without an index
                # (``/items/title``): labels, file fields and the tab's draft
                # pointers (which add the index) all find them there.
                item_spec: dict[str, Any] = {"widget": "fieldset", "pointer": spec["pointer"]}
                self.classify(items, item_spec, name)
                spec["item"] = item_spec
                spec["item_label"] = items.get("title") or humanize(name)
            else:
                spec["widget"] = "tags"
                item_spec = {"widget": "input"}
                self.classify(items, item_spec, name)
                spec["item"] = item_spec
        elif _is_file_ref(prop):
            spec["widget"] = "file"
            for k in ("accept", "max_size_mb"):
                if k in prop:
                    spec[k] = prop[k]
        elif t == "object" or "properties" in prop:
            spec["widget"] = "fieldset"
            spec["fields"] = self.fields(prop, spec.get("pointer", ""))
            spec["title"] = prop.get("title")
        else:
            spec["widget"] = "input"

    def union(self, prop: Mapping[str, Any], spec: dict[str, Any]) -> None:
        branches = [self.resolve(b) for b in prop.get("oneOf") or prop.get("anyOf") or []]
        disc = prop.get("discriminator", {})
        key = disc.get("propertyName") if isinstance(disc, Mapping) else None
        variants: list[dict[str, Any]] = []
        for b in branches:
            tags: list[Any] = []
            props = b.get("properties", {})
            if key and key in props:
                tag_schema = self.resolve(props[key])
                tags = (
                    [tag_schema["const"]] if "const" in tag_schema else tag_schema.get("enum", [])
                )
            tag = tags[0] if tags else None
            pointer = spec.get("pointer", "")
            fields = [f for f in self.fields(b, pointer) if f["name"] != key]
            variant = {"tag": tag, "label": b.get("title") or humanize(str(tag)), "fields": fields}
            if len(tags) > 1:
                variant["tags"] = tags
            # What the row holds and the form does not show, such as an id.
            # A switch to another variant keeps the ones both have.
            unseen = [n for n, p in props.items() if self.resolve(p).get("hidden")]
            if unseen:
                variant["unseen"] = unseen
            variants.append(variant)
        spec["widget"] = "union"
        spec["discriminator"] = key
        spec["variants"] = variants

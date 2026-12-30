"""The Form component: a Pydantic model becomes fields, a submit becomes an instance."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Type  # noqa: UP035

from pydantic import BaseModel, PrivateAttr, field_validator

from millwork.colors import as_colors
from millwork.forms import (
    FIELD_KEYS,
    LABEL_KEYS,
    SAYS_SOMETHING,
    START,
    Issue,
    Stray,
    about_stray,
    choice,
    field_spec,
    mark_defaults,
    marked,
    names_in,
    started,
    strays,
    with_choices,
)
from millwork.nodes import Component, exact, wire_value


class Form(Component):
    type: ClassVar[str] = "Form"
    takes_children: ClassVar[bool] = False
    needs_session: ClassVar[bool] = True
    payloads: ClassVar[dict[str, str]] = {
        "on_submit": "the validated model instance",
        "on_cancel": "None",
    }
    wire_exclude: ClassVar[frozenset[str]] = frozenset({"model", "initial"})
    theme_words: ClassVar[dict[str, str]] = {"submit": "save"}

    # ``Type`` rather than ``type``: the class body's ``type`` is the component's wire name.
    model: Type[BaseModel]  # noqa: UP006
    # Any: a ``BaseModel`` annotation would make pydantic try to build one from a dict.
    initial: Any = None

    @field_validator("initial")
    @classmethod
    def _rows_that_can_be_read_again(cls, initial: Any) -> Any:
        """Rows given as something that is spent once read, a generator say,
        are made a list, since they are read when the form is drawn and
        again when it is submitted."""
        if isinstance(initial, Mapping) and any(isinstance(v, Iterator) for v in initial.values()):
            return {k: list(v) if isinstance(v, Iterator) else v for k, v in initial.items()}
        return initial

    submit: str | None = "Save"
    cancel: str | None = None
    layout: Literal["vertical", "horizontal"] | int = "vertical"
    """Where a field's label stands, above it or beside it, or a number of
    columns from 1 to 12 that the fields are laid out in, labels above. On
    a narrow screen the columns are one. Beside their fields the labels
    share a column, and a field's help stands under the field."""
    fields: list[str] | None = None
    labels: Mapping[str, Mapping[str, Any]] | None = None
    # pointer (or field name) to spec keys: widget, choices, placeholder, min, max, step, rows...
    overrides: Mapping[str, Mapping[str, Any]] | None = None
    issues: list[Issue] = []
    disabled: bool = False
    read_only: bool = False
    on_submit: Any = None
    on_cancel: Any = None

    @field_validator("layout")
    @classmethod
    def _columns(cls, layout: str | int) -> str | int:
        if isinstance(layout, int) and not 1 <= layout <= 12:
            raise ValueError(f"a form has 1 to 12 columns, not {layout}")
        return layout

    if TYPE_CHECKING:  # the signature a type checker sees; written by scripts/typed_inits.py

        def __init__(
            self,
            model: Type[BaseModel] | None = None,  # noqa: UP006
            *,
            key: str | None = None,
            hidden: bool = False,
            cls: str | None = None,
            initial: Any = None,
            submit: str | None = "Save",
            cancel: str | None = None,
            layout: Literal["vertical", "horizontal"] | int = "vertical",
            fields: list[str] | None = None,
            labels: Mapping[str, Mapping[str, Any]] | None = None,
            overrides: Mapping[str, Mapping[str, Any]] | None = None,
            issues: list[Issue] = ...,
            disabled: bool = False,
            read_only: bool = False,
            on_submit: Any = None,
            on_cancel: Any = None,
        ) -> None: ...
    else:

        def __init__(self, model: Type[BaseModel] | None = None, **props: Any) -> None:  # noqa: UP006
            if model is not None:
                props["model"] = model
            super().__init__(**props)

    # What the form was told of its fields that changes nothing, and the names
    # its fields have, for the session to warn about.
    _strays: list[Stray] = PrivateAttr(default_factory=list)
    _names: frozenset[str] = PrivateAttr(default_factory=frozenset)

    def wire_extra(self) -> dict[str, Any]:
        spec = field_spec(self.model)
        if self.labels or self.overrides or self.fields:
            # A field that ``fields`` leaves out or the model hides may be named.
            self._names = names = frozenset(names_in(spec["fields"])) | _hidden(self.model)
            own = {f["name"] for f in spec["fields"]} | _hidden(self.model)
            self._strays = [
                *(Stray("fields=", name) for name in self.fields or () if name not in own),
                *strays(self.labels or {}, "labels=", LABEL_KEYS, names),
                *strays(self.overrides or {}, "overrides=", FIELD_KEYS, names),
            ]
        if self.fields is not None:
            order = {name: i for i, name in enumerate(self.fields)}
            spec["fields"] = sorted(
                (f for f in spec["fields"] if f["name"] in order), key=lambda f: order[f["name"]]
            )
        if self.labels:
            _apply_labels(spec["fields"], self.labels)
        if self.overrides:
            _apply_overrides(spec["fields"], self.overrides)
        _stars(spec["fields"], self.overrides or {})
        initial: Any = None
        if isinstance(self.initial, BaseModel):
            initial = self.initial.model_dump(mode="json")
        elif isinstance(self.initial, Mapping):
            initial = dict(self.initial)
        elif self.initial is not None:
            raise TypeError("Form.initial is a model instance or a mapping")
        # Each row of a list says which row it is, so that a submit can say
        # which rows it still has, and the start says which start it is.
        mark_defaults(spec["fields"])
        initial = {} if initial is None else marked(spec["fields"], exact(wire_value(initial)))
        initial[START] = started(initial)
        # The key doubles as the form element's id, so a Button(type="submit", form=key)
        # anywhere on the page submits it.
        return {"schema": exact(spec), "initial": initial, "form_id": self.key}


def _about(form: Form, stray: Stray) -> str | None:
    """What to say of something a form was told that changes nothing."""
    if stray.given_as == "fields=":
        # It picks the fields of the model itself, by name.
        own = [n[1:] for n in form._names if n.startswith("/") and "/" not in n[1:]]
        return about_stray(stray, own, form.fields or ())
    table = form.labels if stray.given_as == "labels=" else form.overrides
    return about_stray(stray, form._names, table or ())


def _hidden(model: type[BaseModel]) -> set[str]:
    """The fields a model keeps out of its forms, by name and pointer."""
    names = {
        field.alias or name
        for name, field in model.model_fields.items()
        if isinstance(field.json_schema_extra, dict) and field.json_schema_extra.get("hidden")
    }
    return names | {f"/{name}" for name in names}


def _apply_labels(fields: list[dict[str, Any]], labels: Mapping[str, Mapping[str, Any]]) -> None:
    _apply(fields, labels, keys=LABEL_KEYS)


def _apply_overrides(
    fields: list[dict[str, Any]], overrides: Mapping[str, Mapping[str, Any]]
) -> None:
    _apply(fields, overrides, keys=None)


def _stars(fields: list[dict[str, Any]], overrides: Mapping[str, Mapping[str, Any]]) -> None:
    """Leave the star to the fields that have to be filled in. It goes by the
    widget a field ends up with, and what ``overrides`` say of it stands."""
    for f in fields:
        given = overrides.get(f["pointer"]) or overrides.get(f["name"]) or {}
        if "required" not in given and not f.get("min_items"):
            if f["widget"] in SAYS_SOMETHING or f.get("clearable"):
                f["required"] = False
        item = f.get("item") or {}
        for inner in (f, item, *f.get("variants", []), *item.get("variants", [])):
            _stars(inner.get("fields", []), overrides)


def _apply(
    fields: list[dict[str, Any]],
    table: Mapping[str, Mapping[str, Any]],
    keys: tuple[str, ...] | None,
) -> None:
    """Merge ``table[pointer]`` (or ``table[name]``) into each field spec, recursively.

    ``keys`` limits what is taken; ``None`` takes everything. ``choices`` becomes
    ``options`` either way, and ``swatches`` are checked for being colors.
    """
    for f in fields:
        override = table.get(f["pointer"]) or table.get(f["name"])
        if override:
            for k, v in override.items():
                if k == "choices":
                    f["options"] = [choice(c) for c in v]
                    named = keys is None and "widget" in override
                    f["widget"] = with_choices(f["widget"], named)
                elif k == "swatches" and keys is None:
                    f["swatches"] = as_colors(v)
                elif keys is None or k in keys:
                    f[k] = v
        if "fields" in f:
            _apply(f["fields"], table, keys)
        # A row of a list is a model, with fields, or a union, with variants.
        item = f.get("item") or {}
        _apply(item.get("fields", []), table, keys)
        for v in [*f.get("variants", []), *item.get("variants", [])]:
            _apply(v["fields"], table, keys)

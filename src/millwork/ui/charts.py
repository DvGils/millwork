"""Charts: rows in, a drawn chart out, coloured from the theme's chart tokens.

A chart takes rows like the Table does. ``x`` names the category or time
column; ``y`` names one value column or several (wide rows), or one value
column with ``by`` naming the column that holds the series name (long rows),
which Python pivots to wide before the wire. Series keep the order they are
given or first appear in and take ``chart-1`` to ``chart-5`` in that order,
so a series keeps its colour when a filter removes a neighbour.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, PrivateAttr, model_validator
from pydantic_core import to_jsonable_python

from millwork.deprecation import OnceADict
from millwork.nodes import Component, shown_bytes

MAX_SERIES = 5
"""Five hues the theme defines; a sixth series would need a generated colour."""

ValueFormat = Literal["number", "integer", "percent", "currency"]


class ChartClick(OnceADict):
    """A place in a chart that was pressed, as ``on_click`` gets it. ``x`` is
    the category, ``series`` the key of the series and ``value`` its value
    there, and ``values`` has the value of every series at that ``x``. A
    press beside the marks of a line or an area is on no series, so
    ``series`` and ``value`` are ``None``."""

    x: Any
    series: str | None = None
    value: Any = None
    values: dict[str, Any] = {}


class SliceClick(OnceADict):
    """A slice of a pie that was pressed, as ``on_click`` gets it. ``x``
    names the slice, ``value`` is its value and ``share`` the fraction of
    the total it is, or ``None`` when the total is zero."""

    x: Any
    value: Any = None
    share: float | None = None


def _value(v: Any) -> Any:
    # A Decimal (database rows) would become a string, and a string is a gap.
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, bytes | bytearray | memoryview):
        return shown_bytes(v)
    return to_jsonable_python(v)


def _row_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, BaseModel):
        return {k: _value(v) for k, v in row.model_dump().items()}
    if isinstance(row, Mapping):
        return {str(k): _value(v) for k, v in row.items()}
    raise TypeError(f"a chart row is a mapping or a model, not {type(row).__name__}")


def assign_colors(
    items: list[dict[str, Any]], names: Callable[[dict[str, Any]], list[str]], colors: Any
) -> None:
    """Give each item its color slot, 1 to ``MAX_SERIES``. An item ``colors``
    names takes the slot named; the rest take the free slots in drawing order.
    Color follows the entity, never its rank, so two charts over the same
    categories agree when both are told the same names. A named slot stays
    reserved when its item is absent, since a filter may have removed it and
    the others keep their colors when it comes back."""
    colors = dict(colors or {})
    taken: dict[int, str] = {}
    for name, slot in colors.items():
        if not isinstance(slot, int) or not 1 <= slot <= MAX_SERIES:
            raise ValueError(
                f"colors maps a name to a slot from 1 to {MAX_SERIES}; {name!r} is {slot!r}"
            )
        if slot in taken:
            raise ValueError(f"colors gives slot {slot} to both {taken[slot]!r} and {name!r}")
        taken[slot] = name
    free = [slot for slot in range(1, MAX_SERIES + 1) if slot not in taken]
    for item in items:
        slot = next((colors[n] for n in names(item) if n in colors), None)
        if slot is None:
            if not free:
                raise ValueError(
                    f"colors reserves {len(taken)} of {MAX_SERIES} slots, leaving none for "
                    f"{names(item)[0]!r}; name it too, or reserve fewer"
                )
            slot = free.pop(0)
        item["color"] = slot


def _series_spec(y: Any) -> list[dict[str, str]]:
    if isinstance(y, str):
        return [{"key": y, "label": y}]
    if isinstance(y, Mapping):
        return [{"key": str(k), "label": str(v)} for k, v in y.items()]
    if isinstance(y, Sequence):
        out: list[dict[str, str]] = []
        for item in y:
            if isinstance(item, str):
                out.append({"key": item, "label": item})
            elif isinstance(item, Sequence) and len(item) == 2:
                out.append({"key": str(item[0]), "label": str(item[1])})
            else:
                raise TypeError("a series is a column name or a (column, label) pair")
        return out
    raise TypeError("y is a column name, a list of them, or a mapping of column to label")


def _in_order(behind: dict[Any, set[Any]]) -> list[Any]:
    """The x values of several series on one axis: each series in its own
    order, so that one with a gap does not put the others out of theirs, and
    as they came where that leaves a choice. Series that contradict one
    another are as they came as well."""
    came = {x: n for n, x in enumerate(behind)}
    waits = dict.fromkeys(behind, 0)
    for x, after in behind.items():
        for y in after:
            waits[y] += y != x
    out: list[Any] = []
    ready = [(n, x) for x, n in came.items() if not waits[x]]
    left = set(behind)
    while left:
        if not ready:
            return list(behind)
        n, x = min(ready, key=lambda r: r[0])
        ready.remove((n, x))
        left.discard(x)
        out.append(x)
        for y in behind[x]:
            if y != x:
                waits[y] -= 1
                if not waits[y]:
                    ready.append((came[y], y))
    return out


class _Chart(Component):
    """What every chart shares: rows, the x column, series, formats, a click.
    ``animate`` lets the chart draw itself when it is first shown, and move
    from the old values to the new when its rows change."""

    wire_exclude: ClassVar[frozenset[str]] = frozenset({"rows", "y", "by", "colors"})
    payloads: ClassVar[dict[str, str]] = {
        "on_click": "a ChartClick: the category, the series, its value and the values of all",
    }

    rows: Sequence[Any]
    x: str
    y: Any
    by: str | None = None
    format: ValueFormat | None = None
    labels: bool = False
    legend: bool | None = None
    emphasis: str | None = None
    colors: dict[str, int] | None = None
    height: int | None = None
    animate: bool = False
    on_click: Any = None

    # Built once from the rows: the series in drawing order and the wide points.
    _series: list[dict[str, Any]] = PrivateAttr()
    _points: list[dict[str, Any]] = PrivateAttr()

    if TYPE_CHECKING:  # the signature a type checker sees; written by scripts/typed_inits.py

        def __init__(
            self,
            rows: Sequence[Any] = (),
            *children: Any,
            key: str | None = None,
            hidden: bool = False,
            cls: str | None = None,
            x: str,
            y: Any,
            by: str | None = None,
            format: ValueFormat | None = None,
            labels: bool = False,
            legend: bool | None = None,
            emphasis: str | None = None,
            colors: dict[str, int] | None = None,
            height: int | None = None,
            animate: bool = False,
            on_click: Any = None,
        ) -> None: ...
    else:

        def __init__(self, rows: Sequence[Any] = (), **props: Any) -> None:
            super().__init__(rows=rows, **props)

    @model_validator(mode="after")
    def _check(self) -> _Chart:
        if self.by is not None and not isinstance(self.y, str):
            raise ValueError("with by=, y names the one column that holds the values")
        dicts = [_row_dict(r) for r in self.rows]
        if dicts:
            wanted = [self.x, self.by, str(self.y)] if self.by else [self.x]
            missing = [c for c in wanted if c not in dicts[0]]
            if missing:
                raise ValueError(f"the rows have no column {missing[0]!r}")
        series = self._build_series(dicts)
        if not series:
            raise ValueError("a chart needs at least one series")
        if len(series) > MAX_SERIES:
            raise ValueError(
                f"a chart draws {MAX_SERIES} series at most; fold the rest into one, "
                "or draw several charts"
            )
        keys = [s["key"] for s in series]
        if len(set(keys)) != len(keys):
            raise ValueError("series keys repeat")
        if "x" in keys:
            raise ValueError("a series cannot be called 'x'; that name is the category")
        # With `by` the series are the rows', and one that has none today is
        # still a name.
        if self.emphasis is not None and self.emphasis not in keys and self.by is None:
            raise ValueError(f"emphasis names a series; {self.emphasis!r} is not one of {keys}")
        if dicts and self.by is None:
            missing = [k for k in keys if k not in dicts[0]]
            if missing:
                hint = ""
                if isinstance(self.y, tuple) and len(self.y) == 2:
                    hint = " (a (column, label) pair goes inside a list)"
                raise ValueError(f"the rows have no column {missing[0]!r}{hint}")
        assign_colors(series, lambda s: [s["key"], s["label"]], self.colors)
        self._series = series
        self._points = self._build_points(dicts, keys)
        return self

    def _build_series(self, dicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self.by is None:
            return _series_spec(self.y)
        value = str(self.y)
        seen: dict[str, None] = {}
        for r in dicts:
            name = r.get(self.by)
            if name is not None:
                seen.setdefault(str(name), None)
        return [{"key": k, "label": k} for k in seen] or [{"key": value, "label": value}]

    def _build_points(self, dicts: list[dict[str, Any]], keys: list[str]) -> list[dict[str, Any]]:
        if self.by is None:
            return [{"x": r.get(self.x), **{k: r.get(k) for k in keys}} for r in dicts]
        value = str(self.y)
        order: dict[Any, dict[str, Any]] = {}
        # Which x comes right behind which, in each series by itself.
        behind: dict[Any, set[Any]] = {}
        last: dict[str, Any] = {}
        for r in dicts:
            x, name = r.get(self.x), r.get(self.by)
            try:
                point = order.get(x)
            except TypeError:
                raise ValueError(f"with by=, x values must be hashable, not {x!r}") from None
            if point is None:
                point = order[x] = {"x": x}
                behind[x] = set()
            if str(name) in last:
                behind[last[str(name)]].add(x)
            last[str(name)] = x
            if name is None:
                continue
            if str(name) in point:
                raise ValueError(
                    f"two rows have {self.x}={x!r} and {self.by}={name!r}; group the rows first"
                )
            point[str(name)] = r.get(value)
        return [{"x": x, **{k: order[x].get(k) for k in keys}} for x in _in_order(behind)]

    def series(self) -> list[dict[str, Any]]:
        """The series on the wire: ``{key, label, color}`` in drawing order."""
        return self._series

    def points(self) -> list[dict[str, Any]]:
        """Wide rows: ``x`` plus one value per series key, in row order."""
        return self._points

    def wire_extra(self) -> dict[str, Any]:
        return {"data": self._points, "series": self._series}


class BarChart(_Chart):
    """Bars for magnitudes by category: grouped, ``stacked``, ``horizontal``.

    ``stacked="percent"`` stacks to a full bar. ``diverging`` is for an
    ordered scale such as agree to disagree: the series are a scale from
    one pole to the other, drawn to either side of a neutral midpoint, and
    coloured from two hues through grey instead of five. Its values are
    counts, never negative, and it draws no value labels.
    """

    type: ClassVar[str] = "BarChart"
    takes_children: ClassVar[bool] = False
    stacked: bool | Literal["percent"] = False
    horizontal: bool = False
    diverging: bool = False

    @model_validator(mode="after")
    def _check_bars(self) -> BarChart:
        if self.diverging and self.stacked == "percent":
            raise ValueError("a diverging chart is stacked around its midpoint; percent is not")
        if self.diverging and (self.emphasis is not None or self.colors is not None):
            raise ValueError("a diverging chart colours a scale, not one series")
        if self.diverging:
            for point in self.points():
                for k, v in point.items():
                    if k != "x" and isinstance(v, int | float) and v < 0:
                        raise ValueError(
                            f"a diverging chart stacks counts to either side; {k}={v!r} is negative"
                        )
        return self

    if TYPE_CHECKING:  # the signature a type checker sees; written by scripts/typed_inits.py

        def __init__(
            self,
            rows: Sequence[Any] = (),
            *,
            key: str | None = None,
            hidden: bool = False,
            cls: str | None = None,
            x: str,
            y: Any,
            by: str | None = None,
            format: ValueFormat | None = None,
            labels: bool = False,
            legend: bool | None = None,
            emphasis: str | None = None,
            colors: dict[str, int] | None = None,
            height: int | None = None,
            animate: bool = False,
            on_click: Any = None,
            stacked: bool | Literal["percent"] = False,
            horizontal: bool = False,
            diverging: bool = False,
        ) -> None: ...


YRange = tuple[float | None, float | None]


def _check_range(y_range: YRange | None) -> None:
    if y_range is None:
        return
    low, high = y_range
    if low is not None and high is not None and low >= high:
        raise ValueError(f"y_range runs from low to high; {y_range!r} does not")


class LineChart(_Chart):
    """Lines over an ordered x: one per series, a crosshair tooltip across them.

    ``curve`` smooths the lines; ``dots`` marks every point. ``y_range``
    sets the value axis, ``(low, high)``, where either may be None to keep
    the data's own bound: for values that sit close together far from zero,
    where an axis from zero would show a flat line.
    """

    type: ClassVar[str] = "LineChart"
    takes_children: ClassVar[bool] = False
    curve: bool = False
    dots: bool = False
    y_range: YRange | None = None

    @model_validator(mode="after")
    def _check_line(self) -> LineChart:
        _check_range(self.y_range)
        return self

    if TYPE_CHECKING:  # the signature a type checker sees; written by scripts/typed_inits.py

        def __init__(
            self,
            rows: Sequence[Any] = (),
            *,
            key: str | None = None,
            hidden: bool = False,
            cls: str | None = None,
            x: str,
            y: Any,
            by: str | None = None,
            format: ValueFormat | None = None,
            labels: bool = False,
            legend: bool | None = None,
            emphasis: str | None = None,
            colors: dict[str, int] | None = None,
            height: int | None = None,
            animate: bool = False,
            on_click: Any = None,
            curve: bool = False,
            dots: bool = False,
            y_range: YRange | None = None,
        ) -> None: ...


class AreaChart(_Chart):
    """Lines with the space under them filled; ``stacked`` adds the series up.
    ``y_range`` sets the value axis as on a line chart."""

    type: ClassVar[str] = "AreaChart"
    takes_children: ClassVar[bool] = False
    stacked: bool | Literal["percent"] = False
    curve: bool = False
    y_range: YRange | None = None

    @model_validator(mode="after")
    def _check_area(self) -> AreaChart:
        _check_range(self.y_range)
        if self.y_range is not None and self.stacked == "percent":
            raise ValueError(
                "a chart stacked to percent runs from 0 to 100%; y_range does not apply"
            )
        return self

    if TYPE_CHECKING:  # the signature a type checker sees; written by scripts/typed_inits.py

        def __init__(
            self,
            rows: Sequence[Any] = (),
            *,
            key: str | None = None,
            hidden: bool = False,
            cls: str | None = None,
            x: str,
            y: Any,
            by: str | None = None,
            format: ValueFormat | None = None,
            labels: bool = False,
            legend: bool | None = None,
            emphasis: str | None = None,
            colors: dict[str, int] | None = None,
            height: int | None = None,
            animate: bool = False,
            on_click: Any = None,
            stacked: bool | Literal["percent"] = False,
            curve: bool = False,
            y_range: YRange | None = None,
        ) -> None: ...


class PieChart(Component):
    """Shares of a whole: one slice per row, ``x`` naming the slice and ``y``
    the value. Slices take ``chart-1`` to ``chart-5`` in row order, or the slot
    ``colors`` names for them. Over five, the smallest fold into one slice
    named by ``other``, drawn in grey; with
    ``other=None`` a sixth row is refused instead. ``donut`` leaves the middle
    open and ``center`` writes a figure there. ``labels`` writes each slice's
    share beside it. ``animate`` lets the pie sweep around when it is first
    shown."""

    type: ClassVar[str] = "PieChart"
    takes_children: ClassVar[bool] = False
    theme_words: ClassVar[dict[str, str]] = {"other": "other"}
    payloads: ClassVar[dict[str, str]] = {
        "on_click": "a SliceClick: the slice, its value and its share of the total",
    }
    wire_exclude: ClassVar[frozenset[str]] = frozenset({"rows", "y", "other", "colors"})

    rows: Sequence[Any]
    x: str
    y: str
    format: ValueFormat | None = None
    labels: bool = False
    legend: bool | None = None
    donut: bool = False
    center: str | None = None
    other: str | None = "Other"
    colors: dict[str, int] | None = None
    height: int | None = None
    animate: bool = False
    on_click: Any = None

    _slices: list[dict[str, Any]] = PrivateAttr()

    if TYPE_CHECKING:  # the signature a type checker sees; written by scripts/typed_inits.py

        def __init__(
            self,
            rows: Sequence[Any] = (),
            *,
            key: str | None = None,
            hidden: bool = False,
            cls: str | None = None,
            x: str,
            y: str,
            format: ValueFormat | None = None,
            labels: bool = False,
            legend: bool | None = None,
            donut: bool = False,
            center: str | None = None,
            other: str | None = "Other",
            colors: dict[str, int] | None = None,
            height: int | None = None,
            animate: bool = False,
            on_click: Any = None,
        ) -> None: ...
    else:

        def __init__(self, rows: Sequence[Any] = (), **props: Any) -> None:
            super().__init__(rows=rows, **props)

    @model_validator(mode="after")
    def _check(self) -> PieChart:
        if self.x == self.y:
            raise ValueError("x names the slice and y its value; they are different columns")
        dicts = [_row_dict(r) for r in self.rows]
        if dicts:
            for c in (self.x, self.y):
                if c not in dicts[0]:
                    raise ValueError(f"the rows have no column {c!r}")
        slices: list[dict[str, Any]] = []
        for r in dicts:
            v = r.get(self.y)
            if v is None:
                continue
            if not isinstance(v, int | float):
                raise ValueError(f"a slice's value is a number, not {v!r}")
            if v != v:
                # No number is no slice, as nothing is.
                continue
            if v < 0:
                raise ValueError(
                    f"a pie has no negative slice; {self.x}={r.get(self.x)!r} is {v!r}"
                )
            slices.append({"x": r.get(self.x), "value": v, "other": False})
        if len(slices) > MAX_SERIES:
            if self.other is None:
                raise ValueError(
                    f"a pie draws {MAX_SERIES} slices at most; fold the rest into one, "
                    "or let other= name the slice they fold into"
                )
            # The largest keep their place and their colour; the rest become one.
            ranked = sorted(range(len(slices)), key=lambda i: slices[i]["value"], reverse=True)
            kept = sorted(ranked[: MAX_SERIES - 1])
            rest = sum(slices[i]["value"] for i in ranked[MAX_SERIES - 1 :])
            slices = [slices[i] for i in kept] + [{"x": self.other, "value": rest, "other": True}]
        assign_colors([s for s in slices if not s["other"]], lambda s: [str(s["x"])], self.colors)
        self._slices = slices
        return self

    def slices(self) -> list[dict[str, Any]]:
        """The slices on the wire: ``{x, value, other, color}`` in drawing order,
        the folded slice without a color since it is drawn in grey."""
        return self._slices

    def wire_extra(self) -> dict[str, Any]:
        # The folded slice is named here, as the page is drawn, so a chart
        # made before any session existed still gets the theme's word.
        other = self.in_theme_words("other")
        return {"data": [{**s, "x": other} if s["other"] else s for s in self._slices]}


__all__ = ["AreaChart", "BarChart", "LineChart", "PieChart", "MAX_SERIES"]

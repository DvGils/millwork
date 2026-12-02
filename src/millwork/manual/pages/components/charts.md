---
title: Charts
order: 5
description: Bar, line, area and pie charts from rows, and a sparkline on a stat.
---

# Charts
<!-- keywords: chart, graph, plot, visualization, dashboard -->

A chart takes rows, like the Table does. `x` names the category or time
column and `y` the value column, or several of them. Each series takes the
next of the theme's five chart colors, in the order given, and keeps it
when a neighbor disappears. A pie colors its slices by row and a bar
its series by column, so two charts over the same categories agree only
when told. `colors={"Costs": 2}` fixes a series to a slot, 1 to 5, by key
or label, so two charts over the same categories paint each one alike. A named slot stays reserved while its series is filtered away,
and the series not named take the free slots in order. Five series is the
limit. A sixth has no
color of its own, so a bar, line or area chart refuses it, and the app
folds the rest into one series or draws a second chart. A pie folds its
smallest slices into one for the same reason, since a slice is a row and
the chart can see which are small. Every chart has a tooltip, and a legend
appears from two series up.

## Bar chart

`ui.BarChart` compares magnitudes by category. `labels=True` writes the
value at the end of each bar, and `format` chooses `number`, `integer`,
`percent` or `currency`.

```python live
MONTHS = [
    {"month": "Jan", "sales": 42, "costs": 31, "visits": 1200},
    {"month": "Feb", "sales": 48, "costs": 30, "visits": 1350},
    {"month": "Mar", "sales": 55, "costs": 34, "visits": 1600},
    {"month": "Apr", "sales": 51, "costs": 35, "visits": 1500},
    {"month": "May", "sales": 63, "costs": 38, "visits": 1900},
    {"month": "Jun", "sales": 70, "costs": 41, "visits": 2100},
]

ui.BarChart(MONTHS, x="month", y={"sales": "Sales", "costs": "Costs"}, labels=True, height=220)
```

## Stacked, percent and horizontal

`stacked=True` adds the series up, and `stacked="percent"` draws every bar
full to show each series' share. `horizontal=True` turns the chart on its
side, which suits long category names.

```python live
SHARE = [
    {"channel": "Direct", "new": 120, "returning": 340},
    {"channel": "Search engines", "new": 410, "returning": 190},
    {"channel": "Social media", "new": 230, "returning": 80},
    {"channel": "Newsletter", "new": 40, "returning": 260},
]

ui.Grid(
    ui.BarChart(SHARE, x="channel", y=["new", "returning"], stacked=True, height=200),
    ui.BarChart(
        SHARE, x="channel", y=["new", "returning"], stacked="percent", horizontal=True, height=200
    ),
    cols={"sm": 1, "md": 2},
)
```

## Long rows

Data often arrives with one row per series and category. `by` names the
column that holds the series name, and `y` the one column with the
values. Python pivots the rows before they leave. Each distinct value of
that column is a series, so the limit of five holds here too, and a
column with more values is refused until the rows fold the rest into one.

```python live
REGIONS = [
    {"quarter": "Q1", "region": "North", "orders": 120},
    {"quarter": "Q1", "region": "South", "orders": 90},
    {"quarter": "Q2", "region": "North", "orders": 140},
    {"quarter": "Q2", "region": "South", "orders": 110},
    {"quarter": "Q3", "region": "North", "orders": 135},
    {"quarter": "Q3", "region": "South", "orders": 150},
]

ui.BarChart(REGIONS, x="quarter", y="orders", by="region", height=200)
```

## A diverging scale

When the series are steps of one ordered scale, `diverging=True` draws
them to either side of the midpoint, colored from one hue through gray to
another instead of five unrelated colors. The middle step, when there is
one, straddles the axis.

```python live
WEATHER = [
    {"month": "Mar", "freezing": 4, "cold": 12, "mild": 10, "warm": 5, "hot": 0},
    {"month": "Apr", "freezing": 1, "cold": 8, "mild": 14, "warm": 7, "hot": 0},
    {"month": "May", "freezing": 0, "cold": 3, "mild": 12, "warm": 13, "hot": 3},
    {"month": "Jun", "freezing": 0, "cold": 1, "mild": 8, "warm": 15, "hot": 6},
]

ui.BarChart(
    WEATHER,
    x="month",
    y=["freezing", "cold", "mild", "warm", "hot"],
    diverging=True,
    horizontal=True,
    height=200,
)
```

## Emphasis

Often one series is the point and the rest are context. `emphasis` names
the one that keeps its color, and the others recede into gray.

```python live
ui.LineChart(
    MONTHS,
    x="month",
    y={"sales": "Sales", "costs": "Costs"},
    emphasis="sales",
    labels=True,
    height=200,
)
```

## Line and area

`ui.LineChart` draws a trend over an ordered x. `curve=True` smooths it,
`dots=True` marks the points, and `labels=True` names each line at its end
rather than numbering every point. `ui.AreaChart` fills under the line,
and `stacked=True` adds the series up.

The value axis of a bar chart starts at zero, since a bar's length is its
value. A line or an area sits where its data is, and `y_range=(low, high)`
pins either end, with `None` for one that follows the data. Values that
sit close together far from zero, a measure that drifts around 1.0 say,
would otherwise read as a flat line.

```python live
ui.Grid(
    ui.LineChart(MONTHS, x="month", y="visits", curve=True, dots=True, height=200),
    ui.AreaChart(
        MONTHS, x="month", y={"sales": "Sales", "costs": "Costs"}, stacked=True, height=200
    ),
    cols={"sm": 1, "md": 2},
)
```

```python live
DRIFT = [{"day": d, "speed": 1 + 0.004 * d + (0.01 if d % 3 == 0 else 0)} for d in range(1, 21)]
ui.Grid(
    ui.LineChart(DRIFT, x="day", y={"speed": "Ratio to the baseline"}, height=180),
    ui.LineChart(DRIFT, x="day", y={"speed": "The same, from zero"}, y_range=(0, None), height=180),
    cols={"sm": 1, "md": 2},
)
```

## Motion

`animate=True` lets a chart draw itself. Bars grow from the baseline, a
line is drawn from its first point, an area follows its line and a pie
sweeps around, all in the same six tenths of a second. It happens when
the chart is first shown, which for a chart in a tab is the first time
the tab is opened. A chart in a dialog draws itself each time the dialog
opens. When the rows or the series change, the marks move from the old
values to the new. Another width, height or color does not set a chart
in motion. Value labels are written once the marks have arrived, and so
are the dots of a line that draws itself.

A reader whose system asks for less motion gets the chart as it is at
the end, and so does a page that is printed while a chart is moving.

```python live
from pydantic import BaseModel


class Half(BaseModel):
    second: bool = False


LATER = [
    {"month": "Jul", "sales": 66, "visits": 2000},
    {"month": "Aug", "sales": 58, "visits": 1700},
    {"month": "Sep", "sales": 74, "visits": 2300},
    {"month": "Oct", "sales": 81, "visits": 2500},
    {"month": "Nov", "sales": 77, "visits": 2400},
    {"month": "Dec", "sales": 90, "visits": 2900},
]


def example(s):
    half = s.state.half
    rows = LATER if half.second else MONTHS
    return ui.Stack(
        ui.Button(
            "The first half" if half.second else "The second half",
            variant="outline",
            on_click=lambda s, _: setattr(half, "second", not half.second),
            cls="self-start",
        ),
        ui.Grid(
            ui.BarChart(rows, x="month", y="sales", labels=True, animate=True, height=200),
            ui.LineChart(rows, x="month", y="visits", animate=True, height=200),
            cols={"sm": 1, "md": 2},
        ),
        gap=3,
    )
```

## Clicks

`on_click` receives the point. It has the `x`, the `series` key and
`value` for a bar, and `values` for every series at that x. On a line or
area chart the click lands on the nearest x.

A chart with `on_click` takes the keyboard as well. Tab reaches the
chart, the left and right arrow keys move its tooltip, and Enter or
Space presses the point the tooltip is on. On a bar chart with several
series that press has the `x` and the `values`, and no `series`. A chart
the keyboard comes back to shows no tooltip, and Enter or an arrow key
brings it back.

```python live
from pydantic import BaseModel


class Picked(BaseModel):
    text: str = "Click a bar."


def picked(s, point):
    s.state.picked.text = f"{point['series']} in {point['x']}: {point['value']}"


def example(s):
    return ui.Stack(
        ui.BarChart(MONTHS, x="month", y=["sales", "costs"], on_click=picked, height=180),
        ui.Text(s.state.picked.text, variant="muted"),
        gap=2,
    )
```

## Stat

`ui.Stat` is the headline number, drawn as a card of its own, so it goes
straight into a `Grid` and not inside a `ui.Card`. `delta` is the change,
drawn with its direction, and `good="down"` says a fall is the welcome
move, as it is for costs or errors. `trend` draws a sparkline whose last
point is the current one.

```python live
ui.Grid(
    ui.Stat(label="Revenue", value="€ 70k", delta=0.11, trend=[42, 48, 55, 51, 63, 70]),
    ui.Stat(label="Costs", value="€ 41k", delta=0.08, good="down", trend=[31, 30, 34, 35, 38, 41]),
    ui.Stat(label="Open tickets", value="12", delta=-3, delta_format="number", good="down"),
    cols={"sm": 1, "md": 3},
)
```

## Pie and donut

`ui.PieChart` shows how one whole splits, with one slice per row. `x`
names the slice and `y` its value. Slices take the theme's five chart
colors in row order, or the slot `colors` names for a slice, and over five
the smallest fold into one gray slice named by `other`, which `other=None`
turns into a refusal instead.
`labels=True` writes each slice's share beside it, `donut=True` leaves the
middle open, and `center` writes a figure there. A pie reads well for a
split at a glance with a few parts. When the parts need comparing with
each other, ranked bars show the differences more exactly.

```python live
CHANNELS = [
    {"channel": "Direct", "visits": 1200},
    {"channel": "Search", "visits": 4100},
    {"channel": "Social", "visits": 2300},
    {"channel": "Newsletter", "visits": 400},
    {"channel": "Partners", "visits": 900},
    {"channel": "Ads", "visits": 300},
    {"channel": "Print", "visits": 150},
]

ui.Grid(
    ui.PieChart(CHANNELS, x="channel", y="visits", labels=True, height=220),
    ui.PieChart(
        CHANNELS, x="channel", y="visits", donut=True, center="9,350", format="integer", height=220
    ),
    cols={"sm": 1, "md": 2},
)
```

`on_click` receives the slice, with its `x`, `value` and `share`. From
the keyboard, Enter or Space presses the slice the tooltip is on.

## Plotly and other libraries
<!-- keywords: matplotlib, altair, echarts, d3, vega -->

The catalog draws the forms most pages need. For anything else, an app
brings its own library through a custom component. Plotly is the common
case, and the same shape works for any library that draws into a div.

The page may only run scripts from its own origin, so the app serves the
library itself. Put `plotly.min.js` in the app's `public/` folder. The
custom component loads it once, then hands the figure to Plotly whenever
the props change.

```jsx
// components/Plotly.jsx
import { useEffect, useRef } from "react";

let loading = null;

function loadPlotly() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  loading ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `${window.__mw.base || ""}/public/plotly.min.js`;
    script.onload = () => resolve(window.Plotly);
    script.onerror = () => reject(new Error("plotly.min.js did not load"));
    document.head.appendChild(script);
  });
  return loading;
}

export default function Plotly({ props }) {
  const ref = useRef(null);
  useEffect(() => {
    let alive = true;
    loadPlotly().then((Plotly) => {
      if (!alive || !ref.current) return;
      const { data, layout } = props.figure;
      Plotly.react(ref.current, data, layout, { responsive: true, displaylogo: false });
    });
    return () => {
      alive = false;
    };
  }, [props.figure]);
  useEffect(() => () => window.Plotly?.purge(ref.current), []);
  return <div ref={ref} style={{ width: "100%", height: props.height ?? 320 }} />;
}
```

On the Python side a figure is built as usual and sent as JSON. A
transparent background lets the page's own colors through in both
schemes, though the figure's own colors stay Plotly's rather than the
theme's. Plotly Express wants pandas installed next to it. Graph objects
need nothing.

```python
import json

import plotly.express as px

def example(s):
    fig = px.line(MONTHS, x="month", y="visits", markers=True)
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin={"l": 0, "r": 0, "t": 0, "b": 0},
    )
    return ui.Custom("Plotly", props={"figure": json.loads(fig.to_json()), "height": 300})
```

A click on a bar or a point can come back the same way as in the Hello
component. Register a Plotly event on the div and call `emit`.

## Images from Python
<!-- keywords: matplotlib, png, svg, figure -->

Any library that renders to SVG or PNG works without a component at all.
The session keeps the bytes and `ui.Image` shows them. There is no
tooltip, no theme awareness and no script in the browser.

```python
import io

import matplotlib.pyplot as plt

def example(s):
    fig, ax = plt.subplots(figsize=(6, 3))
    ax.plot([m["month"] for m in MONTHS], [m["visits"] for m in MONTHS])
    out = io.BytesIO()
    fig.savefig(out, format="svg", transparent=True)
    plt.close(fig)
    return ui.Image(src=s.files.add(out.getvalue(), name="visits.svg"), alt="Visits per month")
```

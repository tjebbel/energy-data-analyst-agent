"""Chart building with Plotly. The model picks the chart; this module draws it consistently.

House style: every chart has a title and a subtitle, and a highlighted category (by
default the Netherlands) is drawn in orange while the rest stay muted.
"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

HIGHLIGHT = "#F28C28"  # orange
MUTED = ["#4C6A92", "#8DA9C4", "#A3A3A3", "#6B8F71", "#B5838D", "#7A7A7A", "#9FB4C7", "#C2B280"]
KINDS = ("line", "bar", "scatter", "area", "histogram", "box")


class ChartError(ValueError):
    pass


def make_chart(
    frame: pd.DataFrame,
    kind: str,
    x: str,
    y: str | list[str] | None = None,
    color: str | None = None,
    title: str = "",
    subtitle: str = "",
    highlight: list[str] | None = None,
) -> go.Figure:
    if kind not in KINDS:
        raise ChartError(f"Unknown chart kind {kind!r}. Use one of: {', '.join(KINDS)}.")
    ys = [y] if isinstance(y, str) else list(y or [])
    needed = [c for c in [x, color, *ys] if c]
    missing = [c for c in needed if c not in frame.columns]
    if missing:
        raise ChartError(f"Columns not in the result: {missing}. Available: {list(frame.columns)}")
    if kind != "histogram" and not ys:
        raise ChartError(f"A {kind} chart needs a y column.")

    highlight = [str(h) for h in (highlight or [])]
    color_map = None
    if color and highlight:
        categories = [str(c) for c in frame[color].dropna().unique()]
        others = iter(MUTED * (len(categories) // len(MUTED) + 1))
        color_map = {c: HIGHLIGHT if c in highlight else next(others) for c in categories}

    args = {"x": x, "color": color, "color_discrete_map": color_map, "template": "plotly_white"}
    y_arg = ys[0] if len(ys) == 1 else (ys or None)
    if kind == "line":
        fig = px.line(frame, y=y_arg, markers=len(frame) <= 40, **args)
    elif kind == "bar":
        fig = px.bar(frame, y=y_arg, barmode="group", **args)
    elif kind == "scatter":
        fig = px.scatter(frame, y=y_arg, **args)
    elif kind == "area":
        fig = px.area(frame, y=y_arg, **args)
    elif kind == "histogram":
        fig = px.histogram(frame, y=y_arg, **args)
    else:
        fig = px.box(frame, y=y_arg, **args)

    # Without a colour column, highlight matching x categories in a bar chart.
    if kind == "bar" and highlight and not color and len(ys) == 1:
        bar_colors = [HIGHLIGHT if str(v) in highlight else MUTED[0] for v in frame[x]]
        fig.update_traces(marker_color=bar_colors)

    heading = title or (f"{', '.join(ys)} by {x}" if ys else x)
    if subtitle:
        heading += f"<br><sup>{subtitle}</sup>"
    fig.update_layout(title={"text": heading}, legend_title_text=color or "", margin={"t": 80})
    return fig

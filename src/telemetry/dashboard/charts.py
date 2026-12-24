"""Shared SVG: sparklines, the trend line with experiment annotations, the dual chart, and the series block the page scripts read."""

from __future__ import annotations

import html
import json
from collections.abc import Callable
from pathlib import Path

from telemetry.dashboard.series import (
    Point,
    Series,
    build_series,
)
from telemetry.dashboard.sources import (
    LEDGER_METRIC_MAPPING,
    Experiment,
    _experiment_signals,
)
from telemetry.dashboard.style import (
    _MONTH_ABBR,
    _fmt_value,
)

# ---------------------------------------------------------------------------
# trend_7d — the reusable sparkline component (GUA-137)
# ---------------------------------------------------------------------------

# Distinct from the _SPARK_* constants below — those size the friction bar
# sparkline, which is a different component with a different geometry.
_TREND_W = 100
_TREND_H = 20
# Inset so a 2px stroke at the extremes is not clipped by the viewBox edge.
_TREND_PAD = 2


def _sparkline_svg(points: list[Point], *, unit: str = "") -> str:
    """Render `points` as a 100x20 inline-SVG polyline.

    Pure: takes points, returns markup, touches no store. Fewer than two points
    renders a placeholder rather than a line — one observation is not a trend,
    and a flat line drawn through it would read as "stable" on evidence that
    cannot show stability (metric-fence convention).
    """
    if len(points) < 2:
        return (
            f'<span class="trend-none" title="not enough daily observations to plot a trend">'
            f"no trend (n={len(points)})</span>"
        )

    values = [p.value for p in points]
    lo, hi = min(values), max(values)
    span = hi - lo
    usable = _TREND_H - 2 * _TREND_PAD
    step = _TREND_W / (len(points) - 1)

    coords = []
    for i, value in enumerate(values):
        x = i * step
        # Flat series (span == 0) plots down the middle rather than dividing by
        # zero — a real, if uneventful, trend.
        frac = 0.5 if span == 0 else (value - lo) / span
        # SVG y grows downward; invert so larger values sit higher.
        y = _TREND_PAD + (1 - frac) * usable
        coords.append(f"{x:g},{y:g}")

    tooltip = " · ".join(f"{p.date}={_fmt_value(p.value, unit)}" for p in points)
    return (
        f'<svg class="sparkline" viewBox="0 0 {_TREND_W} {_TREND_H}" '
        f'width="120" height="20" role="img" aria-label="7-day trend">'
        f"<title>{html.escape(tooltip)}</title>"
        f'<polyline points="{" ".join(coords)}" fill="none" stroke="currentColor" '
        f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
        f"</svg>"
    )


def trend_7d(metric: str, store: Path, *, days: int = 7, unit: str = "") -> str:
    """Inline-SVG sparkline of `metric`'s last `days` daily observations.

    One component, many call sites: skills, experiments and friction tiles all
    render the same markup. Faceted (per-regime) metrics are flattened to a
    single chronological line — a sparkline has no room for a legend, and the
    full faceted view already exists in the main trend charts.

    Days with no observation are *skipped*, never zero-filled: a day with no
    sessions is missing data, and imputing zero would draw a crash that did not
    happen.
    """
    series = build_series(metric, store, period="day")
    if series.faceted:
        points = sorted(
            (p for panel in series.panels for p in panel.points),
            key=lambda p: p.date,
        )
    else:
        points = list(series.points)
    return _sparkline_svg(points[-days:], unit=unit)


def _svg_line(
    points: list[Point],
    color: str,
    width: int = 640,
    height: int = 160,
    unit: str = "count",
    experiments: list[Experiment] | None = None,
    changes: list[tuple[str, str]] | None = None,
) -> str:
    """A minimal 2px trend line with y-axis labels and x-axis month ticks.

    `changes` is a list of (date, label): each draws a labelled vertical line where the
    metric's definition changed, so a step there is not read as a change in behaviour.

    `experiments` (LIB-59) draws one dated vertical annotation line per mapped
    ledger experiment that falls within the plotted date range -- see
    `_render_annotations`. Omitted by every caller that has no experiments to
    bind, so charts with no mapping render exactly as before.
    """
    if not points:
        return '<p class="empty">no data</p>'
    pad_left = 48
    pad_bottom = 18
    plot_w = width - pad_left
    plot_h = height - pad_bottom
    values = [p.value for p in points]
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = plot_w / max(len(points) - 1, 1)

    def _x(i: int) -> float:
        return pad_left + i * step

    def _y(v: float) -> float:
        return plot_h - ((v - lo) / span) * (plot_h - 20) - 10

    coords = " ".join(f"{_x(i):.1f},{_y(p.value):.1f}" for i, p in enumerate(points))
    dots = "".join(
        f'<circle cx="{_x(i):.1f}" cy="{_y(p.value):.1f}" r="4" '
        f'fill="{color}"><title>{html.escape(p.date)}: {p.value:g} (n={p.n})</title></circle>'
        for i, p in enumerate(points)
    )

    y_labels = (
        f'<text x="{pad_left - 4}" y="{_y(hi):.1f}" text-anchor="end" '
        f'dominant-baseline="middle" class="axis-label">{html.escape(_fmt_value(hi, unit))}</text>'
        f'<text x="{pad_left - 4}" y="{_y(lo):.1f}" text-anchor="end" '
        f'dominant-baseline="middle" class="axis-label">{html.escape(_fmt_value(lo, unit))}</text>'
    )

    x_labels = ""
    if len(points) > 14:
        seen_months: set[str] = set()
        for i, p in enumerate(points):
            month_str = p.date[:7]
            if month_str not in seen_months:
                seen_months.add(month_str)
                month_num = int(p.date[5:7])
                x_labels += (
                    f'<text x="{_x(i):.1f}" y="{height - 2}" text-anchor="middle" '
                    f'class="axis-label">{_MONTH_ABBR[month_num]}</text>'
                )
    else:
        x_labels = (
            f'<text x="{_x(0):.1f}" y="{height - 2}" text-anchor="start" '
            f'class="axis-label">{html.escape(points[0].date[5:])}</text>'
            f'<text x="{_x(len(points) - 1):.1f}" y="{height - 2}" text-anchor="end" '
            f'class="axis-label">{html.escape(points[-1].date[5:])}</text>'
        )

    annotations = _render_annotations(points, experiments, _x, plot_h) if experiments else ""
    annotations += _render_changes(points, changes or [], _x, plot_h, width)

    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" preserveAspectRatio="none">'
        f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round"/>{dots}{annotations}{y_labels}{x_labels}'
        f"</svg>"
    )


# Neutral annotation colour, distinct from every --chart-N line colour in
# both themes -- see LIB-59 issue comment (2026-08-01): the ledger's Status
# column no longer leads with a stable `hypothesis`/`FRICTION` vocabulary (all
# 32 rows now lead with `hypothesis`), so colour-by-status would render every
# annotation identically and carry zero information. One neutral colour for
# all annotations; the hover tooltip carries the full status text instead.
_ANNOTATION_COLOR = "#8a8a86"


def _render_annotations(
    points: list[Point],
    experiments: list[Experiment],
    x_of: Callable[[int], float],
    plot_h: float,
) -> str:
    """One dated vertical line per experiment that falls inside `points`' date range.

    `x_of` is `_svg_line`'s own index->x closure; the date is located by linear
    interpolation between the two bracketing points (or snapped to an exact
    match) so an annotation lines up with the same x-scale as the trend line
    it sits behind. Experiments outside the series' first/last date render
    nothing -- there is no x-coordinate for them on this chart.
    """
    if not points:
        return ""
    first, last = points[0].date, points[-1].date
    marks = ""
    for exp in experiments:
        if not (first <= exp.date <= last):
            continue
        x = _annotation_x(points, exp.date, x_of)
        if x is None:
            continue
        title = html.escape(f"{exp.name} — {exp.metric} — {exp.status}")
        marks += (
            f'<line x1="{x:.1f}" y1="0" x2="{x:.1f}" y2="{plot_h:.1f}" '
            f'stroke="{_ANNOTATION_COLOR}" stroke-width="1.5" stroke-dasharray="3,2" '
            f'class="annotation-line"><title>{title}</title></line>'
        )
    return marks


def _render_changes(
    points: list[Point],
    changes: list[tuple[str, str]],
    x_of: Callable[[int], float],
    plot_h: float,
    width: float,
) -> str:
    """One labelled vertical line per definition change inside the plotted range.

    Unlike an experiment annotation the label is printed, not left to a tooltip: a reader
    who misses it compares two different measurements.
    """
    marks = ""
    for day, label in changes:
        if not points or not (points[0].date <= day <= points[-1].date):
            continue
        x = _annotation_x(points, day, x_of)
        if x is None:
            continue
        left = x > width * 0.6
        text_x, anchor = (x - 4, "end") if left else (x + 4, "start")
        marks += (
            f'<line x1="{x:.1f}" y1="0" x2="{x:.1f}" y2="{plot_h:.1f}" stroke="var(--text-2)" '
            f'stroke-width="1" stroke-dasharray="2,3" class="definition-change">'
            f"<title>{html.escape(f'{day}: {label}')}</title></line>"
            f'<text x="{text_x:.1f}" y="9" text-anchor="{anchor}" font-size="9" '
            f'fill="var(--text-2)">{html.escape(label)}</text>'
        )
    return marks


def _annotation_x(
    points: list[Point], target_date: str, x_of: Callable[[int], float]
) -> float | None:
    """x-coordinate for `target_date` on `points`' scale, or None if unplaceable."""
    for i, p in enumerate(points):
        if p.date == target_date:
            return x_of(i)
    # Interpolate between the bracketing points sharing the same index scale
    # `_svg_line` uses (index-based, not calendar-day-based) -- points are not
    # evenly spaced in time, so an annotation between two plotted dates lands
    # at the midpoint of their index positions, which is close enough for a
    # marker whose job is "roughly here", not exact date arithmetic.
    for i in range(len(points) - 1):
        if points[i].date < target_date < points[i + 1].date:
            return (x_of(i) + x_of(i + 1)) / 2
    return None


# Sparkline geometry: sized to sit inside a table cell without changing row
# height. Kept local rather than reusing `_svg_line`, which renders a full
# `Point` series with axes and is the wrong altitude for a cell.
_SPARK_BAR_W = 6
_SPARK_GAP = 2
_SPARK_H = 18
_SPARK_MAX_BUCKETS = 12


def _period_sparkline(period_counts: dict[str, int]) -> str:
    """Bar sparkline over the last `_SPARK_MAX_BUCKETS` periods of a signature.

    Bars are scaled to the group's own maximum, so the shape shows this
    signature's trend rather than its size relative to other signatures --
    the table's Count column already carries magnitude.
    """
    if not period_counts:
        return '<span style="color:var(--text-3);font-size:11px">—</span>'

    keys = sorted(period_counts)[-_SPARK_MAX_BUCKETS:]
    values = [period_counts[k] for k in keys]
    peak = max(values)
    width = len(keys) * (_SPARK_BAR_W + _SPARK_GAP)

    bars = "".join(
        f'<rect x="{i * (_SPARK_BAR_W + _SPARK_GAP)}" '
        f'y="{_SPARK_H - height}" width="{_SPARK_BAR_W}" height="{height}" '
        f'fill="var(--s1)"><title>{html.escape(key)}: {value}</title></rect>'
        for i, (key, value) in enumerate(zip(keys, values))
        for height in (max(1, round(_SPARK_H * value / peak)) if peak else 1,)
    )
    return (
        f'<svg width="{width}" height="{_SPARK_H}" viewBox="0 0 {width} {_SPARK_H}" '
        f'role="img" aria-label="{len(keys)} periods, peak {peak}">{bars}</svg>'
    )


def _experiment_trend(experiment: Experiment, store: Path | None) -> str:
    """7-day sparkline for an experiment whose ledger metric has store backing.

    Most ledger rows name absence/presence meta-signals that no series can
    chart, so the common case is deliberately
    empty — an unchartable hypothesis renders no trend rather than a
    placeholder line implying data exists.
    """
    if store is None:
        return ""
    for signal in _experiment_signals(experiment):
        metric = LEDGER_METRIC_MAPPING.get(signal)
        if metric:
            return trend_7d(metric, store)
    return ""


# ---------------------------------------------------------------------------
# Split KPI regions — Session Health + Context Health (GUA-137)
# ---------------------------------------------------------------------------


def _dual_chart_svg(
    p50_points: list[Point],
    p90_points: list[Point],
    color1: str,
    color2: str,
    *,
    width: int = 420,
    height: int = 140,
    unit: str = "count",
    threshold: float | None = None,
    threshold_label: str = "",
) -> str:
    """SVG line chart with p50 + p90 dual series and optional threshold line."""
    all_points = p50_points + p90_points
    if not all_points:
        return '<p class="empty">no data</p>'
    pad_left = 48
    pad_bottom = 18
    plot_w = width - pad_left
    plot_h = height - pad_bottom
    values = [p.value for p in all_points]
    lo, hi = min(values), max(values)
    if threshold is not None:
        lo = min(lo, threshold * 0.95)
        hi = max(hi, threshold * 1.05)
    span = (hi - lo) or 1.0

    def _x(i: int, n: int) -> float:
        return pad_left + i * (plot_w / max(n - 1, 1))

    def _y(v: float) -> float:
        return plot_h - ((v - lo) / span) * (plot_h - 20) - 10

    def _polyline(pts: list[Point], color: str, dashed: bool = False) -> str:
        if not pts:
            return ""
        n = len(pts)
        coords = " ".join(f"{_x(i, n):.1f},{_y(p.value):.1f}" for i, p in enumerate(pts))
        dash = ' stroke-dasharray="4,3"' if dashed else ""
        dots = "".join(
            f'<circle cx="{_x(i, n):.1f}" cy="{_y(p.value):.1f}" r="3" '
            f'fill="{color}" opacity="0.7"><title>{html.escape(p.date)}: '
            f"{_fmt_value(p.value, unit)} (n={p.n})</title></circle>"
            for i, p in enumerate(pts)
        )
        return (
            f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round"{dash}/>{dots}'
        )

    # threshold dashed line
    thresh_svg = ""
    if threshold is not None:
        ty = _y(threshold)
        thresh_svg = (
            f'<line x1="{pad_left}" y1="{ty:.1f}" x2="{width}" y2="{ty:.1f}" '
            f'stroke="var(--text-3)" stroke-width="1" stroke-dasharray="6,4" opacity="0.5"/>'
            f'<text x="{width - 2}" y="{ty - 4:.1f}" text-anchor="end" '
            f'class="axis-label" fill="var(--text-3)" opacity="0.7">'
            f"{html.escape(threshold_label or _fmt_value(threshold, unit))}</text>"
        )

    # grid lines (3 horizontal)
    grid = ""
    for i in range(4):
        gv = lo + span * i / 3
        gy = _y(gv)
        grid += f'<line x1="{pad_left}" y1="{gy:.1f}" x2="{width}" y2="{gy:.1f}" stroke="var(--grid)" stroke-width="1"/>'

    # y-axis labels
    y_labels = (
        f'<text x="{pad_left - 4}" y="{_y(hi):.1f}" text-anchor="end" '
        f'dominant-baseline="middle" class="axis-label">{html.escape(_fmt_value(hi, unit))}</text>'
        f'<text x="{pad_left - 4}" y="{_y(lo):.1f}" text-anchor="end" '
        f'dominant-baseline="middle" class="axis-label">{html.escape(_fmt_value(lo, unit))}</text>'
    )

    # x-axis date labels
    ref = p50_points or p90_points
    x_labels = ""
    if len(ref) > 14:
        seen: set[str] = set()
        for i, p in enumerate(ref):
            m = p.date[:7]
            if m not in seen:
                seen.add(m)
                x_labels += (
                    f'<text x="{_x(i, len(ref)):.1f}" y="{height - 2}" text-anchor="middle" '
                    f'class="axis-label">{_MONTH_ABBR[int(p.date[5:7])]}</text>'
                )
    elif ref:
        x_labels = (
            f'<text x="{_x(0, len(ref)):.1f}" y="{height - 2}" text-anchor="start" '
            f'class="axis-label">{html.escape(ref[0].date[5:])}</text>'
            f'<text x="{_x(len(ref) - 1, len(ref)):.1f}" y="{height - 2}" text-anchor="end" '
            f'class="axis-label">{html.escape(ref[-1].date[5:])}</text>'
        )

    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" preserveAspectRatio="none">'
        f"{grid}{thresh_svg}"
        f"{_polyline(p50_points, color1)}"
        f"{_polyline(p90_points, color2, dashed=True)}"
        f"{y_labels}{x_labels}</svg>"
    )


# GUA-151 step: DATA-BLOCK region. The `const DATA` JS block in the dashboard
# powers legacy line charts (context p50/p90, over-150k, session shape,
# compaction, skill usage, sessions/week). Values were frozen 2026-07-28 and
# reported "0% today" while the live figure was 23% over 150k. This renderer
# recomputes the same series from the factstore at render time so every run
# extends the charts rather than replaying the same flat tail.
#
# Unit conventions (must match the JS fmtVal function):
#   context_p50 / context_p90 : stored in k-tokens (value=100 means 100k),
#       because the JS drawLine call uses unit='tokens' and fmtVal interprets
#       values < 1000 as "Nk" — divide raw max_context by 1000.
#   over150k, single_turn, compaction, skills : raw percentage (0–100).
#   turns_p50 : raw integer count.
#   sessions_week : raw integer count per week bucket.
#   compaction and sessions_week have a regime facet (r field).

_DATA_BLOCK_SERIES: list[tuple[str, str, str]] = [
    # (js_key, metric_name, unit_hint)
    ("context_p50", "max_context_p50", "ktokens"),
    ("context_p90", "max_context_p90", "ktokens"),
    ("over150k", "cost_bucket_pct_over150k", "pct"),
    ("turns_p50", "turns_per_session_p50", "count"),
    ("single_turn", "single_turn_pct", "pct"),
    ("skills", "execution_skill_compliance_pct", "pct"),
    ("compaction", "compaction_pct", "faceted"),
    ("sessions_week", "sessions_per_week", "faceted"),
]


def _series_to_js_points(series: Series, unit_hint: str) -> str:
    """Convert a Series to a compact JS array literal matching the DATA format.

    Faceted series (compaction_pct / sessions_per_week) flatten all panels
    into a single list with an `r` field so the JS drawLine / drawBar
    functions receive a single heterogeneous dataset — the same shape the
    hand-written arrays had.  Continuous series omit the `r` field.
    """

    def _fmt(v: float) -> str:
        # Round to at most 2 decimal places; strip trailing zeros.
        return f"{v:.2f}".rstrip("0").rstrip(".")

    points_js: list[str] = []

    if series.faceted:
        for panel in series.panels:
            for p in panel.points:
                v = p.value / 1000 if unit_hint == "ktokens" else p.value
                r_field = f",r:{json.dumps(panel.regime)}" if panel.regime else ""
                points_js.append(f"{{d:{json.dumps(p.date)},v:{_fmt(v)}{r_field}}}")
    else:
        for p in series.points:
            v = p.value / 1000 if unit_hint == "ktokens" else p.value
            points_js.append(f"{{d:{json.dumps(p.date)},v:{_fmt(v)}}}")

    # Compact: one array per line with no trailing whitespace.
    inner = ",".join(points_js)
    return f"[\n    {inner}\n  ]"


def render_data_block_region(store: Path) -> str:
    """DATA-BLOCK region: regenerated `const DATA` for the dashboard charts.

    Replaces the hand-written series frozen at 2026-07-28 with values recomputed
    from the factstore at render time. The output is a complete `const DATA = {
    ... };` block — the marker region wraps only this block, so the surrounding
    `<script>` tags and chart-rendering code are untouched.
    """
    parts: list[str] = []
    for js_key, metric, unit_hint in _DATA_BLOCK_SERIES:
        period = "week" if metric == "sessions_per_week" else "day"
        series = build_series(metric, store, period)
        js_points = _series_to_js_points(series, unit_hint)
        parts.append(f"  {js_key}: {js_points}")

    data_body = "const DATA = {\n" + ",\n".join(parts) + "\n};"
    return "<script>\n// \u2500\u2500\u2500 Data \u2500\u2500\u2500\n" + data_body + "\n</script>"

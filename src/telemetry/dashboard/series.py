"""Session rows to numbers: the sampling fences, the Point/Panel/Series types, per-period metric values and the shared session aggregates."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from telemetry.catalogue import (
    NO_STAGE,
    SKILL_RUNS_SINCE,
    is_guardrail_skill,
    skill_runs,
    stage_of,
)
from telemetry.factstore import (
    read_all,
)
from telemetry.periods import iso_week, period_key

# Telemetry (per-request usage, max_context) begins with the JSONL era. Metrics
# derived from it must not render a single point before this date.
JULY_BOUNDARY = "2026-07-15"


# Population-rate metrics: the sampling frame differs per regime, so these are
# faceted and never drawn as a continuous series.
RATE_METRICS = {"compaction_pct", "sessions_per_week"}

# July-forward only: the underlying columns are null in the note era.
JULY_ONLY_METRICS = {
    "max_context_p50",
    "max_context_p90",
    "pct_over_150k",
    "tool_error_rate",
    "interruptions_p50",
    "turns_per_session_p50",
    "single_turn_pct",
    "execution_skill_compliance_pct",
    "friction_labels_total",
    # Step 4: input tokens — telemetry era only (no pre-July per-request data)
    "input_tokens_p50",
    "input_tokens_sum",
    # Step 6: cost-by-context-bucket — needs max_context per session (July+)
    "cost_bucket_pct_over150k",
    # LIB-57: failure attribution + bash antipatterns — parsed since the JSONL
    # era only, same as tool_error_rate.
    "errors_code_total",
    "errors_env_total",
    "errors_tool_total",
    "errors_unknown_total",
    "bash_antipatterns_p50",
    # GUA-120: context pressure, cost-per-tool, mutation ratio — all read
    # max_context / tool_counts, which are null in the note era.
    "context_pressure_ratio",
    "cost_per_tool",
    "mutation_ratio",
}

# GUA-120: a fence narrower than JULY_ONLY_METRICS. `turns_since_last_compact`
# is non-null only where `compacted=1`, and only in the July era -- 182 of 939
# rows as of 2026-08-15, which is exactly the July+ compacted population, not a
# sample of it. Computing over "the rows that happen to have the column" would
# describe 44% of compaction events and render identically to one that described
# all of them. These metrics are therefore restricted to July+ compacted
# sessions and must render that sub-population, not the whole corpus, as their n.
COMPACT_METRICS = {"compaction_yield"}

# Tool names counted as mutations vs reads for `mutation_ratio`. Bash is
# deliberately absent from both: it is read-or-write depending on the command
# string, which `tool_counts` does not retain, so counting it either way would
# be an attribution guess. The denominator is mutation + read calls, not all
# calls, so excluding Bash removes it from both sides rather than diluting one.
_MUTATION_TOOLS = frozenset({"Edit", "Write", "NotebookEdit", "MultiEdit"})
_READ_TOOLS = frozenset({"Read", "Grep", "Glob", "NotebookRead"})


# Top N tools to trend individually; everything else is aggregated as "other".
# Determined empirically from the tool_counts column; extend as usage evolves.
_TOP_TOOLS_N = 5

# What each regime's corpus actually sampled. Rendered on every rate panel so a
# reader cannot mistake a logging artifact for a workflow change.
SAMPLING_FRAME = {
    "migrated-jsonl": "notes migrated from JSONL - compaction was never recorded, so 0% is structural",
    "note-hook": "notes written only when a session compacted - rate is not a workflow property",
    "telemetry-v1": "all sessions logged (JSONL)",
    "session-hygiene-v1": "all sessions logged (JSONL)",
    "unclassified": "sampling frame unknown - dates outside the regime table",
}

_CONTEXT_LIMIT = 150_000

# GUA-120: the pressure threshold, deliberately below _CONTEXT_LIMIT. 150k is
# where the 5x cost cliff has already been paid; 100k is where the global rule
# (`~/.claude/rules/context-health.md`) says to compact. Measuring approach to
# the cliff is a different question from measuring arrival at it, so this is a
# second metric rather than a re-tuning of pct_over_150k.
_CONTEXT_PRESSURE_FLOOR = 100_000


@dataclass(frozen=True)
class Point:
    """One plotted observation. `n` carries the sample size behind it.

    `date` is always a real ISO date — the first observation in the bucket — so
    `date.fromisoformat` can parse it at every period. `bucket` carries the display key
    (`2026-08-13`, `2026-W33`, `2026-08`), which is not a parseable date above
    daily resolution. Empty `bucket` means the point predates period bucketing.
    """

    date: str
    value: float
    regime: str
    n: int = 1
    bucket: str = ""


@dataclass(frozen=True)
class Panel:
    """A single-regime facet. Never spans a boundary."""

    regime: str
    sampling_frame: str
    points: list[Point]


@dataclass(frozen=True)
class Series:
    """Either a continuous trend (`points`) or faceted panels (`panels`).

    `surface_points` carries per-surface breakdowns for continuous metrics,
    enabling the JS surface toggle. Keys are surface names (e.g. "claude-vscode")
    plus "unknown" for None-surface rows. Empty dict for rate/faceted metrics.
    """

    metric: str
    faceted: bool
    points: list[Point] = field(default_factory=list)
    panels: list[Panel] = field(default_factory=list)
    regime_bands: list[tuple[str, str, str]] = field(default_factory=list)
    july_only: bool = False
    surface_points: dict[str, list[Point]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------


def _work_sessions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Work-sessions only. Meta-sessions depress median size independently of any
    hygiene rule (research Disconfirming section 1) and are never pooled."""
    return [r for r in rows if not r.get("is_meta")]


# Where a metric's definition changed part-way through its series: metric -> (date, label).
# A chart of the metric marks the date (`charts._svg_line(changes=...)`).
DEFINITION_CHANGES: dict[str, tuple[str, str]] = {
    "execution_skill_compliance_pct": (SKILL_RUNS_SINCE, "every skill run counted from here"),
}

GROUP_WORK = "work with edits"
GROUP_NO_EDITS = "no edits"
GROUP_TOOLING = "tooling only"


def session_group(row: dict[str, Any]) -> str:
    """Which of three groups a stored session falls in.

    `is_meta` folds two different sessions into one flag: one that changed no file, and one
    that changed only config (`.claude/`, dotfiles). They are told apart here by whether
    the session made any edit call. Every tile still counts `GROUP_WORK` only; the scope
    line prints all three so the size of what is left out is visible.
    """
    if not row.get("is_meta"):
        return GROUP_WORK
    edits = sum(_tool_counts(row).get(tool, 0) for tool in _MUTATION_TOOLS)
    return GROUP_TOOLING if edits else GROUP_NO_EDITS


def ran_stage_skill(row: dict[str, Any]) -> bool:
    """True when the session ran a skill that belongs to a pipeline stage by name.

    This is the part of the no-edits group that was work: a review, a plan or a research
    pass changes no file. Readable only from `SKILL_RUNS_SINCE`, when model-started runs
    began to be stored.
    """
    return any(stage_of(name) != NO_STAGE for name in skill_runs(row))


def session_groups(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts = {GROUP_WORK: 0, GROUP_NO_EDITS: 0, GROUP_TOOLING: 0}
    for row in rows:
        counts[session_group(row)] += 1
    return counts


# Period bucketing lives in `telemetry/periods.py` (GUA-104b) so `recurrence.py`
# can share it without importing this module. These aliases keep every existing
# call site here unchanged.
_iso_week = iso_week
_period_key = period_key


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return float(values[0])
    ordered = sorted(values)
    idx = min(round((pct / 100) * (len(ordered) - 1)), len(ordered) - 1)
    return float(ordered[idx])


def _group(
    rows: list[dict[str, Any]], key: str = "date", period: str = "day"
) -> dict[str, list[dict[str, Any]]]:
    """Group `rows` by `key`, bucketed at `period`.

    `period="day"` keys on the raw value, preserving every pre-period caller.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(_period_key(str(row[key]), period), []).append(row)
    return out


def _tool_counts(row: dict[str, Any]) -> dict[str, int]:
    """Parsed tool_counts JSON, or {} when absent or malformed."""
    try:
        counts = json.loads(row.get("tool_counts") or "{}")
    except (TypeError, ValueError):
        return {}
    return counts if isinstance(counts, dict) else {}


def _tool_call_total(row: dict[str, Any]) -> int:
    """Total tool invocations in a session, from the stored tool_counts JSON."""
    return sum(int(v) for v in _tool_counts(row).values())


_Bucket = list[dict[str, Any]]
_MetricFn = Callable[[_Bucket], float | None]


def _present(value: Any) -> bool:
    return value is not None


def _percentile_of(column: str, pct: int, keep: Callable[[Any], bool] = _present) -> _MetricFn:
    """Percentile of `column` over the rows whose value passes `keep`; None when no row does."""

    def compute(bucket: _Bucket) -> float | None:
        values = [float(r[column]) for r in bucket if keep(r.get(column))]
        return _percentile(values, pct) if values else None

    return compute


def _share_of(
    column: str, test: Callable[[Any], bool], keep: Callable[[Any], bool] = _present
) -> _MetricFn:
    """Percent of the kept `column` values that pass `test`; None when no row is kept."""

    def compute(bucket: _Bucket) -> float | None:
        values = [r[column] for r in bucket if keep(r.get(column))]
        if not values:
            return None
        return round(100 * sum(1 for v in values if test(v)) / len(values), 2)

    return compute


def _error_total(column: str) -> _MetricFn:
    return lambda bucket: float(sum(int(r.get(column) or 0) for r in bucket))


def _compaction_pct(bucket: _Bucket) -> float | None:
    return round(100 * sum(1 for r in bucket if r.get("compacted")) / len(bucket), 2)


def _cost_units_p50(bucket: _Bucket) -> float | None:
    return _percentile([float(r.get("cost_units") or 0) for r in bucket], 50)


def _tool_error_rate(bucket: _Bucket) -> float | None:
    # Errors per 100 tool calls -- normalised, so a long session is not
    # counted as more friction than a short one doing the same work.
    scored = [r for r in bucket if r.get("tool_error_count") is not None]
    if not scored:
        return None
    calls = sum(_tool_call_total(r) for r in scored)
    if not calls:
        return None
    errors = sum(int(r.get("tool_error_count") or 0) for r in scored)
    return round(100 * errors / calls, 2)


def _execution_skill_compliance_pct(bucket: _Bucket) -> float | None:
    exec_rows = [r for r in bucket if r.get("session_intent") == "execution"]
    if not exec_rows:
        return None
    with_skills = sum(1 for r in exec_rows if any(is_guardrail_skill(n) for n in skill_runs(r)))
    return round(100 * with_skills / len(exec_rows), 2)


def _friction_labels_total(bucket: _Bucket) -> float | None:
    return sum(int(r.get("friction_label_count") or 0) for r in bucket)


def _input_tokens_p50(bucket: _Bucket) -> float | None:
    # Step 4: input-token series
    values = [float(r.get("input_tokens") or 0) for r in bucket]
    return _percentile(values, 50) if values else None


def _input_tokens_sum(bucket: _Bucket) -> float | None:
    return float(sum(r.get("input_tokens") or 0 for r in bucket))


def _cost_bucket_pct_over150k(bucket: _Bucket) -> float | None:
    # Step 6: cost share in >150k context bucket
    scored = [r for r in bucket if r.get("max_context") is not None]
    if not scored:
        return None
    total_cost = sum(float(r.get("cost_units") or 0) for r in scored)
    if not total_cost:
        return None
    over_cost = sum(
        float(r.get("cost_units") or 0)
        for r in scored
        if (r.get("max_context") or 0) >= _CONTEXT_LIMIT
    )
    return round(100 * over_cost / total_cost, 2)


def _cost_per_tool(bucket: _Bucket) -> float | None:
    # GUA-120 Step 2: cost per tool call. Same filtered-bucket shape as
    # tool_error_rate -- sessions with no tool calls are excluded from both the
    # numerator and the denominator rather than counted as zero-cost work.
    scored = [r for r in bucket if _tool_call_total(r) > 0]
    if not scored:
        return None
    calls = sum(_tool_call_total(r) for r in scored)
    if not calls:
        return None
    cost = sum(float(r.get("cost_units") or 0) for r in scored)
    return round(cost / calls, 2)


def _mutation_ratio(bucket: _Bucket) -> float | None:
    # GUA-120 Step 3: mutation vs read. Denominator is mutation + read calls,
    # not all tool calls -- tools that are neither (Task, WebFetch, Bash) would
    # otherwise drag the ratio down as if they were reads.
    mutations = 0
    reads = 0
    for row in bucket:
        counts = _tool_counts(row)
        mutations += sum(int(v) for k, v in counts.items() if k in _MUTATION_TOOLS)
        reads += sum(int(v) for k, v in counts.items() if k in _READ_TOOLS)
    total = mutations + reads
    if not total:
        return None
    return round(100 * mutations / total, 2)


# One entry per metric name. `max_context` percentiles and `pct_over_150k` keep
# rows with a truthy value (0 is dropped with None); the rest keep any non-null.
_METRICS: dict[str, _MetricFn] = {
    "compaction_pct": _compaction_pct,
    "cost_units_p50": _cost_units_p50,
    "max_context_p50": _percentile_of("max_context", 50, keep=bool),
    "max_context_p90": _percentile_of("max_context", 90, keep=bool),
    "pct_over_150k": _share_of("max_context", lambda v: v >= _CONTEXT_LIMIT, keep=bool),
    "tool_error_rate": _tool_error_rate,
    "turns_per_session_p50": _percentile_of("human_turns", 50),
    "single_turn_pct": _share_of("human_turns", lambda v: v <= 1),
    "interruptions_p50": _percentile_of("user_interruptions", 50),
    "execution_skill_compliance_pct": _execution_skill_compliance_pct,
    "friction_labels_total": _friction_labels_total,
    # LIB-57: failure attribution + bash antipatterns, computed at parse time in
    # ingest._to_fact_from_jsonl (ported from the workflow-insights step-9
    # lookup table) since the parser discards raw error text after reducing it
    # to an error_kind count dict.
    "errors_code_total": _error_total("errors_code"),
    "errors_env_total": _error_total("errors_env"),
    "errors_tool_total": _error_total("errors_tool"),
    "errors_unknown_total": _error_total("errors_unknown"),
    "bash_antipatterns_p50": _percentile_of("bash_antipatterns", 50),
    "input_tokens_p50": _input_tokens_p50,
    "input_tokens_sum": _input_tokens_sum,
    "cost_bucket_pct_over150k": _cost_bucket_pct_over150k,
    # GUA-120 Step 1: context pressure. Distinct from pct_over_150k -- that one
    # measures the 5x cost cliff; this measures approach to it, so a session at
    # 120k registers as pressure here and as nothing there.
    "context_pressure_ratio": _share_of("max_context", lambda v: v >= _CONTEXT_PRESSURE_FLOOR),
    "cost_per_tool": _cost_per_tool,
    "mutation_ratio": _mutation_ratio,
    # GUA-120 Step 4: compaction yield. Median, not mean -- the distribution is
    # right-skewed (a few very long post-compact runs), and a mean would report
    # a typical session as longer than any typical session actually is. Rows are
    # already fenced to July+ compacted by COMPACT_METRICS in build_series; the
    # None-guard here covers a bucket that survived the fence with no column.
    "compaction_yield": _percentile_of("turns_since_last_compact", 50),
}


def _metric_value(metric: str, bucket: _Bucket) -> float | None:
    """Compute `metric` over one date-bucket, or None when it does not apply."""
    compute = _METRICS.get(metric)
    if compute is None:
        raise ValueError(f"unknown metric: {metric}")
    return compute(bucket)


# GUA-120: which rows a metric actually computed over. `Point.n` counts bucket
# size, which equals the scored count only when a metric reads a column every
# row has -- so a tile rendering bucket size next to a filtered value overstates
# its population the moment one row is null. Metrics with a narrower frame than
# their bucket register the predicate here; everything else keeps bucket size.
_SCORED_ROW: dict[str, Callable[[dict[str, Any]], bool]] = {
    "context_pressure_ratio": lambda r: r.get("max_context") is not None,
    "cost_per_tool": lambda r: _tool_call_total(r) > 0,
    "mutation_ratio": lambda r: any(
        k in _MUTATION_TOOLS or k in _READ_TOOLS for k in _tool_counts(r)
    ),
    "compaction_yield": lambda r: r.get("turns_since_last_compact") is not None,
}


def _scored_count(metric: str, bucket: list[dict[str, Any]]) -> int:
    """Rows in `bucket` that contributed to `metric`'s value."""
    predicate = _SCORED_ROW.get(metric)
    if predicate is None:
        return len(bucket)
    return sum(1 for r in bucket if predicate(r))


def _regime_bands(points: list[Point]) -> list[tuple[str, str, str]]:
    """(regime, first_date, last_date) spans, for shading behind a trend line."""
    bands: list[tuple[str, str, str]] = []
    for point in points:
        if bands and bands[-1][0] == point.regime:
            regime, start, _ = bands[-1]
            bands[-1] = (regime, start, point.date)
        else:
            bands.append((point.regime, point.date, point.date))
    return bands


def _period_points(rows: list[dict[str, Any]], metric: str, period: str) -> list[Point]:
    """Bucket `rows` at `period` and reduce each bucket to a Point.

    Sub-grouped by regime because a week or month can span a regime boundary —
    only a *day* bucket is single-regime by construction. `date` is the bucket's
    first observation (a real ISO date); `bucket` is the display key.
    """
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = _period_key(str(row["date"]), period)
        grouped.setdefault((key, str(row["regime"])), []).append(row)

    points: list[Point] = []
    for (key, regime), bucket in sorted(grouped.items()):
        value = (
            float(len(bucket)) if metric == "sessions_per_week" else _metric_value(metric, bucket)
        )
        if value is None:
            continue
        points.append(
            Point(
                date=min(str(r["date"]) for r in bucket),
                value=value,
                regime=regime,
                n=_scored_count(metric, bucket),
                bucket=key,
            )
        )
    points.sort(key=lambda p: p.date)
    return points


def build_series(metric: str, store: Path, period: str = "day") -> Series:
    """Build `metric` from the fact table at `period` resolution.

    Rate metrics come back faceted by regime; per-session properties come back as
    one continuous line with regime bands. July-only metrics drop every row
    before the telemetry boundary rather than imputing across it.
    """
    rows = _work_sessions(read_all(store))
    july_only = metric in JULY_ONLY_METRICS or metric in COMPACT_METRICS
    if july_only:
        rows = [r for r in rows if str(r["date"]) >= JULY_BOUNDARY]
    # GUA-120: the narrower fence. Restricting to compacted sessions *before*
    # bucketing is what makes the rendered n the sub-population's n -- filtering
    # inside _metric_value would leave Point.n counting rows the metric did not
    # describe, which is the exact misreading the fence exists to prevent.
    if metric in COMPACT_METRICS:
        rows = [r for r in rows if r.get("compacted")]

    if metric == "sessions_per_week":
        # Counts sessions per bucket; "per_week" is the metric's name, not its
        # resolution — at period="day" it is sessions per day.
        by_regime: dict[str, list[Point]] = {}
        for point in _period_points(rows, metric, "week" if period == "day" else period):
            by_regime.setdefault(point.regime, []).append(point)
        return Series(
            metric=metric,
            faceted=True,
            panels=[
                Panel(regime=regime, sampling_frame=_frame(regime), points=points)
                for regime, points in sorted(by_regime.items())
            ],
        )

    points = _period_points(rows, metric, period)

    if metric in RATE_METRICS:
        by_regime = {}
        for point in points:
            by_regime.setdefault(point.regime, []).append(point)
        return Series(
            metric=metric,
            faceted=True,
            panels=[
                Panel(regime=regime, sampling_frame=_frame(regime), points=pts)
                for regime, pts in sorted(by_regime.items())
            ],
            july_only=july_only,
        )

    # Per-surface breakdown for the JS toggle. "unknown" buckets None-surface rows
    # (pre-July / pre-entrypoint transcripts). Only computed for continuous metrics.
    distinct_surfaces = sorted(
        {str(r.get("surface") or "unknown") for r in rows},
    )
    surface_points: dict[str, list[Point]] = {}
    for surf in distinct_surfaces:
        surf_rows = [r for r in rows if (r.get("surface") or "unknown") == surf]
        s_pts = _period_points(surf_rows, metric, period)
        if s_pts:
            surface_points[surf] = s_pts

    return Series(
        metric=metric,
        faceted=False,
        points=points,
        regime_bands=_regime_bands(points),
        july_only=july_only,
        surface_points=surface_points,
    )


def _frame(regime: str) -> str:
    return SAMPLING_FRAME.get(regime, SAMPLING_FRAME["unclassified"])


def build_tool_trends(store: Path) -> tuple[list[str], dict[str, list[Point]]]:
    """Daily call-count trend for the top N tools plus an 'other' bucket.

    Returns (ordered_tool_names, {tool_name: [Point]}). July-forward only —
    tool_counts is null in the note era. The top-N selection is by total calls
    across the whole window, so the legend is stable over time.
    """
    rows = [r for r in _work_sessions(read_all(store)) if str(r.get("date") or "") >= JULY_BOUNDARY]
    # First pass: total calls per tool across the full window.
    total_by_tool: dict[str, int] = {}
    for row in rows:
        try:
            counts: dict[str, int] = json.loads(row.get("tool_counts") or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        for tool, n in counts.items():
            total_by_tool[tool] = total_by_tool.get(tool, 0) + int(n)
    top_tools = [t for t, _ in sorted(total_by_tool.items(), key=lambda kv: -kv[1])[:_TOP_TOOLS_N]]

    # Second pass: daily buckets per top tool + 'other'.
    daily: dict[str, dict[str, int]] = {}
    for row in rows:
        day = str(row.get("date") or "")
        try:
            counts = json.loads(row.get("tool_counts") or "{}")
        except (TypeError, json.JSONDecodeError):
            counts = {}
        bucket = daily.setdefault(day, dict.fromkeys(top_tools, 0))
        bucket.setdefault("other", 0)
        for tool, n in counts.items():
            if tool in top_tools:
                bucket[tool] += int(n)
            else:
                bucket["other"] += int(n)

    ordered = top_tools + (["other"] if any(d.get("other", 0) for d in daily.values()) else [])
    regime_rows = {str(r["date"]): str(r["regime"]) for r in rows}
    series: dict[str, list[Point]] = {}
    for tool in ordered:
        pts: list[Point] = []
        for day in sorted(daily):
            v = daily[day].get(tool, 0)
            pts.append(Point(date=day, value=float(v), regime=regime_rows.get(day, ""), n=1))
        if pts:
            series[tool] = pts
    return ordered, series


def _subagent_totals(
    store: Path,
    since: str | None = None,
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], dict[str, int]]:
    """Sum the stored per-parent subagent breakdowns into (by_agent, by_model, spawn_counts).

    Work sessions only, matching every other panel. Rows with a NULL column are
    parents that spawned no subagent -- skipped, not counted as zero.
    spawn_counts aggregates agent type counts from parent Agent tool calls.
    Pass `since` (YYYY-MM-DD) to restrict to sessions on/after that date -- used to
    measure unattributed share on a recent window, since pre-CLI-2.1.201 transcripts
    permanently lack attribution and would otherwise dominate an all-time cumulative
    view regardless of how many new named agents ship.
    """
    by_agent: dict[str, dict[str, float]] = {}
    by_model: dict[str, dict[str, float]] = {}
    spawn_counts: dict[str, int] = {}
    for row in _work_sessions(read_all(store)):
        if since and row.get("date", "") < since:
            continue
        raw = row.get("subagent_costs")
        if raw:
            try:
                payload = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                payload = {}
            for group, target in (("by_agent", by_agent), ("by_model", by_model)):
                for name, stats in (payload.get(group) or {}).items():
                    slot = target.setdefault(name, {"cost": 0.0, "output_tokens": 0.0, "n": 0.0})
                    slot["cost"] += stats.get("cost", 0.0)
                    slot["output_tokens"] += stats.get("output_tokens", 0)
                    slot["n"] += stats.get("n", 0)
        raw_spawns = row.get("agent_spawns")
        if raw_spawns:
            try:
                spawns = json.loads(raw_spawns)
            except (TypeError, json.JSONDecodeError):
                spawns = []
            for spawn in spawns:
                agent_type = spawn.get("type", "general-purpose")
                spawn_counts[agent_type] = spawn_counts.get(agent_type, 0) + 1
    return by_agent, by_model, spawn_counts


INSIGHTS_WINDOWS: tuple[tuple[str, str, int | None], ...] = (
    ("7d", "7 days", 7),
    ("30d", "30 days", 30),
    ("90d", "90 days", 90),
    ("all", "All time", None),
)
_INSIGHTS_DEFAULT_WINDOW = "30d"


def _spawn_records(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Parsed agent_spawns for a row, or [] when absent or malformed."""
    raw = row.get("agent_spawns")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []

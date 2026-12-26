"""Session Health tab: the windowed session panel with its visualisations, and the session context tiles."""

from __future__ import annotations

import html
import json
from datetime import date as _date
from datetime import timedelta
from pathlib import Path
from typing import Any

from telemetry.dashboard.charts import (
    trend_7d,
)
from telemetry.dashboard.scope import Column, render_by_repo_card
from telemetry.dashboard.series import (
    _CONTEXT_LIMIT,
    _percentile,
    _spawn_records,
    _work_sessions,
)
from telemetry.dashboard.style import (
    _fmt_duration,
    _fmt_tokens_k,
    _hbar,
    _kpi,
    _short_model,
    _windowed_region,
)
from telemetry.factstore import (
    read_all,
)

_BY_REPO_HEADERS = {
    "user_interruptions": "Interruptions",
    "tool_error_count": "Tool failures",
    "bash_antipatterns": "Bash antipatterns",
}


def _session_health_panel(rows: list[dict[str, Any]], store: Path, cutoff: str | None) -> str:
    """Session Health: how sessions *behaved* — shape, parallelism, duration, friction.

    Deliberately excludes the token/cost/cache grid and the workspace totals,
    both of which moved to `_cost_efficiency_panel`. What stays answers "how did
    the session run", not "what did it cost": context distribution, agent
    concurrency, wall-clock duration, and friction signals.

    `store` and `cutoff` are unused here but required by the `_windowed_region`
    panel signature.
    """
    if not rows:
        return '<p class="empty">No sessions in this window.</p>'

    n = len(rows)
    turns_total = sum(int(r.get("human_turns") or 0) for r in rows)
    turn_vals = [float(r["human_turns"]) for r in rows if r.get("human_turns") is not None]
    single_turn = sum(1 for v in turn_vals if v <= 1)

    # Friction signals — moved here from Context Health (2026-08-19). These are
    # properties of how a session ran, not of how context was managed.
    interruptions = sum(int(r.get("user_interruptions") or 0) for r in rows)
    ba_rows = [r for r in rows if r.get("bash_antipatterns") is not None]
    ba_total = sum(int(r["bash_antipatterns"]) for r in ba_rows)
    err_total = sum(int(r.get("tool_error_count") or 0) for r in rows)

    # Four friction boxes directly under the window toggle (2026-08-19): turns,
    # interruptions, tool failures, bash antipatterns. Sessions moved into the
    # turns subtitle rather than taking a box of its own — it is the denominator
    # the other three are read against, not a friction signal.
    headline = "".join(
        [
            _kpi(
                "Turns / session",
                f"{_percentile(turn_vals, 50):,.0f}" if turn_vals else "—",
                f"{turns_total:,} turns over {n:,} sessions · "
                f"{single_turn * 100 // n if n else 0}% single-turn",
                "accent-blue",
            ),
            _kpi(
                "Interruptions",
                f"{interruptions:,}",
                f"{interruptions / n:.2f} per session" if n else "—",
                "accent-left",
            ),
            _kpi(
                "Tool failures",
                f"{err_total:,}",
                f"{err_total / n:.1f} per session" if n else "—",
                "accent-orange",
            ),
            _kpi(
                "Bash antipatterns",
                f"{ba_total:,}" if ba_rows else "—",
                (
                    f"{ba_total / len(ba_rows):.1f} per session · {len(ba_rows):,} of {n:,} scored"
                    if ba_rows
                    else "column absent in this window"
                ),
                "accent-red",
            ),
        ]
    )

    fence = (
        f'<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        f"Antipattern counts computed over {len(ba_rows):,} of {n:,} sessions that carry the "
        f"column; tool failures and interruptions over all {n:,}.</p>"
    )

    def _median_turns(mine: list[dict[str, Any]]) -> str:
        vals = [float(r["human_turns"]) for r in mine if r.get("human_turns") is not None]
        return f"{_percentile(vals, 50):,.0f}" if vals else "\u2014"

    def _per_session(column: str) -> Column:
        def cell(mine: list[dict[str, Any]]) -> str:
            scored = [r for r in mine if r.get(column) is not None]
            if not scored:
                return "\u2014"
            total = sum(int(r[column]) for r in scored)
            return f"{total:,} ({total / len(scored):.1f} per session)"

        return Column(_BY_REPO_HEADERS[column], cell)

    by_repo = render_by_repo_card(
        rows,
        (
            Column("Turns / session (median)", _median_turns),
            _per_session("user_interruptions"),
            _per_session("tool_error_count"),
            _per_session("bash_antipatterns"),
        ),
        "The four headline figures above, per repo. The charts below cannot be filtered by repo.",
    )

    return (
        f'<div class="ikpi-grid four">{headline}</div>\n'
        f"{fence}{by_repo}"
        '<div style="border-top:1px solid var(--border);margin:28px 0 20px"></div>\n'
        '<h3 style="font-size:15px;font-weight:600;margin-bottom:16px">'
        "Session Profile</h3>\n" + _session_health_viz(rows, n)
    )


def _session_health_viz(rows: list[dict[str, Any]], n: int) -> str:
    """Context dist, session parallelism, response time — gradient viz cards."""
    # Context usage distribution
    # Vertical columns, mirroring Session Duration (2026-08-19): both are
    # bucketed distributions over the same sessions, so they read as one pair
    # only if they share an orientation.
    ctx_buckets = [
        ("<50k", 0, 50_000, "linear-gradient(180deg,#4ade80,#22d3a0)"),
        ("50\u2013100k", 50_000, 100_000, "linear-gradient(180deg,#6ab8f7,#7c6af7)"),
        ("100\u2013150k", 100_000, 150_000, "linear-gradient(180deg,#fbbf24,#f7936a)"),
        (">150k", 150_000, float("inf"), "linear-gradient(180deg,#f76a8a,#f7406a)"),
    ]
    ctx_counts = []
    for label, lo, hi, grad in ctx_buckets:
        cnt = sum(1 for r in rows if lo <= (r.get("max_context") or 0) < hi)
        ctx_counts.append((label, cnt, grad))
    peak_ctx = max((c for _, c, _ in ctx_counts), default=1) or 1
    ctx_bars = "".join(
        f'<div style="flex:1;display:flex;flex-direction:column;align-items:center;gap:3px">'
        f'<div style="font-size:10px;color:var(--text-1);font-weight:600">{cnt}</div>'
        f'<div style="width:100%;height:{max(cnt / peak_ctx * 80, 2):.0f}px;'
        f'border-radius:4px 4px 0 0;background:{grad}"></div>'
        f'<div style="font-size:10px;color:var(--text-3)">{html.escape(lbl)}</div>'
        f'<div style="font-size:10px;color:var(--text-2)">{cnt * 100 // n if n else 0}%</div>'
        f"</div>"
        for lbl, cnt, grad in ctx_counts
    )
    heavy = sum(1 for r in rows if (r.get("max_context") or 0) >= 150_000)
    heavy_pct = heavy * 100 / n if n else 0
    ctx_flag = (
        f'<p class="dist-flag bad" style="margin-top:8px"><b>{heavy_pct:.0f}%</b> of sessions '
        f"exceed 150k \u2014 cost degradation risk</p>"
        if heavy_pct >= 15
        else ""
    )

    # Session parallelism
    solo = sum(1 for r in rows if len(_spawn_records(r)) == 0)
    para_23 = sum(1 for r in rows if 1 <= len(_spawn_records(r)) <= 3)
    para_4p = sum(1 for r in rows if len(_spawn_records(r)) >= 4)
    pt = solo + para_23 + para_4p or 1
    para_bar = (
        f'<div class="mix-bar">'
        f'<div class="mix-seg" style="flex:{solo};background:#4ade80">{solo * 100 // pt}%</div>'
        f'<div class="mix-seg" style="flex:{para_23};background:#7c6af7">{para_23 * 100 // pt}%</div>'
        f'<div class="mix-seg" style="flex:{para_4p};background:#f76a8a">{para_4p * 100 // pt}%</div>'
        f"</div>"
        f'<div style="display:flex;gap:14px;margin-top:8px;font-size:11px;color:var(--text-2)">'
        f'<span style="display:flex;align-items:center;gap:4px">'
        f'<span style="width:8px;height:8px;border-radius:50%;background:#4ade80"></span>'
        f"Solo {solo * 100 // pt}%</span>"
        f'<span style="display:flex;align-items:center;gap:4px">'
        f'<span style="width:8px;height:8px;border-radius:50%;background:#7c6af7"></span>'
        f"2\u20133 {para_23 * 100 // pt}%</span>"
        f'<span style="display:flex;align-items:center;gap:4px">'
        f'<span style="width:8px;height:8px;border-radius:50%;background:#f76a8a"></span>'
        f"4+ {para_4p * 100 // pt}%</span></div>"
    )

    # Response time distribution
    dur_buckets = [
        ("<1m", 0, 1, "linear-gradient(180deg,#4ade80,#22d3a0)"),
        ("1\u20133m", 1, 3, "linear-gradient(180deg,#6ab8f7,#56cfb2)"),
        ("3\u201310m", 3, 10, "linear-gradient(180deg,#7c6af7,#6ab8f7)"),
        ("10\u201330m", 10, 30, "linear-gradient(180deg,#fbbf24,#f7936a)"),
        ("30m+", 30, float("inf"), "linear-gradient(180deg,#f76a8a,#c04080)"),
    ]
    # Active time (#212): the sum of gaps between records, each capped at 30 minutes, so a
    # session left open overnight is not read as a long one. Wall clock stays beside it.
    dur_rows = [r for r in rows if r.get("active_min") is not None]
    dur_counts = []
    for label, lo, hi, grad in dur_buckets:
        cnt = sum(1 for r in dur_rows if lo <= float(r["active_min"]) < hi)
        dur_counts.append((label, cnt, grad))
    dur_peak = max((c for _, c, _ in dur_counts), default=1) or 1
    dur_vals = [float(r["active_min"]) for r in dur_rows]
    med_dur = _percentile(dur_vals, 50) if dur_vals else 0.0
    avg_dur = sum(dur_vals) / len(dur_vals) if dur_vals else 0.0
    wall_vals = [float(r["duration_min"]) for r in rows if r.get("duration_min") is not None]
    med_wall = _percentile(wall_vals, 50) if wall_vals else 0.0
    rt_bars = "".join(
        f'<div style="flex:1;display:flex;flex-direction:column;align-items:center;gap:3px">'
        f'<div style="font-size:10px;color:var(--text-1);font-weight:600">{cnt}</div>'
        f'<div style="width:100%;height:{max(cnt / dur_peak * 80, 2):.0f}px;'
        f'border-radius:4px 4px 0 0;background:{grad}"></div>'
        f'<div style="font-size:10px;color:var(--text-3)">{html.escape(lbl)}</div></div>'
        for lbl, cnt, grad in dur_counts
    )

    # Main-loop model mix — the fourth quadrant. Source is sessions.models, which
    # is populated on every row, so it needs no window fence. Turns, not cost:
    # subagent spend is a different unit and lives on Context Health.
    palette = ("var(--ac-violet)", "var(--ac-teal)", "var(--ac-orange)", "var(--s2)", "var(--s5)")
    models: dict[str, int] = {}
    for r in rows:
        try:
            for model, turns in json.loads(r.get("models") or "{}").items():
                models[model] = models.get(model, 0) + int(turns)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
    model_turns = sum(models.values())
    top_models = sorted(models.items(), key=lambda kv: -kv[1])[:5]
    model_bars = (
        "".join(
            _hbar(
                _short_model(name),
                f"{cnt / model_turns * 100:.0f}%",
                cnt / top_models[0][1] * 100,
                palette[i % len(palette)],
            )
            for i, (name, cnt) in enumerate(top_models)
        )
        if model_turns
        else '<p class="empty">No model data in this window.</p>'
    )

    return (
        '<div style="display:grid;grid-template-columns:repeat(2,1fr);gap:16px">'
        '<div class="card">'
        '<div class="card-title">Context Window</div>'
        f'<p class="card-note">{n:,} sessions by peak context.</p>'
        f'<div style="display:flex;gap:6px;align-items:flex-end;height:90px;margin-top:12px">'
        f"{ctx_bars}</div>{ctx_flag}</div>"
        '<div class="card">'
        '<div class="card-title">Session Parallelism</div>'
        f'<p class="card-note">{n:,} sessions \u2014 agent concurrency.</p>'
        f'<div style="margin-top:12px">{para_bar}</div></div>'
        '<div class="card">'
        '<div class="card-title">Session Duration</div>'
        f'<p class="card-note">Active time, {len(dur_rows):,} sessions (gaps over 30 min '
        f"left out). Median {_fmt_duration(med_dur)}, avg {_fmt_duration(avg_dur)}. "
        f"Wall clock median {_fmt_duration(med_wall)} over {len(wall_vals):,}.</p>"
        f'<div style="display:flex;gap:6px;align-items:flex-end;height:90px;margin-top:12px">'
        f"{rt_bars}</div></div>"
        '<div class="card">'
        '<div class="card-title">Model Usage</div>'
        f'<p class="card-note">Assistant turns by model. Policy: opus-5 is the session '
        f"default; fable is verdict-only.</p>"
        f'<div class="hbars model-usage" style="margin-top:12px">{model_bars}</div>'
        f'<p class="dist-note">{model_turns:,} turns · {len(models)} models</p></div>'
        "</div>"
    )


def render_session_health_region(store: Path) -> str:
    """Windowed Session Health region: session shape, parallelism, duration, friction."""
    return _windowed_region(store, _session_health_panel)


def render_session_context_region(store: Path) -> str:
    """SESSION-CONTEXT region: live peak-context and over-150k tiles.

    Replaces the hand-set "0% today / 117k p90" tiles that reported success
    while the live 7-day figure was 23% over 150k (the pre-existing Tier 1
    case). Windowed to the 7 days ending at the newest observation, same
    anchoring as `_window_cutoff` — wall-clock anchoring would empty the
    window whenever the batch job has not run yet.
    """
    rows = _work_sessions(read_all(store))
    if not rows:
        return '<p class="empty">No session data yet.</p>'

    newest = max(str(r["date"]) for r in rows)
    cutoff = (_date.fromisoformat(newest) - timedelta(days=7)).isoformat()
    window = [r for r in rows if str(r["date"]) >= cutoff]
    scored = [float(r["max_context"]) for r in window if r.get("max_context")]

    if not scored:
        return (
            '<div class="card"><div class="card-title">Peak context per session</div>'
            f'<p class="card-note">No max_context observations in the 7 days ending '
            f"{html.escape(newest)}.</p></div>"
        )

    p50 = _percentile(scored, 50)
    p90 = _percentile(scored, 90)
    over_pct = 100 * sum(1 for v in scored if v >= _CONTEXT_LIMIT) / len(scored)
    over_color = "var(--good)" if over_pct < 30 else "var(--bad)"
    fence = (
        f"Computed from {len(scored)} of {len(window)} sessions carrying "
        f"<code>max_context</code>, 7 days ending {html.escape(newest)}."
    )

    return (
        '<div class="card-row">'
        '<div class="card" style="flex:1">'
        '<div class="card-title">Peak context per session (7-day window)</div>'
        '<p class="card-note"><span class="direction good">&darr; Lower is better.</span> '
        "Staying below 150k avoids the 5&times; cost cliff.</p>"
        '<div class="stat-row">'
        f'<div class="stat"><span class="value" style="color:var(--s1)">{_fmt_tokens_k(p50)}</span>'
        '<span class="label">p50 (7d)</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--s2)">{_fmt_tokens_k(p90)}</span>'
        '<span class="label">p90 (7d)</span></div>'
        "</div>"
        f'<div class="trend-cell">{trend_7d("max_context_p50", store, unit="tokens")}</div>'
        f'<p style="font-size:11px;color:var(--text-3);margin-top:8px">{fence}</p>'
        "</div>"
        '<div class="card" style="flex:1">'
        '<div class="card-title">% sessions over 150k (7-day window)</div>'
        '<p class="card-note"><span class="direction good">&darr; Lower is better.</span> '
        "Target &lt;30%.</p>"
        '<div class="stat-row">'
        f'<div class="stat"><span class="value" style="color:{over_color}">{over_pct:.0f}%</span>'
        '<span class="label">over 150k (7d)</span></div>'
        "</div>"
        f'<div class="trend-cell">{trend_7d("pct_over_150k", store, unit="%")}</div>'
        f'<p style="font-size:11px;color:var(--text-3);margin-top:8px">{fence}</p>'
        "</div>"
        "</div>"
    )

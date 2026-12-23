"""Overview tab: input tokens, the token grid, the insights KPI panel, context orchestration and subagent windows."""

from __future__ import annotations

import html
from datetime import date as _date
from datetime import timedelta
from pathlib import Path
from typing import Any

from telemetry.dashboard.charts import (
    _sparkline_svg,
    _svg_line,
)
from telemetry.dashboard.inject import (
    INPUT_TOKENS_CARD_END,
    INPUT_TOKENS_CARD_START,
    _patch_marker_region,
)
from telemetry.dashboard.series import (
    _INSIGHTS_DEFAULT_WINDOW,
    INSIGHTS_WINDOWS,
    Point,
    _percentile,
    _spawn_records,
    _subagent_totals,
    _work_sessions,
    build_series,
)
from telemetry.dashboard.style import (
    _bucket_bars,
    _fmt_duration,
    _fmt_value,
    _hbar,
    _kpi,
)
from telemetry.factstore import (
    SUBAGENT_ATTRIBUTION_CLI,
    UNATTRIBUTED_AGENT,
    read_all,
)


def _share_rows(totals: dict[str, dict[str, float]], label: str) -> str:
    """A cost-ranked breakdown table. Share is of subagent spend, not session spend."""
    if not totals:
        return '<p class="empty">no data</p>'
    grand = sum(s["cost"] for s in totals.values()) or 1.0
    rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{stats['cost']:,.0f}</td>"
        f"<td>{stats['cost'] / grand * 100:.0f}%</td>"
        f"<td>{stats['output_tokens']:,.0f}</td><td>{stats['n']:.0f}</td></tr>"
        for name, stats in sorted(totals.items(), key=lambda kv: -kv[1]["cost"])
    )
    return (
        f"<table><thead><tr><th>{html.escape(label)}</th><th>cost units</th>"
        f"<th>share</th><th>output tokens</th><th>transcripts</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


# GUA-137: rolling windows for the subagent attribution card. Each window is
# computed server-side and all four are emitted; the toggle only changes which
# is visible, so switching never re-reads the store.
SUBAGENT_WINDOWS: list[tuple[str, str, int | None]] = [
    ("7d", "7 days", 7),
    ("30d", "30 days", 30),
    ("6mo", "6 months", 182),
    ("1y", "1 year", 365),
    ("all", "All time", None),
]


def _window_cutoff(store: Path, days: int | None) -> str | None:
    """ISO cutoff `days` back from the newest row, or None for all-time.

    Anchored to the newest observation rather than today: the store is refreshed
    by a batch job, so anchoring to wall-clock would silently empty the 7-day
    window whenever the job has not run yet.
    """
    if days is None:
        return None
    rows = _work_sessions(read_all(store))
    newest = max((str(r["date"]) for r in rows), default="")
    if not newest:
        return None
    return (_date.fromisoformat(newest) - timedelta(days=days)).isoformat()


def render_subagent_windows_card(store: Path) -> str:
    """Subagent attribution with a rolling-window toggle (7d/30d/6mo/1y/all).

    Replaces the hardcoded "84% unattributed" prose: the share is computed per
    window, so the number cannot go stale, and a reader can see whether recent
    work is better attributed than the all-time figure suggests.
    """
    panels, buttons = [], []
    for i, (key, label, days) in enumerate(SUBAGENT_WINDOWS):
        cutoff = _window_cutoff(store, days)
        by_agent, by_model, spawn_counts = _subagent_totals(store, since=cutoff)
        grand = sum(s["cost"] for s in by_agent.values())
        unattr = by_agent.get(UNATTRIBUTED_AGENT, {}).get("cost", 0.0)
        active = " active" if i == 0 else ""
        hidden = "" if i == 0 else ' style="display:none"'

        if not grand:
            body = (
                '<p class="empty">No subagent spend recorded in this window.</p>'
                if cutoff
                else '<p class="empty">No subagent spend recorded.</p>'
            )
        else:
            pct = unattr / grand * 100
            tone = "bad" if pct >= 60 else ("warn" if pct >= 25 else "good")
            body = (
                f'<div class="stat-row">'
                f'<div class="stat"><span class="value">{grand / 1_000_000:,.1f}M</span>'
                f'<span class="label">subagent cost</span></div>'
                f'<div class="stat"><span class="value" style="color:var(--{tone})">'
                f"{pct:.0f}%</span>"
                f'<span class="label">unattributed</span></div>'
                f'<div class="stat"><span class="value">{sum(spawn_counts.values()):,}</span>'
                f'<span class="label">agents spawned</span></div></div>'
                f'<div class="overflow-x">{_share_rows(by_agent, "agent")}</div>'
                f'<div class="overflow-x">{_share_rows(by_model, "model")}</div>'
            )

        panels.append(f'<div class="win-panel" data-win="{key}"{hidden}>{body}</div>')
        buttons.append(
            f'<button type="button" class="win-btn{active}" data-win="{key}">{label}</button>'
        )

    return (
        '<div class="card">\n'
        '      <div class="card-title">Subagent attribution</div>\n'
        '      <p class="card-note">Cost of subagent transcripts, charged to the parent '
        "session that spawned them. Only CLI "
        f"{SUBAGENT_ATTRIBUTION_CLI}+ transcripts carry an agent name, so "
        "<em>unattributed</em> is a coverage measure, not an agent.</p>\n"
        f'      <div class="win-toggle" role="group" aria-label="Time window">'
        f"{''.join(buttons)}</div>\n"
        f"      {''.join(panels)}\n"
        "    </div>"
    )


def render_input_tokens_card(store: Path) -> str:
    """Render the input-tokens card for the canonical guacamayo dashboard.

    Two metrics: p50 per-session and daily total. Shows how much context is
    being carried in and how that tracks with cost. July-forward only.
    """
    series_p50 = build_series("input_tokens_p50", store)
    series_sum = build_series("input_tokens_sum", store)
    if not series_p50.points and not series_sum.points:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Input tokens</div>\n'
            '      <p class="card-note">No data yet. July-forward only.</p>\n'
            "    </div>"
        )
    latest_p50 = series_p50.points[-1].value if series_p50.points else 0
    latest_sum = series_sum.points[-1].value if series_sum.points else 0
    svg_p50 = _svg_line(series_p50.points, "var(--s1)", unit="tokens") if series_p50.points else ""
    svg_sum = _svg_line(series_sum.points, "var(--s2)", unit="tokens") if series_sum.points else ""
    return (
        '<div class="card">\n'
        '      <div class="card-title">Input tokens</div>\n'
        '      <p class="card-note">How much context is carried into each session. '
        "p50 = median per session; daily total tracks with daily cost. "
        '<span class="direction good">&darr; Lower input volume = cheaper sessions.</span></p>\n'
        '      <div class="card-row">\n'
        '        <div class="card">\n'
        '          <div class="card-title">Input tokens per session (p50)</div>\n'
        '          <div class="stat-row">'
        f'<div class="stat"><span class="value">{_fmt_value(latest_p50, "tokens")}</span>'
        '<span class="label">p50 today</span></div></div>\n'
        f"          {svg_p50}\n"
        "        </div>\n"
        '        <div class="card">\n'
        '          <div class="card-title">Input tokens total (daily)</div>\n'
        '          <div class="stat-row">'
        f'<div class="stat"><span class="value">{_fmt_value(latest_sum, "tokens")}</span>'
        '<span class="label">today</span></div></div>\n'
        f"          {svg_sum}\n"
        "        </div>\n"
        "      </div>\n"
        "    </div>"
    )


def patch_input_tokens_card(dashboard: Path, store: Path) -> bool:
    """Regenerate the input-tokens card between INPUT-TOKENS markers, in place."""
    return _patch_marker_region(
        dashboard, INPUT_TOKENS_CARD_START, INPUT_TOKENS_CARD_END, render_input_tokens_card(store)
    )


# ---------------------------------------------------------------------------
# Context & orchestration visuals (GUA-137)
# ---------------------------------------------------------------------------
#
# Rebuilt natively from the fact store rather than lifted from an insights
# report. The July-era reports carried these three panels; the current
# LLM-authored report contract dropped them, so embedding an old report would
# freeze them at July numbers. Computed here, they refresh on every --facts run.

_CONTEXT_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("<50k", 0, 50_000),
    ("50–100k", 50_000, 100_000),
    ("100–150k", 100_000, 150_000),
    (">150k (heavy)", 150_000, float("inf")),
)

_DURATION_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("<5 min", 0, 5),
    ("5–15 min", 5, 15),
    ("15–45 min", 15, 45),
    ("45–90 min", 45, 90),
    ("90+ min", 90, float("inf")),
)


def render_context_orchestration_card(store: Path) -> str:
    """Context-window distribution, cache performance, and subagent orchestration."""
    rows = _work_sessions(read_all(store))

    ctx_bars, ctx_n = _bucket_bars(rows, "max_context", _CONTEXT_BUCKETS, highlight_last=True)
    dur_bars, dur_n = _bucket_bars(rows, "duration_min", _DURATION_BUCKETS)

    # Cache efficiency: reads as a share of all input the model saw.
    reads = sum(float(r.get("cache_read_tokens") or 0) for r in rows)
    writes = sum(float(r.get("cache_write_tokens") or 0) for r in rows)
    fresh = sum(float(r.get("input_tokens") or 0) for r in rows)
    total_in = reads + writes + fresh
    hit = reads / total_in * 100 if total_in else 0.0

    # Subagent orchestration, all-time. The windowed view lives in its own card;
    # this is the shape of parallel work, not its cost trend.
    by_agent, _by_model, spawns = _subagent_totals(store)
    sub_cost = sum(s["cost"] for s in by_agent.values())
    all_cost = sum(float(r.get("cost_units") or 0) for r in rows) or 1.0
    n_transcripts = sum(int(s["n"]) for s in by_agent.values())
    heavy = sum(1 for r in rows if (r.get("max_context") or 0) > 150_000)

    return (
        '<div class="card">\n'
        '      <div class="card-title">Context window &amp; cache</div>\n'
        f'      <p class="card-note">Peak context per session. Above 150k the overflow cannot be '
        f"cached, so each turn costs ~5&times; more. Computed over {ctx_n:,} sessions carrying a "
        f"context reading.</p>\n"
        f'      <div class="dist">{ctx_bars}</div>\n'
        f'      <div class="stat-row" style="margin-top:14px">'
        f'<div class="stat"><span class="value">{hit:.0f}%</span>'
        f'<span class="label">cache hit rate</span></div>'
        f'<div class="stat"><span class="value">{reads / 1e9:,.1f}B</span>'
        f'<span class="label">tokens read from cache</span></div>'
        f'<div class="stat"><span class="value">{heavy:,}</span>'
        f'<span class="label">sessions over 150k</span></div></div>\n'
        "    </div>\n"
        '    <div class="card">\n'
        '      <div class="card-title">Parallelism &amp; subagent orchestration</div>\n'
        '      <p class="card-note">How much work runs in spawned agents rather than the main '
        "loop, and how long sessions run.</p>\n"
        f'      <div class="stat-row">'
        f'<div class="stat"><span class="value">{n_transcripts:,}</span>'
        f'<span class="label">subagent transcripts</span></div>'
        f'<div class="stat"><span class="value">{sub_cost / all_cost * 100:.0f}%</span>'
        f'<span class="label">share of usage</span></div>'
        f'<div class="stat"><span class="value">{sum(spawns.values()):,}</span>'
        f'<span class="label">agents spawned</span></div></div>\n'
        f'      <p class="card-note" style="margin-top:14px">Session duration '
        f"({dur_n:,} sessions timed)</p>\n"
        f'      <div class="dist">{dur_bars}</div>\n'
        "    </div>"
    )


# ---------------------------------------------------------------------------
# Insights KPI panel (GUA-137) — the dashboards/insights-report.html shape
# ---------------------------------------------------------------------------
#
# A different pipeline from librarian's LLM-authored narrative report. That one
# is retrospective prose and belongs on Retro; this is a metrics read: KPIs,
# context/cache distribution, parallelism, response time. Rebuilt from the fact
# store so it refreshes on every --facts run rather than freezing at a snapshot.

_RESPONSE_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("<1 min", 0, 1),
    ("1–3 min", 1, 3),
    ("3–10 min", 3, 10),
    ("10–30 min", 10, 30),
    ("30+ min", 30, float("inf")),
)


# Cache reads bill at roughly a tenth of fresh input; the saving is that 90%
# discount applied to the share of input that was served from cache.
_CACHE_READ_DISCOUNT = 0.9

_SPAWN_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("solo", 0, 1),
    ("1 agent", 1, 2),
    ("2–3 agents", 2, 4),
    ("4+ agents", 4, float("inf")),
)


def _insights_panel(rows: list[dict[str, Any]], store: Path, cutoff: str | None) -> str:
    """One window's worth of the insights read."""
    if not rows:
        return '<p class="empty">No sessions in this window.</p>'

    n = len(rows)
    total_cost = sum(float(r.get("cost_units") or 0) for r in rows)
    dates = {str(r["date"]) for r in rows}
    turns_total = sum(int(r.get("human_turns") or 0) for r in rows)

    durations = [float(r["duration_min"]) for r in rows if r.get("duration_min") is not None]
    med_dur = _percentile(durations, 50) if durations else 0.0
    avg_dur = sum(durations) / len(durations) if durations else 0.0

    reads = sum(float(r.get("cache_read_tokens") or 0) for r in rows)
    writes = sum(float(r.get("cache_write_tokens") or 0) for r in rows)
    fresh = sum(float(r.get("input_tokens") or 0) for r in rows)
    total_in = reads + writes + fresh
    hit = reads / total_in * 100 if total_in else 0.0
    saved = (reads * _CACHE_READ_DISCOUNT) / total_in * 100 if total_in else 0.0

    compacted = sum(1 for r in rows if r.get("compacted"))
    compact_pct = compacted / n * 100 if n else 0.0

    by_agent, _bm, spawns = _subagent_totals(store, since=cutoff)
    sub_n = sum(int(s["n"]) for s in by_agent.values())
    sub_cost = sum(s["cost"] for s in by_agent.values())
    sub_share = sub_cost / total_cost * 100 if total_cost else 0.0
    heavy = sum(1 for r in rows if (r.get("max_context") or 0) > 150_000)
    heavy_cost = sum(
        float(r.get("cost_units") or 0) for r in rows if (r.get("max_context") or 0) > 150_000
    )
    heavy_share = heavy_cost / total_cost * 100 if total_cost else 0.0

    ba_rows = [r for r in rows if r.get("bash_antipatterns") is not None]
    ba_total = sum(int(r["bash_antipatterns"]) for r in ba_rows)
    ba_avg = ba_total / len(ba_rows) if ba_rows else 0.0
    interruptions = sum(int(r.get("user_interruptions") or 0) for r in rows)
    hook_blocks = sum(int(r.get("hook_blocks") or 0) for r in rows)

    # --- headline row: cost and efficiency levers ---------------------------
    headline = "".join(
        [
            _kpi(
                "Total cost units", f"{total_cost / 1e9:,.2f}B", "usage_cost_units", "accent-left"
            ),
            _kpi("Sessions", f"{n:,}", f"{len(dates)} active days", "accent-teal"),
            _kpi(
                "Turns / day",
                f"{turns_total / len(dates):,.0f}" if dates else "—",
                f"{turns_total:,} total",
                "accent-blue",
            ),
            _kpi(
                "Compact rate",
                f"{compact_pct:.0f}%",
                f"{compacted:,} of {n:,} sessions",
                "accent-green",
                "&#10003; Active context management"
                if compact_pct >= 40
                else "&#9888; Low — context runs long",
                "good" if compact_pct >= 40 else "warn",
            ),
        ]
    )

    # --- context + cache ----------------------------------------------------
    ctx_bars, ctx_n = _bucket_bars(rows, "max_context", _CONTEXT_BUCKETS, highlight_last=True)
    heavy_pct = heavy / ctx_n * 100 if ctx_n else 0.0
    ctx_flag = (
        f'<p class="dist-flag bad"><b>{heavy_pct:.0f}%</b> of sessions exceed 150k context '
        f"— high risk of cost degradation</p>"
        if heavy_pct >= 10
        else ""
    )

    # --- subagent concurrency + activity + attribution ----------------------
    spawn_counts = [float(len(_spawn_records(r))) for r in rows]
    conc_bars, _conc_n = _bucket_bars(
        [{"spawns": c} for c in spawn_counts], "spawns", _SPAWN_BUCKETS
    )
    type_counts: dict[str, int] = {}
    for r in rows:
        for rec in _spawn_records(r):
            key = str(rec.get("type") or "unknown")
            type_counts[key] = type_counts.get(key, 0) + 1

    palette = [
        "var(--ac-violet)",
        "var(--ac-teal)",
        "var(--ac-blue)",
        "var(--ac-orange)",
        "var(--ac-rose)",
        "var(--ac-green)",
    ]
    type_total = sum(type_counts.values()) or 1
    type_bars = (
        "".join(
            _hbar(
                name,
                f"{cnt / type_total * 100:.0f}%",
                cnt / max(type_counts.values()) * 100,
                palette[i % len(palette)],
            )
            for i, (name, cnt) in enumerate(sorted(type_counts.items(), key=lambda kv: -kv[1])[:6])
        )
        or '<p class="empty">No agent spawns recorded in this window.</p>'
    )

    attr_bars = ""
    if by_agent:
        top = sorted(by_agent.items(), key=lambda kv: -kv[1]["cost"])[:6]
        peak = top[0][1]["cost"] or 1
        attr_bars = "".join(
            _hbar(
                name,
                f"{st['cost'] / sub_cost * 100:.0f}%" if sub_cost else "0%",
                st["cost"] / peak * 100,
                palette[i % len(palette)],
            )
            for i, (name, st) in enumerate(top)
        )

    out_tokens = [float(r["output_tokens"]) for r in rows if r.get("output_tokens")]
    o50 = _percentile(out_tokens, 50) if out_tokens else 0.0
    o75 = _percentile(out_tokens, 75) if out_tokens else 0.0
    o90 = _percentile(out_tokens, 90) if out_tokens else 0.0
    dur_bars, dur_n = _bucket_bars(rows, "duration_min", _RESPONSE_BUCKETS)

    # --- secondary row: quality signals, below the graphs -------------------
    secondary = "".join(
        [
            _kpi(
                "Bash antipatterns",
                f"{ba_total:,}",
                f"{ba_avg:.1f} per session avg",
                "accent-orange",
                "&#9888; High — needs attention" if ba_avg > 10 else "&#10003; Within range",
                "bad" if ba_avg > 10 else "good",
            ),
            _kpi(
                "Interruptions", f"{interruptions:,}", f"Hook blocks: {hook_blocks:,}", "accent-red"
            ),
            _kpi(
                "Median session",
                _fmt_duration(med_dur),
                f"avg {_fmt_duration(avg_dur)}",
                "accent-blue",
            ),
            _kpi(
                "Subagent sessions",
                f"{sub_n:,}",
                f"{sub_share:.0f}% of usage · {heavy} heavy",
                "accent-left",
                f"&#9889; {heavy_share:.0f}% usage in heavy sessions",
                "warn" if heavy_share > 40 else "",
            ),
        ]
    )

    return (
        f'<div class="ikpi-grid four">{headline}</div>\n'
        '<div class="card-row">'
        '<div class="card" style="flex:1">'
        '<div class="card-title">Context usage distribution</div>'
        f'<p class="card-note">Peak context per session, over {ctx_n:,} sessions carrying a '
        f"reading. Above 150k the overflow cannot be cached.</p>"
        f'<div class="dist">{ctx_bars}</div>{ctx_flag}</div>'
        '<div class="card" style="flex:1">'
        '<div class="card-title">Cache efficiency</div>'
        f'<div class="mini-stats">'
        f'<div><b style="color:var(--good)">{hit:.0f}%</b><span>Hit rate</span></div>'
        f'<div><b style="color:var(--ac-teal)">{saved:.0f}%</b><span>Cost saved</span></div>'
        f'<div><b style="color:var(--ac-blue)">{reads / 1e9:,.2f}B</b><span>Cache read</span></div>'
        f'<div><b style="color:var(--ac-violet)">{writes / 1e6:,.0f}M</b>'
        f"<span>Cache write</span></div></div>"
        f'<div class="meter"><div class="meter-head"><span>Cache hit rate</span>'
        f'<span class="meter-pct">{hit:.0f}%</span></div><div class="meter-track">'
        f'<div class="meter-fill" style="width:{hit:.1f}%;background:var(--good)"></div></div></div>'
        f'<div class="meter"><div class="meter-head"><span>Cost savings vs uncached</span>'
        f'<span class="meter-pct">{saved:.0f}%</span></div><div class="meter-track">'
        f'<div class="meter-fill" style="width:{saved:.1f}%;background:var(--ac-teal)">'
        f"</div></div></div>"
        f'<p class="dist-note">{reads / max(writes, 1):.1f}&times; more cache reads than writes — '
        f"prefix caching is working across sessions.</p></div></div>\n"
        '<div class="card-row">'
        '<div class="card" style="flex:1">'
        '<div class="card-title">Subagent concurrency</div>'
        '<p class="card-note">Agents spawned per session. Session <em>overlap</em> needs '
        "start/end timestamps the fact store does not capture — this is agents-per-session, "
        "not concurrent sessions.</p>"
        f'<div class="dist">{conc_bars}</div></div>'
        '<div class="card" style="flex:1">'
        '<div class="card-title">Subagent activity</div>'
        f'<div class="mini-stats">'
        f"<div><b>{sub_n:,}</b><span>Transcripts</span></div>"
        f'<div><b style="color:var(--ac-teal)">{sub_share:.0f}%</b><span>Share of usage</span></div>'
        f'<div><b style="color:var(--ac-orange)">{heavy}</b><span>Heavy sessions</span></div>'
        f'<div><b style="color:var(--ac-rose)">{heavy_share:.0f}%</b>'
        f"<span>Heavy usage</span></div></div>"
        f'<p class="card-note" style="margin-top:8px">Agents by type</p>'
        f'<div class="hbars">{type_bars}</div></div></div>\n'
        '<div class="card-row">'
        '<div class="card" style="flex:1">'
        '<div class="card-title">Subagent attribution</div>'
        '<p class="card-note">Share of subagent spend by agent type. <em>unattributed</em> is a '
        "coverage gap, not an agent.</p>"
        f'<div class="hbars">{attr_bars or "<p class='empty'>No subagent spend.</p>"}</div>'
        f'<p class="dist-note">{sub_n:,} transcripts · {sum(spawns.values()):,} agents spawned · '
        f"{sub_share:.0f}% of all usage</p></div>"
        '<div class="card" style="flex:1">'
        '<div class="card-title">Output tokens per session</div>'
        '<p class="card-note">Output bills ~5&times; input — the primary cost lever.</p>'
        f'<div class="mini-stats">'
        f"<div><b>{o50 / 1000:,.0f}k</b><span>Median</span></div>"
        f'<div><b style="color:var(--ac-blue)">{o75 / 1000:,.0f}k</b><span>p75</span></div>'
        f'<div><b style="color:var(--ac-orange)">{o90 / 1000:,.0f}k</b><span>p90</span></div>'
        f"</div></div></div>\n"
        '<div class="card">'
        '<div class="card-title">Session duration</div>'
        f'<p class="card-note">Wall-clock per session, over {dur_n:,} timed sessions. '
        f"Per-request response time needs timestamps the fact store does not capture.</p>"
        f'<div class="dist">{dur_bars}</div></div>\n'
        f'<div class="ikpi-grid four" style="margin-top:12px">{secondary}</div>'
    )


def render_insights_kpi_region(store: Path) -> str:
    """The metrics insights read, windowed 7d/30d/90d/all.

    All windows are computed server-side and emitted together; the toggle only
    changes which is visible, so switching never re-reads the store. Windowing
    matters here beyond freshness: an all-time view of subagent attribution is
    dominated by pre-CLI-2.1.201 transcripts that structurally cannot carry a
    name, which buries how well recent work is attributed.
    """
    all_rows = _work_sessions(read_all(store))
    if not all_rows:
        return '<p class="empty">No session data yet.</p>'

    newest = max(str(r["date"]) for r in all_rows)
    panels, buttons = [], []
    for key, label, days in INSIGHTS_WINDOWS:
        cutoff = (_date.fromisoformat(newest) - timedelta(days=days)).isoformat() if days else None
        rows = [r for r in all_rows if cutoff is None or str(r["date"]) >= cutoff]
        is_default = key == _INSIGHTS_DEFAULT_WINDOW
        buttons.append(
            f'<button type="button" class="win-btn{" active" if is_default else ""}" '
            f'data-win="{key}">{label}</button>'
        )
        hidden = "" if is_default else ' style="display:none"'
        panels.append(
            f'<div class="win-panel" data-win="{key}"{hidden}>'
            f"{_insights_panel(rows, store, cutoff)}</div>"
        )

    frame = (
        f'<p class="card-note">Windowed to the most recent data '
        f"(newest observation {html.escape(newest)}). Percentiles and shares are computed "
        f"over the selected window only.</p>"
    )
    return (
        f'<div class="win-toggle" role="group" aria-label="Insights window">'
        f"{''.join(buttons)}</div>\n{frame}\n{''.join(panels)}"
    )


def render_token_grid_region(store: Path) -> str:
    """Input and output tokens, each per-session and per-day — a true 2x2.

    Per-session answers "how heavy is a typical session"; per-day answers "how
    much am I doing". They move independently — fewer, larger sessions raise one
    and lower the other — so neither substitutes for the other.
    """
    rows = _work_sessions(read_all(store))
    if not rows:
        return '<p class="empty">No session data yet.</p>'

    by_day: dict[str, dict[str, float]] = {}
    for r in rows:
        day = by_day.setdefault(str(r["date"]), {"in": 0.0, "out": 0.0, "n": 0.0})
        day["in"] += float(r.get("input_tokens") or 0) + float(r.get("cache_read_tokens") or 0)
        day["out"] += float(r.get("output_tokens") or 0)
        day["n"] += 1

    def _pts(key: str) -> list[Point]:
        return [
            Point(date=d, value=v[key], regime="", n=int(v["n"])) for d, v in sorted(by_day.items())
        ]

    in_session = [
        float(r.get("input_tokens") or 0) + float(r.get("cache_read_tokens") or 0) for r in rows
    ]
    out_session = [float(r.get("output_tokens") or 0) for r in rows]

    def _panel(title: str, note: str, p50: float, p90: float, pts: list[Point], unit: str) -> str:
        return (
            '<div class="card">'
            f'<div class="card-title">{title}</div>'
            f'<p class="card-note">{note}</p>'
            f'<div class="mini-stats">'
            f"<div><b>{_fmt_value(p50, unit)}</b><span>p50</span></div>"
            f'<div><b style="color:var(--ac-orange)">{_fmt_value(p90, unit)}</b>'
            f"<span>p90</span></div></div>"
            f'<div class="trend-cell">{_sparkline_svg(pts[-14:], unit=unit)}</div>'
            "</div>"
        )

    return (
        '<div class="grid-2x2">'
        + _panel(
            "Input tokens per session",
            "Fresh input plus cache reads. Cache reads bill at ~10% of fresh input.",
            _percentile(in_session, 50) if in_session else 0.0,
            _percentile(in_session, 90) if in_session else 0.0,
            _pts("in"),
            "tokens",
        )
        + _panel(
            "Input tokens per day",
            "Daily intake across every session. Grows with volume, not session size.",
            _percentile([v["in"] for v in by_day.values()], 50) if by_day else 0.0,
            _percentile([v["in"] for v in by_day.values()], 90) if by_day else 0.0,
            _pts("in"),
            "tokens",
        )
        + _panel(
            "Output tokens per session",
            "Output bills ~5&times; input — the primary cost lever.",
            _percentile(out_session, 50) if out_session else 0.0,
            _percentile(out_session, 90) if out_session else 0.0,
            _pts("out"),
            "tokens",
        )
        + _panel(
            "Output tokens per day",
            "Daily output volume. The 14-day trend is under each figure.",
            _percentile([v["out"] for v in by_day.values()], 50) if by_day else 0.0,
            _percentile([v["out"] for v in by_day.values()], 90) if by_day else 0.0,
            _pts("out"),
            "tokens",
        )
        + "</div>"
    )

"""Context Health tab: the windowed KPI panel with routing gap and error breakdown, skill economics, hook activity, tool trends and failure kinds."""

from __future__ import annotations

import html
import json
from datetime import date as _date
from datetime import timedelta
from pathlib import Path
from typing import Any

from telemetry.dashboard.charts import (
    _sparkline_svg,
)
from telemetry.dashboard.inject import (
    HOOK_ACTIVITY_CARD_END,
    HOOK_ACTIVITY_CARD_START,
    SKILL_ECONOMICS_CARD_END,
    SKILL_ECONOMICS_CARD_START,
    TOOL_TRENDS_CARD_END,
    TOOL_TRENDS_CARD_START,
    _patch_marker_region,
)
from telemetry.dashboard.series import (
    _INSIGHTS_DEFAULT_WINDOW,
    INSIGHTS_WINDOWS,
    JULY_BOUNDARY,
    Point,
    _percentile,
    _spawn_records,
    _subagent_totals,
    _tool_call_total,
    _work_sessions,
    build_tool_trends,
)
from telemetry.dashboard.sources import (
    PASS_LOGGING_HOOKS,
    build_hook_activity,
)
from telemetry.dashboard.style import (
    _fmt_value,
    _hbar,
    _kpi,
    _short_model,
    _windowed_region,
)
from telemetry.factstore import (
    ERROR_CATEGORY_CODE,
    ERROR_CATEGORY_ENV,
    ERROR_CATEGORY_TOOL,
    ERROR_CATEGORY_UNKNOWN,
    classify_error_kind,
    read_all,
)


def build_skill_economics(store: Path, since: str | None = None) -> dict[str, dict[str, float]]:
    """Aggregate per-skill invocation count and cost from stored skill_costs JSON.

    Returns {skill_name: {"cost": float, "n": int}} sorted by cost descending.
    Work sessions only (meta-sessions excluded). July-forward only — skill_costs
    is null in the note era. `since` is an inclusive ISO date floor; None means
    the whole store.
    """
    totals: dict[str, dict[str, float]] = {}
    for row in _work_sessions(read_all(store)):
        raw = row.get("skill_costs")
        if not raw:
            continue
        if since and str(row.get("date") or "") < since:
            continue
        try:
            costs: dict[str, float] = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        for skill, cost in costs.items():
            entry = totals.setdefault(skill, {"cost": 0.0, "n": 0})
            entry["cost"] += float(cost)
            entry["n"] += 1
    return dict(sorted(totals.items(), key=lambda kv: -kv[1]["cost"]))


def build_skill_daily(store: Path) -> dict[str, list[Point]]:
    """Per-skill daily cost/session series, for the trend_7d component.

    `build_series` is whole-store by construction, so a per-skill breakdown
    needs its own bucketing. Value is mean cost per invocation on that day —
    the same quantity the table's cost/session column ranks, so the sparkline
    and the number next to it describe one metric.

    Days a skill was not invoked are absent, not zero (GUA-137 metric fence).
    """
    by_skill: dict[str, dict[str, list[float]]] = {}
    for row in _work_sessions(read_all(store)):
        raw = row.get("skill_costs")
        if not raw:
            continue
        try:
            costs: dict[str, float] = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        date = str(row.get("date") or "")
        if not date:
            continue
        for skill, cost in costs.items():
            by_skill.setdefault(skill, {}).setdefault(date, []).append(float(cost))

    series: dict[str, list[Point]] = {}
    for skill, by_date in by_skill.items():
        series[skill] = [
            Point(date=date, value=sum(vals) / len(vals), regime="", n=len(vals))
            for date, vals in sorted(by_date.items())
        ]
    return series


# Display groups for the failure-kind card. The categories are the canonical
# ones from factstore.classify_error_kind -- this table only supplies the
# labelling, so the card can never disagree with the errors_code/env/tool/
# unknown series on Loop Health.
_FAILURE_KIND_GROUPS: tuple[tuple[str, str, str, str], ...] = (
    (
        "Code-side",
        "The call was wrong. Lower is better.",
        "var(--bad)",
        ERROR_CATEGORY_CODE,
    ),
    (
        "Harness-side",
        "A guard or the user stopped it. Working as designed.",
        "var(--good)",
        ERROR_CATEGORY_TOOL,
    ),
    (
        "Environment",
        "Reality pushed back. Not usually actionable.",
        "var(--text-2)",
        ERROR_CATEGORY_ENV,
    ),
    (
        "Unclassified",
        "No category yet — widen the lookup table.",
        "var(--warn)",
        ERROR_CATEGORY_UNKNOWN,
    ),
)


_AGENT_TYPES = frozenset(
    {
        "general-purpose",
        "Explore",
        "Plan",
        "correctness",
        "intent",
        "architecture",
        "safety",
        "testing",
        "silent-failure",
        "performance",
        "wander",
        "runtime",
        "safeguards",
        "leakage",
        "contracts",
        "plan-research-scout",
        "agent-creator",
        "claude-code-guide",
        "akira-scan",
        "akira-wander",
        "fog-advisor",
        "review",
    }
)

_SKILL_REPO: dict[str, str] = {
    "meta-wake": "guacamayo",
    "meta-grow": "guacamayo",
    "meta-dream": "guacamayo",
    "meta-insights": "guacamayo",
    "meta-retro": "guacamayo",
    "workflow-research": "guacamayo",
    "workflow-plan": "guacamayo",
    "workflow-refine": "guacamayo",
    "workflow-execute": "guacamayo",
    "workflow-review": "guacamayo",
    "code-review": "global",
    "code-debug": "global",
    "code-refactor": "global",
    "docs-check": "guacamayo",
    "new-agent": "galactus",
    "skill-creator": "galactus",
    "proto-refine": "galactus",
    "proto-plan": "galactus",
    "proto-execute": "galactus",
    "interview-drill": "sisyphus",
}

# Pre-rename aliases. The meta-* family was invoked bare (/wake, /grow) before the
# 2026-07-18 v3 consolidation; the trend lines are continuous across the rename, so
# the old name folds into the new one rather than splitting the series.
_SKILL_ALIASES: dict[str, str] = {
    "wake": "meta-wake",
    "grow": "meta-grow",
    "dream": "meta-dream",
    "retro": "meta-retro",
    "insights": "meta-insights",
    "workflow-retro": "meta-retro",
    "workflow-insights": "meta-insights",
}

# Domain groups by name prefix. Order is display order. Proto (galactus) was
# dropped 2026-08-19 — its single skill has n=1 and so no trend line to plot.
_SKILL_DOMAINS: tuple[tuple[str, str, str], ...] = (
    ("workflow-", "Workflow", "guacamayo"),
    ("meta-", "Meta", "guacamayo"),
)


def _canonical_skill(name: str) -> str:
    """Map a pre-rename skill name onto its current name."""
    return _SKILL_ALIASES.get(name, name)


def _skill_domain(name: str) -> str | None:
    """Return the domain label for a skill name, or None if it belongs to Other."""
    for prefix, label, _repo in _SKILL_DOMAINS:
        if name.startswith(prefix):
            return label
    return None


def _merge_skill_aliases(
    items: dict[str, dict[str, float]],
) -> dict[str, dict[str, float]]:
    """Fold pre-rename names into their current name, summing cost and count."""
    merged: dict[str, dict[str, float]] = {}
    for name, stats in items.items():
        entry = merged.setdefault(_canonical_skill(name), {"cost": 0.0, "n": 0})
        entry["cost"] += stats["cost"]
        entry["n"] += stats["n"]
    return dict(sorted(merged.items(), key=lambda kv: -kv[1]["cost"]))


def _merge_daily_aliases(daily: dict[str, list[Point]]) -> dict[str, list[Point]]:
    """Concatenate the daily series of aliased names under the current name.

    Same-day points from two names are averaged, matching build_skill_daily's
    mean-cost-per-invocation semantics.
    """
    by_name: dict[str, dict[str, list[Point]]] = {}
    for name, points in daily.items():
        target = by_name.setdefault(_canonical_skill(name), {})
        for point in points:
            target.setdefault(point.date, []).append(point)

    merged: dict[str, list[Point]] = {}
    for name, by_date in by_name.items():
        merged[name] = [
            points[0]
            if len(points) == 1
            else Point(
                date=date,
                value=sum(p.value * p.n for p in points) / max(sum(p.n for p in points), 1),
                regime="",
                n=sum(p.n for p in points),
            )
            for date, points in sorted(by_date.items())
        ]
    return merged


def _skill_table(
    items: dict[str, dict[str, float]],
    grand: float,
    daily: dict[str, list[Point]],
    show_repo: bool = False,
) -> str:
    """Render a skill/agent economics table with optional repo column."""
    header = (
        "<th>Name</th><th>Repo</th><th>Cost</th><th>Share</th><th>Sessions</th><th>7d</th>"
        if show_repo
        else "<th>Name</th><th>Cost</th><th>Share</th><th>Sessions</th><th>7d</th>"
    )
    rows = ""
    for name, stats in items.items():
        repo_col = (
            f'<td style="color:var(--text-3);font-size:11px">{html.escape(_SKILL_REPO.get(name, ""))}</td>'
            if show_repo
            else ""
        )
        rows += (
            f"<tr><td><code>{html.escape(name)}</code></td>"
            f"{repo_col}"
            f"<td>{stats['cost'] / 1_000_000:,.1f}M</td>"
            f"<td>{stats['cost'] / grand * 100:.0f}%</td>"
            f"<td>{int(stats['n'])}</td>"
            f'<td class="trend-cell">{_sparkline_svg(daily.get(name, [])[-7:], unit="cost")}</td>'
            "</tr>"
        )
    return (
        '<div class="table-view">'
        f"<table><thead><tr>{header}</tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _skill_economics_tables(store: Path, since: str | None) -> str:
    """The skill/agent economics tables for one window, or an empty-state note."""
    totals = build_skill_economics(store, since=since)
    if not totals:
        return '<p class="empty">No skill cost data in this window.</p>'
    grand = sum(e["cost"] for e in totals.values()) or 1.0
    daily = build_skill_daily(store)

    skills = _merge_skill_aliases({k: v for k, v in totals.items() if k not in _AGENT_TYPES})
    agents = {k: v for k, v in totals.items() if k in _AGENT_TYPES}
    daily = _merge_daily_aliases(daily)

    agent_cost = sum(s["cost"] for s in agents.values())

    parts = []

    # Only domains with a real trend line are shown. Proto (one skill, n=1) and the
    # Other catch-all were dropped 2026-08-19: every row in them is "no trend (n=1)",
    # so the sparkline column was empty and the tables carried no signal.
    grouped: dict[str, dict[str, dict[str, float]]] = {
        label: {} for _prefix, label, _repo in _SKILL_DOMAINS
    }
    for name, stats in skills.items():
        domain = _skill_domain(name)
        if domain in grouped:
            grouped[domain][name] = stats

    for _prefix, label, repo in _SKILL_DOMAINS:
        items = grouped[label]
        if not items:
            continue
        cost = sum(s["cost"] for s in items.values())
        parts.append(
            f'<h4 style="font-size:13px;font-weight:600;margin:16px 0 8px">'
            f"{label} "
            f'<span style="font-weight:400;color:var(--text-3);font-size:12px">'
            f"{html.escape(repo)} \u00b7 {_fmt_value(cost, 'cost')} "
            f"\u00b7 {cost / grand * 100:.0f}% of spend"
            f"</span></h4>" + _skill_table(items, grand, daily)
        )

    if agents:
        parts.append(
            f'<h4 style="font-size:13px;font-weight:600;margin:20px 0 8px">'
            f"Agents "
            f'<span style="font-weight:400;color:var(--text-3);font-size:12px">'
            f"{_fmt_value(agent_cost, 'cost')} \u00b7 {agent_cost / grand * 100:.0f}% of spend"
            f"</span></h4>" + _skill_table(agents, grand, daily)
        )

    return "\n".join(parts)


def render_skill_economics_card(store: Path) -> str:
    """Skill economics, windowed 7d/30d/90d/all like the KPI regions.

    Every window is rendered server-side and toggled client-side, so switching
    never re-reads the store. The 7d sparkline column is deliberately NOT
    windowed — it is a fixed-length recency trend, and rescaling it per window
    would make the same skill's trend mean four different things.
    """
    all_rows = _work_sessions(read_all(store))
    if not all_rows:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Skill &amp; agent economics</div>\n'
            '      <p class="card-note">No cost data yet (July+ sessions only).</p>\n'
            "    </div>"
        )

    newest = max(str(r["date"]) for r in all_rows)
    panels, buttons = [], []
    for key, label, days in INSIGHTS_WINDOWS:
        cutoff = (_date.fromisoformat(newest) - timedelta(days=days)).isoformat() if days else None
        is_default = key == _INSIGHTS_DEFAULT_WINDOW
        buttons.append(
            f'<button type="button" class="win-btn{" active" if is_default else ""}" '
            f'data-win="{key}">{label}</button>'
        )
        hidden = "" if is_default else ' style="display:none"'
        panels.append(
            f'<div class="win-panel" data-win="{key}"{hidden}>'
            f"{_skill_economics_tables(store, cutoff)}</div>"
        )

    return (
        '<div class="card">\n'
        '      <div class="card-title">Skill &amp; agent economics</div>\n'
        '      <p class="card-note">Cost attributed from JSONL output between '
        "a slash invocation and the next human turn. Work sessions only; July-forward. "
        "Share is of spend within the selected window; the 7d column is a fixed "
        "recency trend and does not rewindow.</p>\n"
        '      <div class="win-toggle" role="group" aria-label="Time window">'
        f"{''.join(buttons)}</div>\n" + "".join(panels) + "\n    </div>"
    )


def patch_skill_economics_card(dashboard: Path, store: Path) -> bool:
    """Regenerate the skill economics card between SKILL-ECONOMICS markers, in place."""
    return _patch_marker_region(
        dashboard,
        SKILL_ECONOMICS_CARD_START,
        SKILL_ECONOMICS_CARD_END,
        render_skill_economics_card(store),
    )


def render_tool_trends_card(store: Path) -> str:
    """Render the tool-trends card for the canonical guacamayo dashboard."""
    ordered, series = build_tool_trends(store)
    if not series:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Tool call trends</div>\n'
            '      <p class="card-note">No tool-count data yet. July-forward only.</p>\n'
            "    </div>"
        )
    # Ranked bars, not sparklines. Six daily lines answered "is Bash drifting?" — a
    # question the flat volume already answers better — while burying the comparison
    # that actually reads at a glance: Bash dwarfs everything else. Totals, ranked.
    colors = [
        "var(--ac-rose)",
        "var(--ac-violet)",
        "var(--ac-teal)",
        "var(--ac-blue)",
        "var(--ac-orange)",
        "var(--text-3)",
    ]
    totals = {tool: sum(p.value for p in series[tool]) for tool in ordered if tool in series}
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    peak = ranked[0][1] or 1
    grand = sum(totals.values()) or 1
    bars = "".join(
        _hbar(
            tool,
            f"{count:,.0f} · {count / grand * 100:.0f}%",
            count / peak * 100,
            colors[min(i, len(colors) - 1)],
        )
        for i, (tool, count) in enumerate(ranked)
    )
    # Paired with the error breakdown: volume and failure are the same question asked
    # twice — which tools are worked hardest, and which of those calls come back wrong.
    # Both are July-forward store-wide, so the two halves share one frame.
    july_rows = [
        r for r in _work_sessions(read_all(store)) if str(r.get("date") or "") >= JULY_BOUNDARY
    ]
    return (
        '<div class="card-row">\n'
        '      <div class="card" style="flex:1">\n'
        '      <div class="card-title">Tool calls by volume</div>\n'
        '      <p class="card-note">Total calls for the top 5 tools, plus an '
        "'other' bucket. July-forward only. Bash volume is structural "
        "(28.7/session median) &mdash; track for antipattern changes, not absolute "
        "reduction.</p>\n"
        f'      <div class="hbars">{bars}</div>\n'
        f'      <p class="dist-note">{grand:,.0f} calls across {len(ranked)} buckets</p>\n'
        "      </div>\n"
        f"      {_error_breakdown_card(july_rows)}\n"
        "    </div>"
    )


def build_failure_kinds(store: Path) -> tuple[dict[str, int], int, int, int]:
    """Tally tool failures by kind, July-forward.

    `tool_errors` is keyed by failure kind (``command_failed``,
    ``read_before_write``, ...), while `tool_counts` is keyed by tool name, so
    the two cannot be joined -- there is no per-tool error rate to compute here.
    The call total is returned alongside so the card can normalise, matching the
    `tool_error_rate` metric's errors-per-100-calls framing.

    Returns (kind -> count, total_errors, total_calls, session_count).
    """
    rows = [r for r in _work_sessions(read_all(store)) if str(r.get("date") or "") >= JULY_BOUNDARY]
    kinds: dict[str, int] = {}
    calls = 0
    scored = 0
    for row in rows:
        raw = row.get("tool_errors")
        if not raw:
            continue
        try:
            parsed: dict[str, int] = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        scored += 1
        for kind, n in parsed.items():
            kinds[kind] = kinds.get(kind, 0) + int(n)
        calls += _tool_call_total(row)
    return kinds, sum(kinds.values()), calls, scored


def render_failure_kinds_card(store: Path) -> str:
    """Render the failure-kind card, grouped for comparison.

    Follows the three-column shape of the friction regroup card: each group is a
    sub-card so the buckets read side by side rather than as one long ranked
    list. The split is by *who* the failure implicates -- a guard firing is the
    system working, a malformed call is not.
    """
    kinds, total, calls, scored = build_failure_kinds(store)
    if not kinds:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Tool failures by kind</div>\n'
            '      <p class="card-note">No tool-error data yet. July-forward only.</p>\n'
            "    </div>"
        )

    grouped: dict[str, dict[str, int]] = {}
    for kind, n in kinds.items():
        grouped.setdefault(classify_error_kind(kind), {})[kind] = n

    def _group(title: str, note: str, color: str, category: str) -> str:
        rows = sorted(grouped.get(category, {}).items(), key=lambda kv: -kv[1])
        subtotal = sum(n for _k, n in rows)
        share = f"{subtotal / total * 100:.0f}%" if total else "&mdash;"
        lines = (
            "".join(
                f'<div style="display:flex;justify-content:space-between;'
                f'font-size:12px;margin-bottom:4px">'
                f"<span>{html.escape(k.replace('_', ' '))}</span>"
                f'<span style="font-weight:600">{n}</span></div>'
                for k, n in rows
                if n
            )
            or '<p class="card-note">None recorded.</p>'
        )
        return (
            '<div class="card" style="flex:1">\n'
            f'          <div class="card-title">{title}</div>\n'
            f'          <p class="card-note" style="color:{color}">{note}</p>\n'
            f'          <div class="stat-row"><div class="stat">'
            f'<span class="value" style="color:{color}">{subtotal}</span>'
            f'<span class="label">{share} of failures</span></div></div>\n'
            f"          {lines}\n"
            "        </div>"
        )

    rate = f"{100 * total / calls:.2f}" if calls else "&mdash;"
    groups = "\n        ".join(
        _group(title, note, color, category)
        for title, note, color, category in _FAILURE_KIND_GROUPS
    )
    return (
        '<div class="card">\n'
        '      <div class="card-title">Tool failures by kind</div>\n'
        f'      <p class="card-note">{total} failures across {scored} sessions since '
        f"{JULY_BOUNDARY} &mdash; <strong>{rate} per 100 calls</strong>. Grouped by what "
        "the failure implicates: a guard firing is the harness working, a malformed call "
        "is not. Errors are keyed by failure kind, not by tool, so this is not a per-tool "
        "error rate.</p>\n"
        '      <div class="card-row">\n'
        f"        {groups}\n"
        "      </div>\n"
        "    </div>"
    )


def render_failure_kinds_region(store: Path) -> str:
    """Return the injectable HTML for the FAILURE-KINDS marker region."""
    return render_failure_kinds_card(store)


def patch_tool_trends_card(dashboard: Path, store: Path) -> bool:
    """Regenerate the tool-trends card between TOOL-TRENDS markers, in place."""
    return _patch_marker_region(
        dashboard, TOOL_TRENDS_CARD_START, TOOL_TRENDS_CARD_END, render_tool_trends_card(store)
    )


def render_hook_activity_card(event_log: Path, pass_log: Path) -> str:
    """Render the hook-activity card for the canonical guacamayo dashboard."""
    act = build_hook_activity(event_log, pass_log)
    if not act.rows:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Hook activity</div>\n'
            '      <p class="card-note">No hook fires logged yet. Guard hooks log to '
            "<code>.sounding/telemetry/.hook-log.jsonl</code> via <code>lib.sh</code>.</p>\n"
            "    </div>"
        )

    def _cell(value: int | None, color: str) -> str:
        if value is None:
            return "<td>&mdash;</td>"
        style = f' style="color:{color}"' if value else ""
        return f"<td{style}>{value}</td>"

    rows = "".join(
        f"<tr><td>{html.escape(r['hook'])}</td>"
        f"{_cell(r['blocks'], 'var(--bad)')}"
        f"{_cell(r['warns'], 'var(--warn)')}"
        f"{_cell(r['passes'], 'var(--good)')}</tr>"
        for r in act.rows
    )
    since = f" (since {act.since})" if act.since else ""
    silent = ""
    if act.silent:
        silent = (
            '\n      <p style="font-size:11px;color:var(--text-3);margin-top:8px;'
            'font-style:italic">Silent since logging began: '
            f"{html.escape(', '.join(act.silent))}. Pass-logging (log_pass) is only wired into "
            f"{html.escape(' + '.join(PASS_LOGGING_HOOKS))}, and the pass log is capped &mdash; "
            "pass counts are floor values, not totals.</p>"
        )
    return (
        '<div class="card">\n'
        f'      <div class="card-title">Hook activity{html.escape(since)}</div>\n'
        '      <p class="card-note">Guard-hook fires from <code>lib.sh</code> logging. '
        "<strong>Blocks</strong> = exit 2 (action denied), <strong>warns</strong> = exit 0 "
        "with a message, <strong>passes</strong> = silent OK (logged by opted-in hooks only).</p>\n"
        '      <div class="stat-row">\n'
        f'        <div class="stat"><span class="value" style="color:var(--bad)">{act.blocks}</span>'
        '<span class="label">blocks</span></div>\n'
        f'        <div class="stat"><span class="value" style="color:var(--warn)">{act.warns}</span>'
        '<span class="label">warns</span></div>\n'
        f'        <div class="stat"><span class="value" style="color:var(--good)">{act.passes}</span>'
        '<span class="label">passes logged</span></div>\n'
        f'        <div class="stat"><span class="value">{act.seen} / {act.known}</span>'
        '<span class="label">hooks seen firing</span></div>\n'
        "      </div>\n"
        '      <div class="overflow-x">\n'
        '      <table class="repo-table">\n'
        "        <thead><tr><th>Hook</th><th>Blocks</th><th>Warns</th><th>Passes</th></tr></thead>\n"
        f"        <tbody>{rows}</tbody>\n"
        "      </table>\n"
        f"      </div>{silent}\n"
        "    </div>"
    )


def patch_hook_activity_card(dashboard: Path, event_log: Path, pass_log: Path) -> bool:
    """Regenerate the hook-activity card between HOOK-ACTIVITY markers, in place."""
    return _patch_marker_region(
        dashboard,
        HOOK_ACTIVITY_CARD_START,
        HOOK_ACTIVITY_CARD_END,
        render_hook_activity_card(event_log, pass_log),
    )


_ERROR_KIND_COLORS = {
    "command_failed": "var(--ac-rose)",
    "file_not_found": "var(--ac-orange)",
    "read_before_write": "var(--ac-teal)",
    "blocked_by_hook": "var(--ac-violet)",
}


_DISPATCH_TIERS = ("haiku", "sonnet", "fable", "opus")


def _routing_gap_card(rows: list[dict[str, Any]], by_model: dict[str, dict[str, float]]) -> str:
    """What the dispatch asked for vs what the spend says actually ran.

    `agent_spawns[].model` is the tier named on the Agent call; `subagent_costs.
    by_model` is where the money went. They are different units — a dispatch count
    and a cost — so they are shown as two shares of their own totals, never
    subtracted. The gap that matters is a spawn with no model at all: it inherits
    the session model (opus by default), so an unspecified dispatch is a routing
    decision made by omission rather than by policy.
    """
    requested: dict[str, int] = {}
    unspecified = 0
    for row in rows:
        for rec in _spawn_records(row):
            tier = str(rec.get("model") or "")
            if not tier:
                unspecified += 1
                continue
            requested[tier] = requested.get(tier, 0) + 1
    total_spawns = sum(requested.values()) + unspecified

    spend: dict[str, float] = {}
    for name, stats in by_model.items():
        short = _short_model(name)
        tier = next((t for t in _DISPATCH_TIERS if t in short), short)
        spend[tier] = spend.get(tier, 0.0) + stats["cost"]
    total_spend = sum(spend.values())

    if not total_spawns and not total_spend:
        return (
            '<div class="card">'
            '<div class="card-title">Model routing gap</div>'
            '<p class="empty">No dispatch or subagent-spend data in this window.</p></div>'
        )

    tiers = [t for t in _DISPATCH_TIERS if requested.get(t) or spend.get(t)]
    rows_html = "".join(
        f'<div class="hb-row"><div class="hb-label">{tier}</div>'
        f'<div class="hb-track">'
        f'<div class="hb-fill" style="width:{requested.get(tier, 0) / total_spawns * 100 if total_spawns else 0:.0f}%;'
        f'background:var(--ac-teal)"></div></div>'
        f'<div class="hb-val">{requested.get(tier, 0) / total_spawns * 100 if total_spawns else 0:.0f}%</div>'
        f'<div class="hb-track">'
        f'<div class="hb-fill" style="width:{spend.get(tier, 0.0) / total_spend * 100 if total_spend else 0:.0f}%;'
        f'background:var(--ac-rose)"></div></div>'
        f'<div class="hb-val">{spend.get(tier, 0.0) / total_spend * 100 if total_spend else 0:.0f}%</div>'
        f"</div>"
        for tier in tiers
    )

    unspec_share = unspecified / total_spawns * 100 if total_spawns else 0.0
    flag = ""
    if unspec_share > 20:
        flag = (
            f'<p class="dist-note" style="color:var(--warn)">&#9888; '
            f"{unspec_share:.0f}% of dispatches name no model — those inherit the session "
            f"model rather than the policy tier.</p>"
        )

    return (
        '<div class="card">'
        '<div class="card-title">Model routing gap</div>'
        '<p class="card-note">Share of <span style="color:var(--ac-teal);font-weight:600">'
        'dispatches</span> vs share of <span style="color:var(--ac-rose);font-weight:600">'
        "subagent spend</span>, by tier. Policy: haiku for fan-out, sonnet for bounded "
        "execution. A tier that takes far more spend than dispatches is doing work it "
        "was not asked to do.</p>"
        # Column header: two tracks share one .hb-row, so the reader needs to know
        # which half is which before the bars mean anything.
        '<div class="hb-row" style="margin-bottom:6px">'
        '<div class="hb-label"></div>'
        '<div class="hb-track" style="background:none;height:auto">'
        '<span style="font-size:10px;text-transform:uppercase;letter-spacing:0.04em;'
        'color:var(--ac-teal);font-weight:600">dispatches</span></div>'
        '<div class="hb-val"></div>'
        '<div class="hb-track" style="background:none;height:auto">'
        '<span style="font-size:10px;text-transform:uppercase;letter-spacing:0.04em;'
        'color:var(--ac-rose);font-weight:600">spend</span></div>'
        '<div class="hb-val"></div></div>'
        f'<div class="hbars">{rows_html}</div>'
        f'<p class="dist-note">{total_spawns:,} dispatches · '
        f"{_fmt_value(total_spend, 'cost')} subagent spend</p>{flag}</div>"
    )


def _error_breakdown_card(rows: list[dict[str, Any]]) -> str:
    """Tool failures ranked by kind, windowed with the rest of the panel.

    Shares the `tool_errors` column with the full failure-kinds region, but that
    one groups by *who* the failure implicates; this is the flat ranked view the
    2x2 needs. Kinds, not tools — the two columns cannot be joined.
    """
    kinds: dict[str, int] = {}
    calls = 0
    for row in rows:
        raw = row.get("tool_errors")
        if not raw:
            continue
        try:
            parsed: dict[str, int] = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        for kind, n in parsed.items():
            kinds[kind] = kinds.get(kind, 0) + int(n)
        calls += _tool_call_total(row)

    body = '<p class="empty">No tool-error data in this window.</p>'
    if kinds:
        top = sorted(kinds.items(), key=lambda kv: -kv[1])[:6]
        peak = top[0][1] or 1
        total = sum(kinds.values())
        body = "".join(
            _hbar(
                name.replace("_", " "),
                f"{cnt:,}",
                cnt / peak * 100,
                _ERROR_KIND_COLORS.get(name, "var(--ac-blue)"),
            )
            for name, cnt in top
        )
        rate = f"{total / calls * 100:.2f} per 100 calls" if calls else "rate unavailable"
        body = (
            f'<div class="hbars">{body}</div><p class="dist-note">{total:,} failures · {rate}</p>'
        )

    return (
        '<div class="card">'
        '<div class="card-title">Error Type Breakdown</div>'
        '<p class="card-note">Tool failures by kind. <code>blocked_by_hook</code> is a '
        "guard working, not a defect — read it against the others, not with them.</p>"
        f"{body}</div>"
    )


def _context_health_panel(rows: list[dict[str, Any]], store: Path, cutoff: str | None) -> str:
    """Context Health KPI panel: subagent concurrency, activity, attribution,
    bash antipatterns, interruptions, hook blocks."""
    if not rows:
        return '<p class="empty">No sessions in this window.</p>'

    total_cost = sum(float(r.get("cost_units") or 0) for r in rows)

    by_agent, _bm, spawns = _subagent_totals(store, since=cutoff)
    sub_n = sum(int(s["n"]) for s in by_agent.values())
    sub_cost = sum(s["cost"] for s in by_agent.values())
    sub_share = sub_cost / total_cost * 100 if total_cost else 0.0
    heavy = sum(1 for r in rows if (r.get("max_context") or 0) > 150_000)
    heavy_cost = sum(
        float(r.get("cost_units") or 0) for r in rows if (r.get("max_context") or 0) > 150_000
    )
    heavy_share = heavy_cost / total_cost * 100 if total_cost else 0.0

    # Friction signals (interruptions, bash antipatterns, hook blocks) moved to
    # Session Health 2026-08-19 — they describe how a session ran, not how context was
    # managed. What replaces them is compaction discipline.
    #
    # `compact_trigger` is null on sessions that never compacted, so the denominator is
    # compacted sessions only: an "auto" share over all sessions would dilute with
    # sessions that had nothing to compact. An auto trigger is direct evidence the
    # proactive-compaction rule was NOT followed — the session hit the threshold before
    # a phase boundary rescued it.
    compacted = [r for r in rows if r.get("compact_trigger")]
    auto_n = sum(1 for r in compacted if str(r["compact_trigger"]) == "auto")
    auto_share = auto_n * 100 / len(compacted) if compacted else 0.0
    tslc = [
        float(r["turns_since_last_compact"])
        for r in rows
        if r.get("turns_since_last_compact") is not None
    ]

    palette = [
        "var(--ac-violet)",
        "var(--ac-teal)",
        "var(--ac-blue)",
        "var(--ac-orange)",
        "var(--ac-rose)",
        "var(--ac-green)",
    ]

    type_counts: dict[str, int] = {}
    for r in rows:
        for rec in _spawn_records(r):
            key = str(rec.get("type") or "unknown")
            type_counts[key] = type_counts.get(key, 0) + 1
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
        or '<p class="empty">No agent spawns recorded.</p>'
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

    # Subagent spend by model. Main-loop model share lives on Session Health — it is a
    # property of how the session itself ran, not of the work that fanned out.
    sub_model_cost = sum(s["cost"] for s in _bm.values())
    sub_model_n = sum(int(s["n"]) for s in _bm.values())
    sub_model_bars = (
        "".join(
            _hbar(
                _short_model(name),
                f"{st['cost'] / sub_model_cost * 100:.0f}%",
                st["cost"] / max(s["cost"] for s in _bm.values()) * 100,
                palette[i % len(palette)],
            )
            for i, (name, st) in enumerate(sorted(_bm.items(), key=lambda kv: -kv[1]["cost"])[:6])
        )
        if sub_model_cost
        else '<p class="empty">No subagent model data in this window.</p>'
    )

    quality = "".join(
        [
            _kpi(
                "Compaction discipline",
                f"{auto_share:.0f}% auto" if compacted else "—",
                (
                    f"{auto_n} of {len(compacted):,} compactions"
                    if compacted
                    else "no compactions in window"
                ),
                "accent-orange",
                (
                    "&#9888; Auto-rescued — compact at phase boundaries"
                    if auto_share > 50
                    else "&#10003; Mostly proactive"
                ),
                "bad" if auto_share > 50 else "good",
            ),
            _kpi(
                "Turns before compaction",
                f"{_percentile(tslc, 50):,.0f}" if tslc else "—",
                f"p50 over {len(tslc):,} compacted sessions",
                "accent-red",
            ),
            _kpi(
                "Subagent sessions",
                f"{sub_n:,}",
                f"{sub_share:.0f}% of usage \u00b7 {heavy} heavy",
                "accent-left",
                f"&#9889; {heavy_share:.0f}% usage in heavy sessions",
                "warn" if heavy_share > 40 else "",
            ),
        ]
    )

    return (
        # KPI row
        f'<div class="ikpi-grid four" style="grid-template-columns:repeat(3,1fr)">{quality}</div>\n'
        # 2x2: the four subagent/error frames. Concurrency and Main-loop model were
        # dropped from this tab 2026-08-19 \u2014 they describe session shape, not the
        # economics of spawned work, and Session Health already carries that frame.
        '<div class="grid-2x2">'
        '<div class="card">'
        '<div class="card-title">Subagent Activity</div>'
        f'<div class="mini-stats">'
        f"<div><b>{sub_n:,}</b><span>Transcripts</span></div>"
        f'<div><b style="color:var(--ac-teal)">{sub_share:.0f}%</b><span>Share of usage</span></div>'
        f'<div><b style="color:var(--ac-orange)">{heavy}</b><span>Heavy sessions</span></div>'
        f'<div><b style="color:var(--ac-rose)">{heavy_share:.0f}%</b>'
        f"<span>Heavy usage</span></div></div>"
        f'<p class="card-note" style="margin-top:8px">Agents by type</p>'
        f'<div class="hbars">{type_bars}</div></div>'
        '<div class="card">'
        '<div class="card-title">Subagent model</div>'
        '<p class="card-note">Spawned-agent spend by model. '
        "Policy: haiku for fan-out, sonnet for bounded execution.</p>"
        f'<div class="hbars">{sub_model_bars}</div>'
        f'<p class="dist-note">{sub_model_n:,} agents \u00b7 '
        f"{_fmt_value(sub_model_cost, 'cost')} attributed</p></div>"
        '<div class="card">'
        '<div class="card-title">Subagent Attribution</div>'
        '<p class="card-note">Share of subagent spend by type. '
        "<em>unattributed</em> = coverage gap.</p>"
        f'<div class="hbars">{attr_bars or "<p class=empty>No subagent spend.</p>"}</div>'
        f'<p class="dist-note">{sub_n:,} transcripts \u00b7 {sum(spawns.values()):,} agents \u00b7 '
        f"{sub_share:.0f}% of usage</p></div>"
        f"{_routing_gap_card(rows, _bm)}"
        "</div>"
    )


def render_context_health_kpi_region(store: Path) -> str:
    """Windowed Context Health region: subagents, antipatterns, hooks."""
    return _windowed_region(store, _context_health_panel)

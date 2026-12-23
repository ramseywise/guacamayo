"""Loop Health tables the page keeps hidden (display:none) but still renders: friction regroup, automated actions, the workflow loop, review findings and skill evals."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import structlog

from telemetry.atomic import write_text_atomic
from telemetry.dashboard.charts import (
    _period_sparkline,
    _sparkline_svg,
    _svg_line,
)
from telemetry.dashboard.inject import (
    FRICTION_REGROUP_CARD_END,
    FRICTION_REGROUP_CARD_START,
    REVIEW_CARD_END,
    REVIEW_CARD_START,
    _patch_marker_region,
)
from telemetry.dashboard.series import (
    build_series,
)
from telemetry.dashboard.style import (
    _fmt_value,
)
from telemetry.loop import (
    PlanDoc,
    detect_drift,
    label_counts,
    non_conforming,
    status_counts,
)
from telemetry.recurrence import (
    DIRECTION_FALLING,
    DIRECTION_FLAT,
    DIRECTION_RISING,
    compute_recurrence,
)

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Friction tab — Step 9: prompt-eng / loop-eng / harness-eng regroup (F7)
#
# Research finding F4 confirmed: 3 of 5 original metrics measured productivity
# not friction. The regroup separates true friction (loop-eng) from capability
# signals (prompt-eng) and infrastructure health (harness-eng).
# ---------------------------------------------------------------------------

# Prompt-eng: does reasoning work? Skill compliance renamed from "friction" framing.
_FRICTION_PROMPT_ENG = [
    (
        "execution_skill_compliance_pct",
        "Skill compliance — execution sessions (%)",
        (
            "Execution sessions invoking ≥1 skill. Low = unscaffolded work. "
            "Higher is better (productivity signal, not friction)."
        ),
        "Heuristic: intent classifier is v1",
        "pct",
    ),
]

# Loop-eng: does workflow repeat? The true-friction group.
_FRICTION_LOOP_ENG = [
    (
        "interruptions_p50",
        "User interruptions per session (p50)",
        (
            "Fast follow-up turns (<5s) — agent went off-track and was corrected. "
            "Direct friction signal."
        ),
        "Tool results excluded from turn count",
        "count",
    ),
    (
        "friction_labels_total",
        "Explicit friction labels (FRICTION:)",
        "Count of FRICTION: labels in user messages. User-reported friction only.",
        "User-authored signal",
        "count",
    ),
]

# Harness-eng: does infrastructure hold? Context + error signals.
_FRICTION_HARNESS_ENG = [
    (
        "tool_error_rate",
        "Tool error rate (per 100 calls)",
        (
            "Errors per 100 tool calls. Structural noise level is ~28.7 Bash antipatterns/session "
            "(flat across interventions — endemic, not recoverable by config). "
            "Taxonomy split (code/env/tool/unknown) tracked in tool_errors column."
        ),
        "Normalised so long sessions are not penalised",
        "count",
    ),
    # LIB-57: failure attribution, computed at parse time (errors_code/env/tool/
    # unknown columns) from the workflow-insights step-9 lookup table.
    (
        "errors_code_total",
        "Errors — code",
        (
            "file_not_found, edit_failed, command_failed (retry unknown — parser "
            "carries no retry sequence, so transient/code fold together)."
        ),
        "Attribution applied at parse time; backfill requires re-parse",
        "count",
    ),
    (
        "errors_env_total",
        "Errors — env",
        "permission_denied, file_too_large, quota/rate-limit signals.",
        "Attribution applied at parse time; backfill requires re-parse",
        "count",
    ),
    (
        "errors_tool_total",
        "Errors — tool",
        "user_rejected (hook blocks) on any tool.",
        "Attribution applied at parse time; backfill requires re-parse",
        "count",
    ),
    (
        "errors_unknown_total",
        "Errors — unknown",
        "Unclassified error_kind values. A high rate flags a taxonomy gap, not noise to ignore.",
        "Attribution applied at parse time; backfill requires re-parse",
        "count",
    ),
    (
        "bash_antipatterns_p50",
        "Bash antipatterns per session (p50)",
        (
            "Shell used where a dedicated tool (Read/Grep/Glob) exists — wastes "
            "context, slower than the native tool."
        ),
        "",
        "count",
    ),
]


# Falling is rendered in the *good* colour: friction going down is the outcome the whole
# report exists to produce, and colouring it like a warning would misread a fix as a
# problem. Flat renders nothing -- a badge on every row is a badge that says nothing.
_DIRECTION_STYLE: dict[str, str | None] = {
    DIRECTION_RISING: "--bad",
    DIRECTION_FALLING: "--good",
    DIRECTION_FLAT: None,
}


def _direction_badge(direction: str) -> str:
    """Inline trend badge for a recurrence row. Empty when flat or unrecognized."""
    color = _DIRECTION_STYLE.get(direction)
    if color is None:
        return ""
    return (
        f' <span style="font-size:10px;font-weight:600;color:var({color});'
        f"border:1px solid var({color});border-radius:3px;padding:0 4px;"
        f'vertical-align:middle">{html.escape(direction)}</span>'
    )


def _render_review_findings(findings: list[dict] | None) -> str:
    """Render the Code Review Findings subtab section.

    Five panels: severity distribution over time, findings by source, recurring
    friction (named signature groups, GUA-100), top categories (reporter-native
    tag distribution -- kept as a separate view, not a recurrence signal), and
    per-repo finding density. Renders an empty-state placeholder when no
    findings exist yet.
    """
    if not findings:
        return (
            '<section class="chart"><h3>Code Review Findings</h3>'
            '<p class="note">No review findings yet. Run <code>/code-review</code> '
            "or <code>/workflow-review</code> to populate.</p>"
            "<p>Each run appends structured findings (akira-scan + SANYI) to "
            "<code>guacamayo/.claude/docs/review-findings.jsonl</code>. "
            "Cartographer reads this file on every <code>--facts</code> run.</p>"
            "</section>"
        )

    # Severity distribution table
    impact_order = {"blocker": 0, "important": 1, "question": 2, "suggestion": 3, "nit": 4}
    impact_counts: dict[str, int] = {}
    for f in findings:
        impact = f.get("merge_impact", "unknown")
        impact_counts[impact] = impact_counts.get(impact, 0) + 1
    impact_rows = "".join(
        f"<tr><td>{html.escape(impact)}</td><td>{count}</td></tr>"
        for impact, count in sorted(
            impact_counts.items(), key=lambda kv: impact_order.get(kv[0], 9)
        )
    )
    severity_table = (
        "<h4>By severity</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Severity</th><th>Count</th></tr></thead>"
        f"<tbody>{impact_rows}</tbody></table></div>"
    )

    # Source breakdown (akira-scan vs SANYI vs other)
    source_counts: dict[str, int] = {}
    for f in findings:
        src = f.get("source", "unknown")
        source_counts[src] = source_counts.get(src, 0) + 1
    source_rows = "".join(
        f"<tr><td>{html.escape(src)}</td><td>{count}</td></tr>"
        for src, count in sorted(source_counts.items(), key=lambda kv: -kv[1])
    )
    source_table = (
        "<h4>By source</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Source</th><th>Count</th></tr></thead>"
        f"<tbody>{source_rows}</tbody></table></div>"
    )

    # Recurring friction (GUA-100) -- named signature groups, not the reporter-
    # native category tag below. See telemetry/recurrence.py for the grouping
    # rationale (multi-match "all matches", unmatched -> category/repo fallback).
    # A group reaches this table if it is promotable (lifetime count) OR trending
    # (rising or falling) -- the `or` lives here at the call site, not inside
    # RecurrenceGroup, so the two signals stay separately inspectable (GUA-104b
    # Open Question 3). compute_recurrence already sorts rising groups first.
    # Falling groups are included deliberately (GUA-109): a friction that is being
    # fixed is reportable evidence, and dropping it would make the table show only
    # bad news.
    recurrence_html = ""
    recurring_groups = [
        g for g in compute_recurrence(findings) if g.promotable or g.direction != DIRECTION_FLAT
    ]
    if recurring_groups:
        recurrence_rows = "".join(
            f"<tr><td>{html.escape(g.pattern_key)}"
            f"{_direction_badge(g.direction)}</td><td>{g.count}</td>"
            f"<td>{_period_sparkline(g.period_counts)}</td>"
            f"<td>{html.escape(', '.join(g.repos))}</td>"
            f"<td>{html.escape(g.first_seen)} → {html.escape(g.last_seen)}</td></tr>"
            for g in recurring_groups
        )
        recurrence_html = (
            "<h4>Recurring friction</h4>"
            '<p class="note">A <span style="color:var(--bad);font-weight:600">rising</span> '
            "badge means the most recent complete week exceeded 1.5&times; the mean of the "
            "three weeks before it; "
            '<span style="color:var(--good);font-weight:600">falling</span> means it dropped '
            "below that mean by the same factor, from a base of at least three. Partial "
            "trailing weeks are excluded and unbadged rows are flat. Rising groups sort "
            "first &mdash; a pattern getting worse is more actionable than one that has "
            "been bad for a long time. Weeks are keyed on each finding's occurrence date "
            "(when the code was last touched), not on the day its review ran.</p>"
            '<div class="table-view"><table>'
            "<thead><tr><th>Pattern</th><th>Count</th><th>By week</th><th>Repos</th>"
            "<th>First → last seen</th></tr></thead>"
            f"<tbody>{recurrence_rows}</tbody></table></div>"
        )

    # Top recurring categories
    category_counts: dict[str, int] = {}
    for f in findings:
        cat = f.get("category")
        if cat:
            category_counts[cat] = category_counts.get(cat, 0) + 1
    category_html = ""
    if category_counts:
        cat_rows = "".join(
            f"<tr><td>{html.escape(cat)}</td><td>{count}</td></tr>"
            for cat, count in sorted(category_counts.items(), key=lambda kv: -kv[1])[:10]
        )
        category_html = (
            "<h4>Top categories</h4>"
            '<div class="table-view"><table>'
            "<thead><tr><th>Category</th><th>Count</th></tr></thead>"
            f"<tbody>{cat_rows}</tbody></table></div>"
        )

    # Per-repo finding density
    repo_counts: dict[str, int] = {}
    for f in findings:
        repo = f.get("repo", "unknown")
        repo_counts[repo] = repo_counts.get(repo, 0) + 1
    repo_rows = "".join(
        f"<tr><td>{html.escape(repo)}</td><td>{count}</td></tr>"
        for repo, count in sorted(repo_counts.items(), key=lambda kv: -kv[1])
    )
    repo_table = (
        "<h4>By repo</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Repo</th><th>Findings</th></tr></thead>"
        f"<tbody>{repo_rows}</tbody></table></div>"
    )

    total = len(findings)
    blockers = sum(1 for f in findings if f.get("merge_impact") == "blocker")
    return (
        f'<section class="chart"><h3>Code Review Findings</h3>'
        f'<p class="note">{total} findings total, {blockers} blockers. '
        f"Source: akira-scan + SANYI, persisted per review run.</p>"
        f"{severity_table}{source_table}{recurrence_html}{category_html}{repo_table}"
        f"</section>"
    )


_SEVERITY_ORDER = {"blocker": 0, "important": 1, "question": 2, "suggestion": 3, "nit": 4}
_SEVERITY_COLOR = {"blocker": "var(--bad)", "important": "var(--warn)", "nit": "var(--text-3)"}
_REVIEW_ROW_CAP = 20


def _sev_style(sev: str) -> str:
    color = _SEVERITY_COLOR.get(sev)
    return f' style="color:{color}"' if color else ""


def _review_row(f: dict) -> str:
    where = f"{f.get('repo', '?')} {f.get('issue', '')}".strip()
    title = html.escape(f.get("title", "?"))
    file, line = f.get("file", ""), f.get("line", 0)
    if file and file != "n/a":
        loc = html.escape(file.rsplit("/", 1)[-1] + (f":{line}" if line else ""))
        title += f' <span style="color:var(--text-3)">({loc})</span>'
    sev = f.get("severity", "unknown")
    return (
        f"<tr><td>{html.escape(where)}</td><td>{title}</td>"
        f"<td>{html.escape(f.get('category', ''))}</td>"
        f"<td{_sev_style(sev)}>{html.escape(sev)}</td></tr>"
    )


def render_review_card(findings: list[dict]) -> str:
    """Render the review-findings card for the canonical guacamayo dashboard.

    Targets dashboard.html's hand-maintained idiom (card / card-note /
    stat-row / repo-table), unlike ``_render_review_findings`` which renders this
    repo's aggregate-dashboard chart idiom. Keyed to the review-findings.jsonl
    schema: date, repo, issue, file, line, category, severity, title.

    Step 8: findings are grouped by repo, time-descending within each repo.
    Severity is a sort key within each repo group (not the primary grouping).
    The `source` field is consumed when present (F8 full-schema rows) and
    degraded gracefully for older rows without it.
    """
    if not findings:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Review findings</div>\n'
            '      <p class="card-note">No review findings yet. Run <code>/code-review</code> '
            "or <code>/workflow-review</code> to populate.</p>\n"
            "    </div>"
        )

    sev_counts: dict[str, int] = {}
    for f in findings:
        sev = f.get("severity", "unknown")
        sev_counts[sev] = sev_counts.get(sev, 0) + 1
    stats = "".join(
        f'<div class="stat"><span class="value"{_sev_style(sev)}>{count}</span>'
        f'<span class="label">{html.escape(sev)}</span></div>'
        for sev, count in sorted(sev_counts.items(), key=lambda kv: _SEVERITY_ORDER.get(kv[0], 9))
    )

    # Step 8: group by repo, sort repos by most-recent finding date descending,
    # then within each repo sort by (severity, date descending).
    by_repo: dict[str, list[dict]] = {}
    for f in findings:
        by_repo.setdefault(f.get("repo", "unknown"), []).append(f)
    repo_order = sorted(
        by_repo,
        key=lambda r: max((f.get("date", "") for f in by_repo[r]), default=""),
        reverse=True,
    )

    rows_rendered = 0
    repo_sections = []
    for repo in repo_order:
        repo_findings = sorted(
            by_repo[repo],
            key=lambda f: (
                _SEVERITY_ORDER.get(f.get("severity", ""), 9),
                -(f.get("date") or "").__len__(),
            ),
        )
        # Sort time-descending within same severity
        repo_findings = sorted(
            by_repo[repo],
            key=lambda f: (_SEVERITY_ORDER.get(f.get("severity", ""), 9), f.get("date", "")),
        )
        repo_rows = ""
        for f in repo_findings:
            if rows_rendered >= _REVIEW_ROW_CAP:
                break
            repo_rows += _review_row(f)
            rows_rendered += 1
        if repo_rows:
            source_tag = ""
            # Consume `source` field (F8) when present on any finding in this repo
            sources = {f.get("source") for f in repo_findings if f.get("source")}
            if sources:
                source_tag = (
                    f' <span style="font-size:10px;color:var(--text-3)">'
                    f"[{html.escape(', '.join(sorted(sources)))}]</span>"
                )
            repo_sections.append(
                f'<tr><td colspan="4" style="padding-top:10px;font-weight:600;'
                f'font-size:12px;color:var(--text-secondary)">'
                f"{html.escape(repo)}{source_tag}</td></tr>"
                f"{repo_rows}"
            )

    dates = sorted(f.get("date", "") for f in findings if f.get("date"))
    latest = dates[-1] if dates else "?"
    targets = {(f.get("repo", "?"), f.get("issue", "?")) for f in findings}
    note = (
        f"{len(findings)} findings across {len(targets)} review targets, "
        f"{len(by_repo)} repos. Latest run: {html.escape(latest)}."
    )

    cap_note = ""
    if len(findings) > _REVIEW_ROW_CAP:
        cap_note = (
            '\n      <p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
            f"Showing {_REVIEW_ROW_CAP} of {len(findings)} by severity; "
            "full list in review-findings.jsonl.</p>"
        )

    return (
        '<div class="card">\n'
        '      <div class="card-title">Review findings</div>\n'
        f'      <p class="card-note">{note}</p>\n'
        f'      <div class="stat-row" style="margin-bottom:16px">{stats}</div>\n'
        '      <div class="overflow-x">\n'
        '      <table class="repo-table">\n'
        "        <thead><tr><th>Repo / issue</th><th>Finding</th><th>Category</th><th>Severity</th></tr></thead>\n"
        f"        <tbody>{''.join(repo_sections)}</tbody>\n"
        "      </table>\n"
        f"      </div>{cap_note}\n"
        "    </div>"
    )


def patch_review_findings(dashboard: Path, findings: list[dict]) -> bool:
    """Regenerate the review card between REVIEW-FINDINGS markers, in place.

    The canonical dashboard is hand-maintained; only the marked region is
    cartographer-owned. Returns False without writing when the file or either
    marker is missing, so a moved marker never silently truncates the page.
    """
    if not dashboard.exists():
        log.warning("dashboard.review_patch_missing_file", path=str(dashboard))
        return False
    text = dashboard.read_text(encoding="utf-8")
    start = text.find(REVIEW_CARD_START)
    open_end = text.find("-->", start) if start != -1 else -1
    end = text.find(REVIEW_CARD_END, open_end + 3) if open_end != -1 else -1
    if end == -1:
        log.warning("dashboard.review_patch_missing_markers", path=str(dashboard))
        return False
    patched = text[: open_end + 3] + "\n    " + render_review_card(findings) + "\n    " + text[end:]
    write_text_atomic(dashboard, patched)
    return True


def render_friction_regroup_card(store: Path) -> str:
    """Render the friction three-group regroup card for the canonical guacamayo dashboard.

    Step 9: prompt-eng / loop-eng / harness-eng grouping. Each metric becomes a
    compact inline stat with sparkline, so all three groups fit without scrolling.
    """

    def _inline_metric(metric: str, title: str, unit: str, label_hint: str) -> str:
        series = build_series(metric, store)
        if not series.points:
            return (
                f'<div style="margin-bottom:8px">'
                f'<span style="font-size:12px;font-weight:600">{html.escape(title)}</span> '
                f'<span style="color:var(--text-3);font-size:11px">no data</span></div>'
            )
        latest = series.points[-1]
        svg = _svg_line(series.points, "var(--s1)", height=60, unit=unit)
        # GUA-137: the shared 7-day component sits beside the headline number as
        # a trailing-window read. The 60px chart below it covers the full window,
        # so this is a different span of the same metric, not a second copy.
        spark = _sparkline_svg(series.points[-7:], unit=unit)
        return (
            f'<div style="margin-bottom:12px">'
            f'<div style="font-size:12px;font-weight:600;margin-bottom:2px">{html.escape(title)}</div>'
            f'<span style="font-size:18px;font-weight:600">{html.escape(_fmt_value(latest.value, unit))}</span>'
            f'<span style="color:var(--text-3);font-size:11px;margin-left:6px">{html.escape(label_hint)}</span>'
            f'<span class="trend-cell" style="margin-left:6px">{spark}</span>'
            f"{svg}</div>"
        )

    def _hint(note: str, limit: int = 40) -> str:
        if len(note) <= limit:
            return note
        cut = note[:limit].rsplit(" ", 1)[0].rstrip()
        return f"{cut}…" if cut else f"{note[:limit]}…"

    prompt_eng = "".join(
        _inline_metric(metric, title, unit, _hint(note))
        for metric, title, note, _prov, unit in _FRICTION_PROMPT_ENG
    )
    loop_eng = "".join(
        _inline_metric(metric, title, unit, _hint(note))
        for metric, title, note, _prov, unit in _FRICTION_LOOP_ENG
    )
    harness_eng = "".join(
        _inline_metric(metric, title, unit, _hint(note))
        for metric, title, note, _prov, unit in _FRICTION_HARNESS_ENG
    )
    return (
        '<div class="card">\n'
        '      <div class="card-title">Friction &amp; Quality (regrouped)</div>\n'
        '      <p class="card-note">Metrics regrouped by engineering layer: '
        "<strong>Prompt-eng</strong> (capability signals, higher = better), "
        "<strong>Loop-eng</strong> (true friction, lower = better), "
        "<strong>Harness-eng</strong> (infrastructure health).</p>\n"
        '      <div class="card-row">\n'
        '        <div class="card" style="flex:1">\n'
        '          <div class="card-title">Prompt-eng</div>\n'
        '          <p class="card-note" style="color:var(--good)">Does reasoning work? '
        "Higher is better.</p>\n"
        f"          {prompt_eng}\n"
        "        </div>\n"
        '        <div class="card" style="flex:1">\n'
        '          <div class="card-title">Loop-eng</div>\n'
        '          <p class="card-note" style="color:var(--bad)">Does workflow repeat? '
        "Lower is better.</p>\n"
        f"          {loop_eng}\n"
        f'          <p style="font-size:11px;color:var(--text-3)">Rework cycles: '
        f"Not yet captured (message-pair analysis, Tier 3).</p>\n"
        "        </div>\n"
        '        <div class="card" style="flex:1">\n'
        '          <div class="card-title">Harness-eng</div>\n'
        '          <p class="card-note">Does infrastructure hold?</p>\n'
        f"          {harness_eng}\n"
        "        </div>\n"
        "      </div>\n"
        "    </div>"
    )


def patch_friction_regroup_card(dashboard: Path, store: Path) -> bool:
    """Regenerate the friction regroup card between FRICTION-REGROUP markers, in place."""
    return _patch_marker_region(
        dashboard,
        FRICTION_REGROUP_CARD_START,
        FRICTION_REGROUP_CARD_END,
        render_friction_regroup_card(store),
    )


def render_review_findings_region(findings: list[dict] | None) -> str:
    """Return the injectable HTML for the REVIEW-FINDINGS marker region."""
    return _render_review_findings(findings)


def _render_eval_results(results: list[dict] | None) -> str:
    """Render the SKILL-EVALS marker region from eval-results.jsonl rows.

    Three tables:
      1. Summary by repo — pass / fail / skip counts per repo.
      2. Summary by skill — pass / fail / skip counts per skill (across repos).
      3. Run dates present in the data (time dimension).

    All counts are aggregated from whatever dates exist; the trend across
    multiple dates cannot be verified until >=2 distinct run dates exist
    (first additional run expected 2026-08-03).
    """
    if not results:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Skill evals</div>\n'
            '      <p class="card-note">No eval results yet. Run '
            "<code>guacamayo/scripts/eval-runner.sh</code> to populate "
            "<code>.sounding/eval-results.jsonl</code>.</p>\n"
            "    </div>"
        )

    # Aggregate by repo
    repo_stats: dict[str, dict[str, int]] = {}
    for r in results:
        repo = r.get("repo", "unknown")
        status = r.get("status", "unknown")
        repo_stats.setdefault(repo, {"pass": 0, "fail": 0, "skip": 0})
        if status in repo_stats[repo]:
            repo_stats[repo][status] += 1
        else:
            repo_stats[repo].setdefault(status, 0)
            repo_stats[repo][status] += 1

    # Aggregate by skill (repo/skill pair → then roll up to skill name)
    skill_stats: dict[str, dict[str, int]] = {}
    for r in results:
        skill = r.get("skill", "unknown")
        status = r.get("status", "unknown")
        skill_stats.setdefault(skill, {"pass": 0, "fail": 0, "skip": 0})
        if status in skill_stats[skill]:
            skill_stats[skill][status] += 1
        else:
            skill_stats[skill].setdefault(status, 0)
            skill_stats[skill][status] += 1

    # Run dates (time dimension)
    run_dates = sorted({r.get("date", "")[:10] for r in results if r.get("date")})

    total = len(results)
    total_pass = sum(r.get("status") == "pass" for r in results)
    total_fail = sum(r.get("status") == "fail" for r in results)
    total_skip = sum(r.get("status") == "skip" for r in results)

    # Repo table rows — sorted by repo name
    repo_rows = "".join(
        f"<tr>"
        f"<td>{html.escape(repo)}</td>"
        f"<td style='color:var(--success,#2a7d4f)'>{stats.get('pass', 0)}</td>"
        f"<td style='color:var(--danger,#c0392b)'>{stats.get('fail', 0)}</td>"
        f"<td style='color:var(--text-3)'>{stats.get('skip', 0)}</td>"
        f"</tr>"
        for repo, stats in sorted(repo_stats.items())
    )
    repo_table = (
        "<h4>By repo</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Repo</th><th>Pass</th><th>Fail</th><th>Skip</th></tr></thead>"
        f"<tbody>{repo_rows}</tbody></table></div>"
    )

    # Skill table rows — sorted by fail desc, then pass desc
    def _skill_sort_key(kv: tuple[str, dict[str, int]]) -> tuple[int, int, str]:
        _, s = kv
        return (-s.get("fail", 0), -s.get("pass", 0), kv[0])

    skill_rows = "".join(
        f"<tr>"
        f"<td>{html.escape(skill)}</td>"
        f"<td style='color:var(--success,#2a7d4f)'>{stats.get('pass', 0)}</td>"
        f"<td style='color:var(--danger,#c0392b)'>{stats.get('fail', 0)}</td>"
        f"<td style='color:var(--text-3)'>{stats.get('skip', 0)}</td>"
        f"</tr>"
        for skill, stats in sorted(skill_stats.items(), key=_skill_sort_key)
    )
    skill_table = (
        "<h4>By skill</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Skill</th><th>Pass</th><th>Fail</th><th>Skip</th></tr></thead>"
        f"<tbody>{skill_rows}</tbody></table></div>"
    )

    # Time dimension — dates present in data
    dates_note = (
        f"Run dates: {html.escape(', '.join(run_dates))}. "
        f"Trend across multiple dates requires &ge;2 distinct run dates "
        f"(next expected 2026-08-03)."
        if len(run_dates) < 2
        else f"Run dates ({len(run_dates)}): {html.escape(', '.join(run_dates))}."
    )

    return (
        '<div class="card">\n'
        '      <div class="card-title">Skill evals</div>\n'
        f'      <p class="card-note">{total} cases: {total_pass} pass, '
        f"{total_fail} fail, {total_skip} skip. "
        f"Source: <code>guacamayo/.sounding/eval-results.jsonl</code> "
        f"(written by <code>scripts/eval-runner.sh</code>).</p>\n"
        f"      {repo_table}\n"
        f"      {skill_table}\n"
        f'      <p style="font-size:11px;color:var(--text-3);margin-top:8px">'
        f"{dates_note}</p>\n"
        "    </div>"
    )


def render_eval_results_region(results: list[dict] | None) -> str:
    """Return the injectable HTML for the SKILL-EVALS marker region."""
    return _render_eval_results(results)


# ---------------------------------------------------------------------------
# Workflow loop (LIB #91) — plan-doc Status vs. issue workflow label
# ---------------------------------------------------------------------------


def _render_loop(docs: list[PlanDoc] | None, issues: list[dict[str, Any]] | None) -> str:
    """Render the LOOP marker region: where work sits, and where the two records disagree.

    Two distributions are shown side by side rather than merged, because they are not
    two views of one number: most plan docs carry no issue reference at all (35 of 126
    have an `Issue:` line, measured 2026-08-02). Merging them would imply a join that
    does not exist. Coverage is stated instead, so a small drift count reads as "few
    disagreements among the joinable ones", not "the loop is healthy".
    """
    docs = docs or []
    issues = issues or []
    if not docs and not issues:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Workflow loop</div>\n'
            '      <p class="card-note">No plan docs or issues collected. '
            "Plan docs are read from <code>~/workspace/*/.claude/docs/plans/</code>; "
            "issues need <code>gh</code> on PATH.</p>\n"
            "    </div>"
        )

    statuses = status_counts(docs)
    labels = label_counts(issues)
    drifts = detect_drift(docs, issues)
    bad = non_conforming(docs)
    joinable = sum(1 for d in docs if d.issue is not None)

    status_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{count}</td></tr>" for name, count in statuses.items()
    )
    status_table = (
        "<h4>Plan docs by Status</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Status</th><th>Docs</th></tr></thead>"
        f"<tbody>{status_rows}</tbody></table></div>"
    )

    label_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{count}</td></tr>" for name, count in labels.items()
    )
    label_table = (
        "<h4>Open issues by workflow label</h4>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Label</th><th>Issues</th></tr></thead>"
        f"<tbody>{label_rows}</tbody></table></div>"
    )

    if drifts:
        drift_rows = "".join(
            f"<tr>"
            f"<td>{html.escape(d.repo)}</td>"
            f"<td>#{d.issue}</td>"
            f"<td>{html.escape(d.status)}</td>"
            f"<td>{html.escape(d.label)}</td>"
            f"<td>{html.escape(d.reason)}</td>"
            f"</tr>"
            for d in sorted(drifts, key=lambda x: (x.repo, x.issue))
        )
        drift_table = (
            f"<h4>Drift ({len(drifts)})</h4>"
            '<div class="table-view"><table>'
            "<thead><tr><th>Repo</th><th>Issue</th><th>Plan Status</th>"
            "<th>Issue label</th><th>Disagreement</th></tr></thead>"
            f"<tbody>{drift_rows}</tbody></table></div>"
        )
    else:
        drift_table = (
            "<h4>Drift (0)</h4>"
            '<p class="card-note">No plan/issue disagreements among the joinable docs.</p>'
        )

    if bad:
        bad_rows = "".join(
            f"<tr><td>{html.escape(d.repo)}</td>"
            f"<td>{html.escape(Path(d.path).name)}</td>"
            f"<td>{html.escape(d.problem)}</td></tr>"
            for d in sorted(bad, key=lambda x: (x.repo, x.path))
        )
        bad_table = (
            f"<h4>Non-conforming Status ({len(bad)})</h4>"
            '<div class="table-view"><table>'
            "<thead><tr><th>Repo</th><th>Doc</th><th>Why the hook would reject it</th></tr></thead>"
            f"<tbody>{bad_rows}</tbody></table></div>"
        )
    else:
        bad_table = ""

    return (
        '<div class="card">\n'
        '      <div class="card-title">Workflow loop</div>\n'
        f'      <p class="card-note">{len(docs)} plan docs, {joinable} carrying an issue '
        f"reference ({joinable * 100 // len(docs) if docs else 0}% joinable); "
        f"{len(issues)} issues collected. Drift is only detectable on the joinable "
        f"subset — the rest are unreported, not clean.</p>\n"
        f"      {status_table}\n"
        f"      {label_table}\n"
        f"      {drift_table}\n"
        f"      {bad_table}\n"
        "    </div>"
    )


def render_loop_region(docs: list[PlanDoc] | None, issues: list[dict[str, Any]] | None) -> str:
    """Return the injectable HTML for the LOOP marker region."""
    return _render_loop(docs, issues)


def _render_automated_actions(records: list[dict[str, Any]] | None) -> str:
    """Render the AUTOMATED-ACTIONS marker region from actions.jsonl rows.

    Per action type: proposed, accepted, rejected, auto-acted, declined counts
    and acceptance rate. Every tile states the row count it was computed from
    (denominator convention — "Metric fences", GUA-119 Step 8).

    Empty/missing log renders "no automated actions" — never a fabricated rate.
    """
    if not records:
        return (
            '<section class="chart"><h3>Automated actions</h3>'
            '<p class="note">No automated actions yet. The actions log is written '
            "by the board tick (auto-mutations + retro spawns) and by "
            "<code>/meta-wake</code> (accept/reject decisions). "
            "File: <code>.sounding/telemetry/actions.jsonl</code>.</p>"
            "</section>"
        )

    total = len(records)

    # Per action type: bucket outcomes
    by_type: dict[str, dict[str, int]] = {}
    for rec in records:
        action = rec.get("action", "unknown")
        outcome = rec.get("outcome", "unknown")
        by_type.setdefault(action, {})
        by_type[action][outcome] = by_type[action].get(outcome, 0) + 1

    # Outcome vocabulary — map to display buckets
    # "acted" = auto-mutation ran; "accepted"/"rejected"/"deferred" = human decision;
    # "declined" = guard refused to act; "failed" = tried to act and could not.
    _POSITIVE = frozenset({"acted", "accepted"})
    _NEGATIVE = frozenset({"declined", "rejected", "failed"})
    _NEUTRAL = frozenset({"deferred"})

    rows_html = ""
    for action_type in sorted(by_type):
        counts = by_type[action_type]
        positive = sum(counts.get(o, 0) for o in _POSITIVE)
        negative = sum(counts.get(o, 0) for o in _NEGATIVE)
        neutral = sum(counts.get(o, 0) for o in _NEUTRAL)
        row_total = sum(counts.values())
        decidable = positive + negative  # excludes deferred
        rate_str = f"{positive * 100 // decidable}%" if decidable else "—"
        rows_html += (
            f"<tr>"
            f"<td>{html.escape(action_type)}</td>"
            f"<td>{positive}</td>"
            f"<td>{negative}</td>"
            f"<td>{neutral}</td>"
            f"<td>{rate_str}</td>"
            f"<td>{row_total}</td>"
            f"</tr>"
        )

    return (
        '<section class="chart"><h3>Automated actions</h3>'
        f'<p class="note">Computed from {total} total records '
        f"in <code>.sounding/telemetry/actions.jsonl</code>. "
        f"Acceptance rate = acted+accepted / (acted+accepted+declined+rejected+failed); "
        f"deferred records excluded from rate denominator.</p>"
        f'<div class="table-view"><table>'
        f"<tr><th>Action type</th><th>Acted / Accepted</th><th>Declined / Rejected / Failed</th>"
        f"<th>Deferred</th><th>Acceptance rate</th><th>Total (n)</th></tr>"
        f"{rows_html}"
        f"</table></div>"
        f"</section>"
    )


def render_automated_actions_region(records: list[dict[str, Any]] | None) -> str:
    """Return the injectable HTML for the AUTOMATED-ACTIONS marker region."""
    return _render_automated_actions(records)

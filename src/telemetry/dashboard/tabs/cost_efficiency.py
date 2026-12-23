"""Cost & Efficiency tab: the windowed cost panel, repo effort and workspace totals, and weekly cost and commits by repo."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from telemetry.dashboard.charts import (
    _dual_chart_svg,
)
from telemetry.dashboard.series import (
    JULY_BOUNDARY,
    Point,
    _iso_week,
    _percentile,
    _work_sessions,
)
from telemetry.dashboard.sources import (
    _private_repos,
)
from telemetry.dashboard.style import (
    _fmt_value,
    _kpi,
    _windowed_region,
)
from telemetry.factstore import (
    read_all,
)
from telemetry.gitstore import read_git_activity, read_prs


def weekly_cost_by_repo(store: Path) -> tuple[dict[str, dict[str, float]], float, float]:
    """Weekly cost_units per repo, July-forward only.

    Cost is split across the repos a session actually worked in, weighted by how
    many records ran under each `cwd` (`session_repos`). A session that spent 90%
    of its records in one repo contributes 90% of its cost there -- 22% of
    sessions touch more than one repo, so assigning the whole session to a single
    winner would misattribute real spend.

    July-forward only (JULY_ONLY_METRICS): `session_repos` is derived from JSONL
    `cwd` records, which the note era never captured. A pre-July point would plot
    the absence of transcripts, not a quiet week.

    Returns (weekly, attributed_cost, total_cost). The two totals are what the
    panel needs to state its own coverage rather than implying it is complete.
    """
    weekly: dict[str, dict[str, float]] = {}
    attributed = 0.0
    total = 0.0
    for row in _work_sessions(read_all(store)):
        day = str(row.get("date") or "")
        if day < JULY_BOUNDARY:
            continue
        cost = float(row.get("cost_units") or 0.0)
        total += cost
        try:
            repos: dict[str, int] = json.loads(row.get("session_repos") or "{}")
        except (json.JSONDecodeError, TypeError):
            repos = {}
        if not repos:
            continue
        attributed += cost
        records = sum(repos.values())
        week = _iso_week(day)
        for repo, count in repos.items():
            bucket = weekly.setdefault(repo, {})
            bucket[week] = bucket.get(week, 0.0) + cost * count / records
    return weekly, attributed, total


def weekly_commits_by_repo(store: Path) -> dict[str, dict[str, float]]:
    """Weekly human (non-bot) commits per repo, July-forward only.

    Same window as `weekly_cost_by_repo` so the two panels sit on one x-axis.
    Bot commits are excluded, not pooled -- see gitstore.ATTRIBUTION.
    """
    weekly: dict[str, dict[str, float]] = {}
    for row in read_git_activity(store):
        day = str(row.get("date") or "")
        if day < JULY_BOUNDARY:
            continue
        human = int(row.get("commits") or 0) - int(row.get("commits_bot") or 0)
        if human <= 0:
            continue
        bucket = weekly.setdefault(str(row["repo"]), {})
        week = _iso_week(day)
        bucket[week] = bucket.get(week, 0.0) + human
    return weekly


def _cost_efficiency_panel(rows: list[dict[str, Any]], store: Path, cutoff: str | None) -> str:
    """Cost & Efficiency: headline KPIs + the 3x2 token/cost/cache chart grid.

    Split from Session Health (2026-08-19): the six token charts answer "where did
    effort go", which is this tab's question. Session Health keeps the behavioural
    half (profile, parallelism, duration, friction). Workspace totals moved here
    too — what the effort landed against belongs next to the effort. Both panels
    still run through `_windowed_region`, so the window toggle drives them
    independently.
    """
    if not rows:
        return '<p class="empty">No sessions in this window.</p>'

    n = len(rows)
    total_cost = sum(float(r.get("cost_units") or 0) for r in rows)
    dates = {str(r["date"]) for r in rows}
    turns_total = sum(int(r.get("human_turns") or 0) for r in rows)

    headline = "".join(
        [
            _kpi(
                "Total cost units",
                f"{total_cost / 1e9:,.2f}B",
                "usage_cost_units",
                "accent-left",
            ),
            _kpi("Sessions", f"{n:,}", f"{len(dates)} active days", "accent-teal"),
            _kpi(
                "Turns / day",
                f"{turns_total / len(dates):,.0f}" if dates else "\u2014",
                f"{turns_total:,} total",
                "accent-blue",
            ),
        ]
    )

    # Build daily aggregates
    by_day: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        d = str(r["date"])
        day = by_day.setdefault(d, {"cost": [], "cache": [], "out": [], "in": [], "compact": []})
        day["cost"].append(float(r.get("cost_units") or 0))
        inp = float(r.get("input_tokens") or 0) + float(r.get("cache_read_tokens") or 0)
        day["in"].append(inp)
        day["out"].append(float(r.get("output_tokens") or 0))
        reads = float(r.get("cache_read_tokens") or 0)
        writes = float(r.get("cache_write_tokens") or 0)
        fresh = float(r.get("input_tokens") or 0)
        total_in = reads + writes + fresh
        day["cache"].append(reads / total_in * 100 if total_in else 0.0)
        day["compact"].append(1.0 if r.get("compacted") else 0.0)

    sorted_days = sorted(by_day.keys())

    def _pts(key: str, agg: str) -> list[Point]:
        result = []
        for d in sorted_days:
            vals = by_day[d][key]
            if not vals:
                continue
            if agg == "p50":
                v = _percentile(vals, 50)
            elif agg == "p90":
                v = _percentile(vals, 90)
            elif agg == "sum":
                v = sum(vals)
            elif agg == "mean":
                v = sum(vals) / len(vals)
            elif agg == "pct":
                v = sum(vals) / len(vals) * 100  # fraction → %
            else:
                v = sum(vals) / len(vals)
            result.append(Point(date=d, value=v, regime="", n=len(vals)))
        return result

    def _chart(
        title: str,
        note: str,
        p50: list[Point],
        p90: list[Point],
        c1: str,
        c2: str,
        unit: str,
        threshold: float | None = None,
        thresh_label: str = "",
    ) -> str:
        if not p50 and not p90:
            return (
                f'<div class="card" style="flex:1"><div class="card-title">{title}</div>'
                f'<p class="empty">No data</p></div>'
            )
        ref = p50 or p90
        vals = [p.value for p in ref]
        med = _percentile(vals, 50) if vals else 0.0
        tail = _percentile(vals, 90) if vals else 0.0
        # Check threshold breach
        breach = ""
        if threshold is not None and ref:
            last_3 = [p.value for p in ref[-3:]]
            avg_recent = sum(last_3) / len(last_3) if last_3 else 0.0
            if (unit == "pct" and avg_recent < threshold) or (
                unit != "pct" and avg_recent > threshold
            ):
                breach = (
                    f'<p class="dist-flag bad" style="margin-top:6px">'
                    f"Recent average ({_fmt_value(avg_recent, unit)}) "
                    f"{'below' if unit == 'pct' else 'above'} threshold "
                    f"({_fmt_value(threshold, unit)})</p>"
                )
        chart = _dual_chart_svg(
            p50,
            p90,
            c1,
            c2,
            width=420,
            height=140,
            unit=unit,
            threshold=threshold,
            threshold_label=thresh_label,
        )
        return (
            f'<div class="card" style="flex:1"><div class="card-title">{title}</div>'
            f'<p class="card-note">{note}</p>'
            f'<div class="mini-stats" style="margin-bottom:6px">'
            f'<div><b style="color:{c1}">{_fmt_value(med, unit)}</b><span>p50</span></div>'
            f'<div><b style="color:{c2}">{_fmt_value(tail, unit)}</b><span>p90</span></div>'
            f"<div><b>{len(ref)}</b><span>days</span></div></div>"
            f'<div class="chart-wrap" style="height:140px">{chart}</div>'
            f"{breach}</div>"
        )

    return (
        f'<div class="ikpi-grid four" style="grid-template-columns:repeat(3,1fr)">{headline}</div>\n'
        # Row 1: cost + cache
        '<div class="card-row">'
        + _chart(
            "Cost per session",
            "Lower is better. Solid = p50, dashed = p90.",
            _pts("cost", "p50"),
            _pts("cost", "p90"),
            "var(--s1)",
            "var(--s2)",
            "cost",
        )
        + _chart(
            "Cache hit rate",
            "Higher is better. Below 95% = context churn.",
            _pts("cache", "mean"),
            [],
            "var(--good)",
            "var(--good)",
            "pct",
            threshold=95.0,
            thresh_label="95%",
        )
        + "</div>\n"
        # Row 2: output tokens
        '<div class="card-row">'
        + _chart(
            "Output tokens / session",
            "Output bills 5\u00d7 input. Solid = p50, dashed = p90.",
            _pts("out", "p50"),
            _pts("out", "p90"),
            "var(--s2)",
            "var(--s4)",
            "tokens",
        )
        + _chart(
            "Output tokens / day",
            "Daily output volume. Dashed threshold = p90 day (heavy).",
            _pts("out", "sum"),
            [],
            "var(--s2)",
            "var(--s2)",
            "tokens",
            threshold=(
                _percentile(
                    [sum(by_day[d]["out"]) for d in sorted_days if by_day[d]["out"]],
                    90,
                )
                if len(sorted_days) > 2
                else None
            ),
            thresh_label="p90 day",
        )
        + "</div>\n"
        # Row 3: input tokens
        '<div class="card-row">'
        + _chart(
            "Input tokens / session",
            "Fresh input + cache reads. Solid = p50, dashed = p90.",
            _pts("in", "p50"),
            _pts("in", "p90"),
            "var(--s3)",
            "var(--s4)",
            "tokens",
        )
        + _chart(
            "Input tokens / day",
            "Daily intake. Dashed threshold = p90 day.",
            _pts("in", "sum"),
            [],
            "var(--s3)",
            "var(--s3)",
            "tokens",
            threshold=(
                _percentile(
                    [sum(by_day[d]["in"]) for d in sorted_days if by_day[d]["in"]],
                    90,
                )
                if len(sorted_days) > 2
                else None
            ),
            thresh_label="p90 day",
        )
        + "</div>\n"
        + _repo_totals_card(store, cutoff)
        + _repo_effort_card(store, cutoff)
    )


def _repo_effort_card(store: Path, cutoff: str | None) -> str:
    """Session cost and landed commits per repo, windowed to the panel's cutoff.

    Was a hand-written static table frozen at "since Jul 15" (2026-08-19); made
    windowed so the Cost & Efficiency toggle drives it like every other panel.

    Cost is split across the repos a session worked in, weighted by records under
    each `cwd` — 22% of sessions touch more than one, so assigning a whole session
    to a single winner would misattribute real spend.

    The cost column is July-forward regardless of the window: `session_repos` is
    derived from JSONL `cwd` records the note era never captured, so a 90d or
    all-time window cannot extend it earlier (JULY_ONLY_METRICS). Commits carry no
    such fence, so the card states the effective cost floor rather than implying
    the two columns cover the same span.

    Deliberately NOT divided: Ramsey commits, always, so a cost-per-commit ratio
    would read as Claude-authored output (see gitstore.ATTRIBUTION).
    """
    floor = max(cutoff or JULY_BOUNDARY, JULY_BOUNDARY)

    cost_by_repo: dict[str, float] = {}
    attributed = 0.0
    total = 0.0
    for row in _work_sessions(read_all(store)):
        day = str(row.get("date") or "")
        if day < floor:
            continue
        cost = float(row.get("cost_units") or 0.0)
        total += cost
        try:
            repos: dict[str, int] = json.loads(row.get("session_repos") or "{}")
        except (json.JSONDecodeError, TypeError):
            repos = {}
        if not repos:
            continue
        attributed += cost
        records = sum(repos.values())
        for repo, count in repos.items():
            cost_by_repo[repo] = cost_by_repo.get(repo, 0.0) + cost * count / records

    commits_by_repo: dict[str, int] = {}
    for row in read_git_activity(store):
        day = str(row.get("date") or "")
        if cutoff is not None and day < cutoff:
            continue
        human = int(row.get("commits") or 0) - int(row.get("commits_bot") or 0)
        if human <= 0:
            continue
        commits_by_repo[str(row["repo"])] = commits_by_repo.get(str(row["repo"]), 0) + human

    # Private repos are dropped after the totals are summed: their spend still counts as
    # attributed, but no row, name or bar is rendered for them.
    for name in _private_repos():
        cost_by_repo.pop(name, None)
        commits_by_repo.pop(name, None)

    if not cost_by_repo and not commits_by_repo:
        return ""

    # Repos with 10 or fewer commits in the window are omitted, matching the
    # static table this replaced: a repo touched once or twice adds a row of
    # noise without changing the effort picture.
    repos = sorted(
        (r for r in set(cost_by_repo) | set(commits_by_repo) if commits_by_repo.get(r, 0) > 10),
        # Name breaks ties: the candidates come from a set, so equal-cost repos
        # would otherwise change order from one render to the next.
        key=lambda r: (-cost_by_repo.get(r, 0.0), r),
    )
    if not repos:
        return ""
    top = max((cost_by_repo.get(r, 0.0) for r in repos), default=0.0)

    rows_html = "".join(
        f"<tr><td>{html.escape(r)}</td>"
        f"<td>{cost_by_repo.get(r, 0.0) / 1e6:,.1f}M</td>"
        f'<td class="bar-cell"><div class="repo-bar" style="width:'
        f'{(cost_by_repo.get(r, 0.0) / top * 100) if top else 0:.0f}%"></div></td>'
        f"<td>{commits_by_repo.get(r, 0)}</td></tr>"
        for r in repos
    )

    unattributed = total - attributed
    share = (unattributed / total * 100) if total else 0.0
    fenced = floor != (cutoff or JULY_BOUNDARY) or cutoff is None or cutoff < JULY_BOUNDARY
    fence_note = (
        f" Cost is July-forward only (from {html.escape(JULY_BOUNDARY)}) — the note era "
        f"captured no <code>cwd</code> records — while commits span the full window, so "
        f"the two columns do not cover the same span."
        if fenced
        else ""
    )

    return (
        '<div class="card">'
        '<div class="card-title">Repo effort &amp; outcome</div>'
        '<p class="card-note">Session cost and landed commits per repo. These are '
        "<strong>deliberately not divided</strong> — Ramsey commits, so a cost-per-commit "
        "ratio would read as Claude-authored output.</p>"
        '<div class="overflow-x"><table class="repo-table">'
        '<thead><tr><th>Repo</th><th>Cost</th><th class="bar-cell"></th><th>Commits</th></tr></thead>'
        f"<tbody>{rows_html}</tbody></table></div>"
        f'<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        f"Repos with 10 or fewer commits in this window are omitted. "
        f"Cost split across repos by session cwd records. "
        f"{unattributed / 1e6:,.1f}M cost units ({share:.0f}%) ran at the workspace root and "
        f"name no repo — excluded rather than assigned to one. A repo with cost and zero "
        f"commits means spend without landed work, not a missing join.{fence_note}</p>"
        "</div>"
    )


def _repo_totals_card(store: Path, cutoff: str | None) -> str:
    """Workspace totals (commits, churn, PRs), windowed to the panel's cutoff.

    Rendered once per window panel so the Session Health toggle drives it. Git
    facts are per-day (git_activity) and per-PR (pull_requests), both dated, so
    the same cutoff that filters sessions filters these — no separate anchor.

    NOT a Claude-productivity metric and not joinable to a session: Ramsey
    commits, always, so the Co-Authored-By trailer is absent by policy and its
    absence means nothing (see gitstore.ATTRIBUTION). Read as workspace throughput.
    """
    activity = [r for r in read_git_activity(store) if cutoff is None or str(r["date"]) >= cutoff]
    prs = [
        p for p in read_prs(store) if cutoff is None or str(p.get("created_date") or "") >= cutoff
    ]
    if not activity and not prs:
        return ""

    commits = sum(r["commits"] for r in activity)
    bot = sum(r["commits_bot"] for r in activity)
    insertions = sum(r["insertions"] for r in activity)
    deletions = sum(r["deletions"] for r in activity)
    repos = len({r["repo"] for r in activity})
    human_prs = [p for p in prs if not p["is_bot"]]
    merged = sum(p["merged"] for p in human_prs)

    tiles = [
        (f"{commits - bot:,}", "human commits"),
        (f"{bot:,}", "bot commits"),
        (f"+{insertions:,}", "lines added"),
        (f"-{deletions:,}", "lines removed"),
        (f"{len(human_prs)}", "human PRs"),
        (f"{merged}", "PRs merged"),
        (f"{repos}", "active repos"),
    ]
    tile_html = "".join(
        f'<div class="stat"><span class="value">{html.escape(v)}</span>'
        f'<span class="label">{html.escape(label)}</span></div>'
        for v, label in tiles
    )
    span = "all time" if cutoff is None else f"since {html.escape(cutoff)}"
    return (
        '<div style="border-top:1px solid var(--border);margin:28px 0 20px"></div>\n'
        '<h3 style="font-size:15px;font-weight:600;margin-bottom:16px">Totals</h3>\n'
        '<div class="card">'
        f'<div class="card-title">Workspace totals ({span})</div>'
        '<p class="card-note">What landed in the repos over this window. Not joinable '
        "to a session &mdash; Ramsey commits, always, so read these as workspace "
        "throughput rather than Claude output.</p>"
        f'<div class="stat-row">{tile_html}</div>'
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        "Churn counts source files only &mdash; PDFs, notebooks, lockfiles, vendored "
        "course material and bundled plugin JS are excluded. PRs are counted by "
        "creation date.</p>"
        "</div>"
    )


def render_cost_efficiency_region(store: Path) -> str:
    """Windowed Cost & Efficiency region: the token/cost/cache chart grid."""
    return _windowed_region(store, _cost_efficiency_panel)

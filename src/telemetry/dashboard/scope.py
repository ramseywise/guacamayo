"""The scope line: which repos the session figures on a tab cover.

Every session is counted under one repo from `repos.toml`, or under Other when it ran
outside all of them (`telemetry.catalogue.primary_repo`). The line prints all the counts,
Other included, so a reader can see that the tab's figures are not one repo's.
"""

from __future__ import annotations

import html
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from telemetry.automated import KINDS, automated_kind
from telemetry.catalogue import OTHER, primary_repo, sessions_by_repo, skill_runs
from telemetry.dashboard.series import (
    GROUP_NO_EDITS,
    GROUP_TOOLING,
    _work_sessions,
    ran_stage_skill,
    session_group,
    session_groups,
)
from telemetry.factstore import read_all
from telemetry.repos import Repo, load_repos, repo_labels

RECENT_DAYS = 30


# What the session figures on each tab are, said in the last sentence of its scope line.
# The key is the first region on the tab; `registry.build_renderers` puts the line there.
SCOPE_TAILS: dict[str, str] = {
    "OVERVIEW-ACTIVITY": "The activity table below is per repo; the diagrams under it "
    "describe guacamayo.",
    "COST-EFFICIENCY": "The By repo table is the one split on this tab; every other tile "
    "covers all repos together and cannot be filtered.",
    "SESSION-CONTEXT": "The By repo table is the one split on this tab; every other tile "
    "covers all repos together and cannot be filtered.",
    "CONTEXT-HEALTH-KPI": "The By repo table is the one split on this tab; every other "
    "tile covers all repos together and cannot be filtered.",
    "PIPELINE-HEALTH": "The stage cards are guacamayo's own loop, which reads sessions "
    "from every repo; the table at the end of this block has one row per governed repo.",
    "MEASUREMENT-GAP": "Experiments are rows of guacamayo's tooling ledger; their metrics "
    "are scored on sessions from every repo.",
    "RETRO-LOOP": "Retro rounds and proposals are guacamayo's; the sessions they draw on "
    "come from every repo.",
}


def _excluded(captured: list[dict[str, Any]]) -> str:
    """The sentence that says how many captured sessions no figure counts, by kind."""
    kinds = Counter(automated_kind(row) for row in captured)
    total = sum(kinds[kind] for kind in KINDS)
    split = ", ".join(f"{kinds[kind]:,} {kind}" for kind in KINDS if kinds[kind])
    detail = f" ({split})" if split else ""
    return f"Excluded from every figure: {total:,} sessions no person ran{detail}."


def render_scope_line(
    store: Path,
    repos: tuple[Repo, ...] | None = None,
    today: str | None = None,
    tail: str = "Figures on this tab are not split by repo.",
) -> str:
    """One paragraph: repos covered, sessions counted, date range and last refresh.

    Work sessions are listed per registered repo and Other, all time and last 30 days. The
    store's other two session groups are counted beside them, because no tile includes them.
    Automated sessions, which `read_all` leaves out, are counted last by kind.
    """
    captured = read_all(store, include_automated=True)
    everything = [row for row in captured if automated_kind(row) is None]
    rows = _work_sessions(everything)
    if not rows:
        return ""
    repos = repos if repos is not None else load_repos()
    days = sorted(str(r.get("date") or "") for r in rows if r.get("date"))
    oldest, newest = days[0], days[-1]
    since = (date.fromisoformat(newest) - timedelta(days=RECENT_DAYS)).isoformat()
    total = sessions_by_repo(rows, repos)
    recent = sessions_by_repo(rows, repos, since=since)
    labels = repo_labels(repos)
    parts = []
    for name, count in total.items():
        label = "Other (no registered repo)" if name == OTHER else labels[name]
        parts.append(f"{html.escape(label)} {count:,} ({recent[name]:,})")
    groups = session_groups(everything)
    # A session that changed no file is not always idle: wake, insights and review runs
    # edit nothing. Counted here so the size of that group is not read as empty sessions.
    no_edits = [row for row in everything if session_group(row) == GROUP_NO_EDITS]
    ran_skill = sum(1 for row in no_edits if skill_runs(row))
    ran_stage = sum(1 for row in no_edits if ran_stage_skill(row))
    refreshed = f" Refreshed {html.escape(today)}." if today else ""
    return (
        '<p class="card-note scope-line"><b>Scope:</b> '
        f"{sum(total.values()):,} work sessions from {html.escape(oldest)} to "
        f"{html.escape(newest)} across {len(repos)} registered repos and Other, "
        f"{sum(recent.values()):,} in the last {RECENT_DAYS} days (in brackets). "
        f"{' \u00b7 '.join(parts)}. Sessions not counted in any tile: "
        f"{groups[GROUP_NO_EDITS]:,} with no edits ({ran_skill:,} of them ran a skill, {ran_stage:,} a scope, plan, build or review skill), "
        f"{groups[GROUP_TOOLING]:,} with config-only edits. {_excluded(captured)}{refreshed} "
        f"{html.escape(tail)}</p>"
    )


@dataclass(frozen=True)
class Column:
    """One column of a By repo table: a header and how to compute its cell from a repo's rows."""

    header: str
    cell: Callable[[list[dict[str, Any]]], str]


def render_by_repo_card(
    rows: list[dict[str, Any]],
    columns: tuple[Column, ...],
    note: str,
    repos: tuple[Repo, ...] | None = None,
) -> str:
    """The tab's headline figures, one row per repo.

    Each session is counted under one repo (`primary_repo`), so the rows add up to the
    total row. A private repo shows its session count and nothing else: the page is public.
    Repos with no session in the window are named in the footnote, not given a row.
    """
    repos = repos if repos is not None else load_repos()
    names = frozenset(repo.name for repo in repos)
    private = {repo.name for repo in repos if repo.visibility == "private"}
    labels = repo_labels(repos)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(primary_repo(row, names), []).append(row)
    # A private repo's figures must not be recoverable by subtracting the rows from the
    # total, so its sessions are folded into the Other row's figures. With no Other
    # session to fold them into, the total row is withheld instead.
    hidden = [row for name in grouped if name in private for row in grouped[name]]
    folded = bool(hidden) and OTHER in grouped
    order = sorted(grouped, key=lambda name: (name == OTHER, -len(grouped[name]), name))
    body = ""
    for name in order:
        mine = grouped[name]
        if name in private:
            cells = f'<td style="color:var(--text-3)">{"in Other" if folded else "private"}</td>'
            cells *= len(columns)
            label = html.escape(labels[name])
        else:
            if name == OTHER and folded:
                mine = mine + hidden
            cells = "".join(f"<td>{column.cell(mine)}</td>" for column in columns)
            label = "Other (no registered repo)" if name == OTHER else html.escape(name)
        body += f"<tr><td>{label}</td><td>{len(grouped[name]):,}</td>{cells}</tr>"
    if hidden and not folded:
        totals = '<td style="color:var(--text-3)">withheld</td>' * len(columns)
    else:
        totals = "".join(f"<td>{column.cell(rows)}</td>" for column in columns)
    body += f'<tr style="font-weight:600"><td>All repos</td><td>{len(rows):,}</td>{totals}</tr>'
    fold_note = (
        " The figures in the Other row include the private repo sessions, whose own figures "
        "are not published."
        if folded
        else ""
    )
    idle = [labels[repo.name] for repo in repos if repo.name not in grouped]
    idle_note = f" No sessions in this window: {html.escape(', '.join(idle))}." if idle else ""
    heads = "".join(f"<th>{html.escape(column.header)}</th>" for column in columns)
    return (
        '<div class="card"><div class="card-title">By repo</div>'
        f'<p class="card-note">{note}</p>'
        f'<div class="table-view"><table><thead><tr><th>Repo</th><th>Sessions</th>{heads}'
        f"</tr></thead><tbody>{body}</tbody></table></div>"
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        "A session is counted under the repo with the most of its transcript records, or "
        "under Other when that repo is not in <code>repos.toml</code>. A median over a few "
        f"sessions moves a lot; read it against the Sessions column.{fold_note}{idle_note}</p></div>"
    )


_ROLE_ORDER = ("platform", "product", "retiring")
_ROLE_COLOUR = {"platform": "var(--good)", "product": "var(--s1)", "retiring": "var(--text-3)"}


def render_portfolio_repos_region(store: Path, repos: tuple[Repo, ...] | None = None) -> str:
    """PORTFOLIO-REPOS: every repo in `repos.toml`, grouped by role, with its session counts.

    The list is the registry, so a repo added there appears here on the next run. A repo
    that is not cloned is marked, not dropped.
    """
    repos = repos if repos is not None else load_repos()
    rows = _work_sessions(read_all(store))
    newest = max((str(r.get("date") or "") for r in rows), default="")
    since = (date.fromisoformat(newest) - timedelta(days=RECENT_DAYS)).isoformat() if newest else ""
    total = sessions_by_repo(rows, repos)
    recent = sessions_by_repo(rows, repos, since=since or None)
    labels = repo_labels(repos)
    columns = ""
    for role in _ROLE_ORDER:
        mine = [repo for repo in repos if repo.role == role]
        if not mine:
            continue
        items = "".join(
            f"<li><b>{html.escape(labels[repo.name])}</b> &mdash; {repo.visibility}"
            f"{'' if repo.cloned else ', not cloned'} &middot; {total[repo.name]:,} sessions, "
            f"{recent[repo.name]:,} in the last {RECENT_DAYS} days</li>"
            for repo in mine
        )
        columns += (
            f'<div class="pf-col"><div class="pf-head" style="color:{_ROLE_COLOUR[role]}">'
            f'{role.capitalize()}</div><ul class="pf-list">{items}</ul></div>'
        )
    return (
        f'<div class="pf-grid">{columns}</div>'
        f'<p class="card-note">{total[OTHER]:,} more work sessions ({recent[OTHER]:,} in the last '
        f"{RECENT_DAYS} days) ran outside these repos and are counted as Other.</p>"
    )

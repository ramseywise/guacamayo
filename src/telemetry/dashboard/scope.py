"""The scope line: which repos the session figures on a tab cover.

Every session is counted under one repo from `repos.toml`, or under Other when it ran
outside all of them (`telemetry.catalogue.primary_repo`). The line prints all the counts,
Other included, so a reader can see that the tab's figures are not one repo's.
"""

from __future__ import annotations

import html
from datetime import date, timedelta
from pathlib import Path

from telemetry.catalogue import OTHER, sessions_by_repo
from telemetry.dashboard.series import _work_sessions
from telemetry.factstore import read_all
from telemetry.repos import Repo, load_repos

RECENT_DAYS = 30


def render_scope_line(store: Path, repos: tuple[Repo, ...] | None = None) -> str:
    """One paragraph: work sessions per registered repo and Other, all time and last 30 days."""
    rows = _work_sessions(read_all(store))
    if not rows:
        return ""
    repos = repos if repos is not None else load_repos()
    newest = max(str(r.get("date") or "") for r in rows)
    since = (date.fromisoformat(newest) - timedelta(days=RECENT_DAYS)).isoformat()
    total = sessions_by_repo(rows, repos)
    recent = sessions_by_repo(rows, repos, since=since)
    private = {repo.name for repo in repos if repo.visibility == "private"}
    parts = []
    for name, count in total.items():
        label = "Other (no registered repo)" if name == OTHER else name
        if name in private:
            label += " (private)"
        parts.append(f"{html.escape(label)} {count:,} ({recent[name]:,})")
    return (
        '<p class="card-note scope-line"><b>Scope:</b> '
        f"{sum(total.values()):,} work sessions across every repo, "
        f"{sum(recent.values()):,} in the last {RECENT_DAYS} days (in brackets). "
        f"{' \u00b7 '.join(parts)}. Figures on this tab are not split by repo.</p>"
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
    columns = ""
    for role in _ROLE_ORDER:
        mine = [repo for repo in repos if repo.role == role]
        if not mine:
            continue
        items = "".join(
            f"<li><b>{html.escape(repo.name)}</b> &mdash; {repo.visibility}"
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

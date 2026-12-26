"""How a session that changed files ended: checked, claimed, or neither (#212).

The parser stores one of four grades per session in `sessions.check_grade`
(`sessions._check_grade`): `self_checked` (a check command ran and passed after the last
edit), `claimed` (no passing check, but the assistant said the work passes), `none`, and
`n/a` (no edit at all). A fifth grade, `externally_verified`, is never stored: it is read
here, by joining the session's (repo, branch) to the PR that branch belongs to on the day
the session ran, and holds when that PR's CI passed (`pull_requests.checks` = "pass").
CI results change after the session, so the grade is computed when it is read.

The CI result is the PR's last commit, not the session's own work. A session on a branch
whose PR later passed CI is graded `externally_verified` even when a later session fixed
what it broke; the grade says the work reached a passing PR, not that it passed when it
ended.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from telemetry.issue_cost import _pr_of_branch, _session_repo
from telemetry.sessions import CHECK_CLAIMED, CHECK_NO_EDITS, CHECK_NONE, CHECK_SELF
from telemetry.signal_types import Reading, SignalSources

Row = dict[str, Any]

EXTERNALLY_VERIFIED = "externally_verified"
GRADES = (EXTERNALLY_VERIFIED, CHECK_SELF, CHECK_CLAIMED, CHECK_NONE)
"""The grades of a session that changed files, best first."""
UNCHECKED = frozenset({CHECK_CLAIMED, CHECK_NONE})
"""Grades of a session that ended with no passing check of any kind."""


def effective_grade(row: Row, pr_of: Callable[[str, str, str], Row | None]) -> str | None:
    """The session's grade with the PR join applied; None when it was never graded."""
    grade = row.get("check_grade")
    if not grade or grade == CHECK_NO_EDITS:
        return grade or None
    branch = str(row.get("branch") or "")
    if branch:
        pr = pr_of(_session_repo(row), branch, str(row.get("date") or "")[:10])
        if pr is not None and pr.get("checks") == "pass":
            return EXTERNALLY_VERIFIED
    return str(grade)


def graded(src: SignalSources) -> list[tuple[Row, str]]:
    """Each session that changed files, with its effective grade."""
    pr_of = _pr_of_branch(src.prs)
    out = []
    for row in src.sessions:
        grade = effective_grade(row, pr_of)
        if grade in GRADES:
            out.append((row, grade))
    return out


def _unchecked_pct(src: SignalSources) -> float | None:
    """Percent of sessions that changed files and ended with no passing check."""
    rows = graded(src)
    if not rows:
        return None
    unchecked = sum(1 for _, g in rows if g in UNCHECKED)
    return Reading(round(100 * unchecked / len(rows), 1), len(rows))


@dataclass(frozen=True)
class RepoGrades:
    repo: str
    sessions: int
    grades: Counter[str]

    @property
    def unchecked_pct(self) -> float:
        return 100 * sum(self.grades[g] for g in UNCHECKED) / self.sessions


def by_repo(src: SignalSources, min_sessions: int = 5) -> list[RepoGrades]:
    """Repos by share of unchecked sessions, worst first. A repo with fewer than
    `min_sessions` graded sessions is left out: two sessions make a 50% swing."""
    per: dict[str, Counter[str]] = defaultdict(Counter)
    for row, grade in graded(src):
        per[_session_repo(row) or "(unknown)"][grade] += 1
    repos = [RepoGrades(r, sum(c.values()), c) for r, c in per.items()]
    repos = [r for r in repos if r.sessions >= min_sessions]
    return sorted(repos, key=lambda r: (-r.unchecked_pct, -r.sessions, r.repo))


def render(src: SignalSources, label: Callable[[str], str] = str) -> str:
    """The per-repo table, worst first. `label` hides a private repo's name."""
    repos = by_repo(src)
    if not repos:
        return "No repo has 5 or more sessions that changed files and carry a grade."
    head = "| Repo | Sessions | Unchecked | " + " | ".join(GRADES) + " |"
    lines = [head, "|" + "---|" * (3 + len(GRADES))]
    for r in repos:
        cells = " | ".join(str(r.grades[g]) for g in GRADES)
        lines.append(f"| {label(r.repo)} | {r.sessions} | {r.unchecked_pct:.0f}% | {cells} |")
    return "\n".join(lines)

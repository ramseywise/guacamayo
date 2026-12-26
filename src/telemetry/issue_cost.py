"""What each closed issue cost, how long it was open, and whether it was reworked (#207).

The join is session -> branch -> pull request -> closed issue. It is a view: it is built
from rows in memory each time and stored nowhere. It reads four columns that `--facts` fills
since 2026-12-26:

    sessions.branch             the git branch most of the session's turns ran on
    pull_requests.closes        JSON list of "repo#number", from GitHub's
                                `closingIssuesReferences`; `[]` when the PR closes none
    issues.created_at/closed_at ISO timestamps

A missing or null column means "not captured". It is never read as "closes nothing" or
"cost nothing": an issue that cannot be joined keeps the reason, and every reading states
how many issues it covers and how many it does not (`issue_coverage` and the others here).
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from telemetry.signal_resolvers import _REPO_PREFIX_MAP
from telemetry.signal_types import Reading, SignalSources

IssueRef = tuple[str, int]
Row = dict[str, Any]

FOLLOW_UP_DAYS = 14
UNLISTED = "unlisted repo"

NOT_CAPTURED = "closing references not captured"
NO_PR = "no PR closes it"
NO_BRANCH = "session branches not captured"
NO_SESSION = "no session on its PR's branch"

_REF_RE = re.compile(r"([\w.-]+)#(\d+)")
_ISSUE_KEY_RE = re.compile(r"([A-Z]+)-(\d+)")
# GitHub writes "Reverts owner/repo#12" itself; the other phrases are written by hand.
_FOLLOW_UP_RE = re.compile(
    r"(?i)\b(?:follow[- ]?up|reopen(?:s|ed)?|revert(?:s|ed)?|regression)\b[^\n#]{0,40}#(\d+)"
)


@dataclass(frozen=True)
class IssueCost:
    """One closed issue. `cost_units` is None, with a reason, when nothing could be joined."""

    repo: str
    number: int
    prs: tuple[int, ...]
    sessions: int
    cost_units: float | None
    hours_open: float | None
    followed_up: bool | None
    """None when no merged PR closes the issue, or its 14 days are not over."""
    unjoined: str | None


def _repo(row: Row) -> str:
    return str(row.get("repo") or "").lower()


def _session_repo(row: Row) -> str:
    """The repo a session's branch belongs to: the folder it ran in, else the repo it
    touched most when the folder was not recorded."""
    if project := str(row.get("project") or ""):
        return Path(project.partition("/.claude/worktrees/")[0]).name.lower()
    try:
        touched = json.loads(row.get("session_repos") or "{}")
    except ValueError:
        return ""
    return max(touched, key=lambda r: touched[r]).lower() if touched else ""


def closes(pr: Row) -> list[IssueRef] | None:
    """The issues a PR closes, or None when that was not captured or cannot be read."""
    try:
        refs = json.loads(pr.get("closes") or "null")
    except ValueError:
        return None
    if not isinstance(refs, list):
        return None
    found = [_REF_RE.fullmatch(str(ref)) for ref in refs]
    if not all(found):
        return None
    return list(dict.fromkeys((m[1].lower(), int(m[2])) for m in found if m))


def _pr_of_branch(prs: list[Row]) -> Callable[[str, str, str], Row | None]:
    """A lookup from (repo, branch, day) to the PR that work belongs to.

    A branch name can be used again after its PR closes, so the PR is the first one still
    open on that day. Work after the last PR closed belongs to no PR.
    """
    by_branch: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for pr in sorted(prs, key=lambda p: int(p.get("number") or 0)):
        if pr.get("head_ref"):
            by_branch[_repo(pr), str(pr["head_ref"])].append(pr)

    def find(repo: str, branch: str, day: str) -> Row | None:
        for pr in by_branch.get((repo, branch), []):
            if not pr.get("closed_date") or str(pr["closed_date"])[:10] >= day:
                return pr
        return None

    return find


def _hours_open(issue: Row) -> float | None:
    """Hours from open to close, from timestamps only.

    The store's day-only dates would read 0 for an issue closed the day it opened, which
    was one closed issue in four on 2026-12-26.
    """
    try:
        opened, closed = (
            datetime.fromisoformat(str(issue[c])) for c in ("created_at", "closed_at")
        )
        hours = (closed - opened).total_seconds() / 3600
    except (KeyError, ValueError, TypeError):
        return None
    return hours if hours >= 0 else None


def _latest_day(src: SignalSources) -> str:
    """The last day the rows reach. Closing dates are left out: `SignalSources.since` cuts
    PRs by the day they were opened, so one opened in a window can close after it, and a
    later follow-up would then be missing from the rows without a sign."""
    days = [str(r.get("date") or "")[:10] for r in src.sessions]
    days += [str(p.get("created_date") or "")[:10] for p in src.prs]
    return max(days, default="")


def _followed_up(issue: IssueRef, closing: list[Row], prs: list[Row], latest: str) -> bool | None:
    """Whether a later PR closed the issue again, or says it follows up, reopens or reverts it."""
    merged = [p for p in closing if p.get("merged") == 1 and p.get("closed_date")]
    if not merged:
        return None
    first = min(merged, key=lambda p: str(p["closed_date"]))
    start = str(first["closed_date"])[:10]
    try:
        end = (date.fromisoformat(start) + timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    except ValueError:
        return None
    if latest < end:
        return None
    numbers = {(issue[0], issue[1]), (_repo(first), int(first["number"]))}
    for pr in prs:
        # Dates are whole days, so a PR opened on the closing day may have come first.
        if pr.get("is_bot") or not start < str(pr.get("created_date") or "")[:10] <= end:
            continue
        said = _FOLLOW_UP_RE.findall(f"{pr.get('title') or ''}\n{pr.get('body') or ''}")
        if issue in (closes(pr) or []) or any((_repo(pr), int(n)) in numbers for n in said):
            return True
    return False


def _closing_prs(prs: list[Row]) -> tuple[dict[IssueRef, list[Row]], set[str]]:
    """The PRs that close each issue, and the repos with a PR whose references are unknown."""
    closing: dict[IssueRef, list[Row]] = defaultdict(list)
    uncaptured: set[str] = set()
    for pr in prs:
        refs = closes(pr)
        if refs is None:
            uncaptured.add(_repo(pr))
        for ref in refs or []:
            closing[ref].append(pr)
    return closing, uncaptured


def _session_costs(src: SignalSources) -> tuple[dict[IssueRef, list[float]], set[str]]:
    """Each issue's share of every session joined to it, and the repos with a known branch.

    A session's cost goes to the issues its PR closes, split evenly between them, so the
    shares add up to no more than was spent.
    """
    find_pr = _pr_of_branch(src.prs)
    shares: dict[IssueRef, list[float]] = defaultdict(list)
    branches_seen: set[str] = set()
    for session in src.sessions:
        repo, branch = _session_repo(session), session.get("branch")
        if not branch or session.get("cost_units") is None:
            continue
        branches_seen.add(repo)
        found = find_pr(repo, str(branch), str(session.get("date") or "")[:10])
        refs = (closes(found) if found else None) or []
        for ref in refs:
            shares[ref].append(float(session["cost_units"]) / len(refs))
    return shares, branches_seen


def joined_pricing(src: SignalSources) -> tuple[Counter[str], float]:
    """How the sessions joined to a closed issue are priced (#211): a count per
    `cost_coverage` ("priced", "partial", "none", or "" for a session parsed before
    2026-12-26), and the USD of the priced ones."""
    find_pr = _pr_of_branch(src.prs)
    coverage: Counter[str] = Counter()
    usd = 0.0
    for session in src.sessions:
        branch = session.get("branch")
        if not branch or session.get("cost_units") is None:
            continue
        found = find_pr(_session_repo(session), str(branch), str(session.get("date") or "")[:10])
        if not (found and closes(found)):
            continue
        kind = str(session.get("cost_coverage") or "")
        coverage[kind] += 1
        if kind == "priced":
            usd += float(session.get("cost_usd") or 0)
    return coverage, usd


def build(src: SignalSources) -> list[IssueCost]:
    """One row per closed issue, joined or not, ordered by repo and number."""
    closing, uncaptured = _closing_prs(src.prs)
    shares, branches_seen = _session_costs(src)
    latest = _latest_day(src)

    def why_unjoined(ref: IssueRef) -> str | None:
        if ref in shares:
            return None
        if ref not in closing:
            return NOT_CAPTURED if ref[0] in uncaptured else NO_PR
        return NO_SESSION if any(_repo(p) in branches_seen for p in closing[ref]) else NO_BRANCH

    out: list[IssueCost] = []
    for issue in src.issues:
        if str(issue.get("state") or "").upper() != "CLOSED":
            continue
        ref = (_repo(issue), int(issue.get("number") or 0))
        prs = closing.get(ref, [])
        out.append(
            IssueCost(
                repo=ref[0],
                number=ref[1],
                prs=tuple(sorted(int(p["number"]) for p in prs)),
                sessions=len(shares.get(ref, [])),
                cost_units=sum(shares[ref]) if ref in shares else None,
                hours_open=_hours_open(issue),
                followed_up=_followed_up(ref, prs, src.prs, latest),
                unjoined=why_unjoined(ref),
            )
        )
    return sorted(out, key=lambda i: (i.repo, i.number))


# ---------------------------------------------------------------------------
# Signals: a resolver and the coverage it is printed with
# ---------------------------------------------------------------------------


def _cost_per_closed_issue(src: SignalSources) -> float | None:
    costs = [i.cost_units for i in build(src) if i.cost_units is not None]
    return round(sum(costs) / len(costs), 1) if costs else None


def _issue_open_hours_p50(src: SignalSources) -> float | None:
    hours = [i.hours_open for i in build(src) if i.hours_open is not None]
    return round(median(hours), 1) if hours else None


def _follow_up_pr_pct(src: SignalSources) -> float | None:
    known = [i.followed_up for i in build(src) if i.followed_up is not None]
    return Reading(round(100 * sum(known) / len(known), 1), len(known)) if known else None


def _human_merged(src: SignalSources) -> list[Row]:
    return [p for p in src.prs if p.get("merged") == 1 and not p.get("is_bot")]


def _closing_link_pct(src: SignalSources) -> float | None:
    known = [refs for p in _human_merged(src) if (refs := closes(p)) is not None]
    if not known:
        return None
    return Reading(round(100 * sum(1 for refs in known if refs) / len(known), 1), len(known))


def _covers(covered: int, total: int, why_not: str) -> str:
    return f"covers {covered} of {total} closed issues, {total - covered} {why_not}"


def issue_coverage(src: SignalSources) -> str:
    issues = build(src)
    joined = sum(1 for i in issues if i.unjoined is None)
    return _covers(joined, len(issues), "could not be joined to a session")


def hours_coverage(src: SignalSources) -> str:
    issues = build(src)
    timed = sum(1 for i in issues if i.hours_open is not None)
    return _covers(timed, len(issues), "have no timestamps")


def follow_up_coverage(src: SignalSources) -> str:
    issues = build(src)
    known = sum(1 for i in issues if i.followed_up is not None)
    why = f"could not be joined to a merged PR or closed under {FOLLOW_UP_DAYS} days ago"
    return _covers(known, len(issues), why)


def closing_link_coverage(src: SignalSources) -> str:
    merged = _human_merged(src)
    known = sum(1 for p in merged if closes(p) is not None)
    return (
        f"covers {known} of {len(merged)} human-merged PRs, "
        f"{len(merged) - known} with no captured closing references"
    )


# ---------------------------------------------------------------------------
# Review findings per PR
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FindingsPerPr:
    """Findings joined to PRs, counted by repo and dimension."""

    findings: Counter[tuple[str, str]]
    """(repo, dimension) -> findings. The dimension is the finding's `source`."""
    prs: dict[str, int]
    """repo -> PRs with at least one joined finding, the denominator for each dimension.
    A PR reviewed with no findings leaves no row, so it cannot be counted."""
    unjoined: Counter[str]
    """repo -> findings that lead to no PR, or to more than one."""


def findings_per_pr(src: SignalSources) -> FindingsPerPr:
    """Join each finding to its PR: by its session's branch, else by the issue it names when
    exactly one PR closes that issue. On 2026-12-26 no finding in the store had a session
    and 7 of 394 named an issue, so most stay unjoined until reviews record a session."""
    find_pr = _pr_of_branch(src.prs)
    sessions = {s["session_id"]: s for s in src.sessions if s.get("session_id")}
    closing: dict[IssueRef, set[IssueRef]] = defaultdict(set)
    for pr in src.prs:
        for ref in closes(pr) or []:
            closing[ref].add((_repo(pr), int(pr["number"])))
    repo_of_prefix = {prefix: repo for repo, prefix in _REPO_PREFIX_MAP.items()}

    def pr_of(finding: Row) -> IssueRef | None:
        repo = _repo(finding)
        session = sessions.get(finding.get("session_id") or "")
        # A session can review another repo than its own; its branch says nothing about that.
        if session and session.get("branch") and _session_repo(session) == repo:
            day = str(session.get("date") or "")[:10]
            if pr := find_pr(repo, str(session["branch"]), day):
                return (repo, int(pr["number"]))
        if key := _ISSUE_KEY_RE.fullmatch(str(finding.get("issue") or "")):
            issue = (repo_of_prefix.get(key[1], repo), int(key[2]))
            candidates = [p for p in closing.get(issue, set()) if p[0] == repo]
            return candidates[0] if len(candidates) == 1 else None
        return None

    counts: Counter[tuple[str, str]] = Counter()
    unjoined: Counter[str] = Counter()
    prs: dict[str, set[int]] = defaultdict(set)
    for finding in src.findings:
        if joined := pr_of(finding):
            counts[joined[0], str(finding.get("source") or "unknown")] += 1
            prs[joined[0]].add(joined[1])
        else:
            unjoined[_repo(finding)] += 1
    return FindingsPerPr(counts, {repo: len(n) for repo, n in prs.items()}, unjoined)


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def _show(value: float | None) -> str:
    return "no data" if value is None else f"{value:,.1f}"


def _pricing_line(src: SignalSources) -> str:
    coverage, usd = joined_pricing(src)
    unpriced = coverage["partial"] + coverage["none"]
    return (
        f"Of the {coverage.total()} joined sessions, {coverage['priced']} are priced in USD "
        f"(${usd:,.2f}), {unpriced} unpriced (a model the price table does not list) and "
        f"{coverage['']} parsed before pricing (units only)."
    )


def render(src: SignalSources, labels: Mapping[str, str]) -> str:
    """Both tables as Markdown. *labels* is `repos.repo_labels`: a private repo is counted
    under its label, and a repo the registry does not list is not named either."""
    by_label = {name.lower(): label for name, label in labels.items()}

    def label(repo: str) -> str:
        return by_label.get(repo, UNLISTED)

    groups: dict[str, list[IssueCost]] = defaultdict(list)
    issues = build(src)
    for issue in issues:
        groups[label(issue.repo)].append(issue)

    lines = [
        "## Closed issues",
        "",
        f"Cost {issue_coverage(src)}. Cost is in input-price-relative units.",
        _pricing_line(src),
        "",
        "| Repo | Closed | Joined | Cost per joined issue | Median hours open | Not joined |",
        "|---|---|---|---|---|---|",
    ]
    for name, group in sorted(groups.items()):
        costs = [i.cost_units for i in group if i.cost_units is not None]
        hours = [i.hours_open for i in group if i.hours_open is not None]
        reasons = Counter(i.unjoined for i in group if i.unjoined).most_common()
        lines.append(
            f"| {name} | {len(group)} | {len(costs)} "
            f"| {_show(sum(costs) / len(costs) if costs else None)} "
            f"| {_show(median(hours) if hours else None)} "
            f"| {', '.join(f'{n} {why}' for why, n in reasons) or 'none'} |"
        )

    found = findings_per_pr(src)
    counts: Counter[tuple[str, str]] = Counter()
    prs: Counter[str] = Counter()
    for (repo, dimension), n in found.findings.items():
        counts[label(repo), dimension] += n
    for repo, n in found.prs.items():
        prs[label(repo)] += n
    joined, missed = found.findings.total(), found.unjoined.total()
    lines += [
        "",
        "## Review findings per PR",
        "",
        (
            f"{joined} of {joined + missed} findings joined to a PR, {missed} could not be. "
            "PRs are those with at least one joined finding."
        ),
        "",
        "| Repo | Dimension | Findings | PRs | Per PR |",
        "|---|---|---|---|---|",
        *(
            f"| {name} | {dimension} | {n} | {prs[name]} | {n / prs[name]:.2f} |"
            for (name, dimension), n in sorted(counts.items())
        ),
    ]
    return "\n".join(lines)

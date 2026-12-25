"""The loop per governed repo, and the short list of what needs a person (#187 phase 4).

`--loop-status` writes this next to the stage dates, so the nudge, `/meta-wake` and the
Loop Health tab read one record:

- `repos`: for each repo in `repos.toml`, sessions in the last week, open review
  findings from the portfolio sweep, open sweep blockers, and the active experiments
  that name the repo.
- `issue_proposals`: a sweep blocker still open after more than `BLOCKER_SWEEPS` sweeps
  is proposed as an issue in its own repo. A proposal only: `/meta-wake` lists it and a
  person accepts or rejects it there. Nothing here calls `gh`.
- `attention`: one line per thing that is waiting on a person or has stopped running.

loop-status.json is git-ignored, so it may name a private repo's findings. The dashboard
is committed to a public repo: the renderers here show a private repo's session count
and withhold its findings.
"""

from __future__ import annotations

import html
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from telemetry.repos import Repo, mentions_private, public_labels

SESSION_WINDOW_DAYS = 7
# A blocker is proposed as an issue once it has been open for more sweeps than this.
BLOCKER_SWEEPS = 2
# The weekly sweep is late after this many days, as at /meta-wake.
SWEEP_STALE_AFTER_DAYS = 8

PROPOSAL_ACTION = "sweep_issue_proposal"

_SWEEP_DIGEST = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")


def sweep_dates(sweeps_dir: Path) -> list[str]:
    """The date of every sweep that wrote a digest, oldest first."""
    if not sweeps_dir.is_dir():
        return []
    return sorted(m.group(1) for p in sweeps_dir.iterdir() if (m := _SWEEP_DIGEST.match(p.name)))


def open_findings(sweeps_dir: Path) -> list[dict[str, Any]]:
    """Open findings in the sweep ledger, each with its ledger key."""
    try:
        ledger = json.loads((sweeps_dir / "findings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    findings = ledger.get("findings") if isinstance(ledger, dict) else None
    if not isinstance(findings, dict):
        return []
    return [
        {**entry, "key": key}
        for key, entry in findings.items()
        if isinstance(entry, dict) and entry.get("status") == "open"
    ]


def _session_repos(row: dict[str, Any]) -> set[str]:
    """The repos one session touched; its project folder when the store has no breakdown."""
    try:
        touched = json.loads(row.get("session_repos") or "{}")
    except (TypeError, json.JSONDecodeError):
        touched = {}
    if isinstance(touched, dict) and touched:
        return set(touched)
    return {Path(str(row.get("project") or "")).name}


def sessions_per_repo(session_rows: list[dict[str, Any]], today: date) -> dict[str, int]:
    since = (today - timedelta(days=SESSION_WINDOW_DAYS)).isoformat()
    counts: dict[str, int] = {}
    for row in session_rows:
        if str(row.get("date") or "") <= since:
            continue
        for repo in _session_repos(row):
            counts[repo] = counts.get(repo, 0) + 1
    return counts


def repo_rows(
    repos: tuple[Repo, ...],
    session_rows: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    experiments: list[str],
    today: date,
) -> list[dict[str, Any]]:
    """One row per governed repo. *experiments* is the text of each active ledger row."""
    sessions = sessions_per_repo(session_rows, today)
    rows = []
    for repo in repos:
        mine = [f for f in findings if f.get("repo") == repo.name]
        named = re.compile(rf"(?<![\w-]){re.escape(repo.name)}(?![\w-])", re.IGNORECASE)
        rows.append(
            {
                "repo": repo.name,
                "visibility": repo.visibility,
                "cloned": repo.cloned,
                "reviewed": repo.review,
                "sessions_7d": sessions.get(repo.name, 0),
                "open_findings": len(mine),
                "open_blockers": sum(1 for f in mine if f.get("merge_impact") == "blocker"),
                "open_experiments": sum(1 for text in experiments if named.search(text)),
            }
        )
    return rows


def issue_proposals(
    findings: list[dict[str, Any]], dates: list[str], action_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Open blockers that have outlasted `BLOCKER_SWEEPS` sweeps and that nobody has
    accepted or rejected as an issue yet."""
    decided = {
        str(row["target"].get("key"))
        for row in action_rows
        if row.get("action") == PROPOSAL_ACTION
        and row.get("outcome") in ("accepted", "rejected")
        and isinstance(row.get("target"), dict)
    }
    proposals = []
    for finding in findings:
        if finding.get("merge_impact") != "blocker" or finding["key"] in decided:
            continue
        first_seen = str(finding.get("first_seen") or "")
        sweeps_open = sum(1 for day in dates if day >= first_seen) if first_seen else 0
        if sweeps_open > BLOCKER_SWEEPS:
            proposals.append(
                {
                    "key": finding["key"],
                    "repo": finding.get("repo"),
                    "title": finding.get("title"),
                    "file": finding.get("file"),
                    "line": finding.get("line"),
                    "category": finding.get("category"),
                    "first_seen": first_seen,
                    "sweeps_open": sweeps_open,
                }
            )
    return sorted(proposals, key=lambda p: (str(p["repo"]), p["first_seen"], p["key"]))


def collect(
    sounding_root: Path,
    repos: tuple[Repo, ...],
    session_rows: list[dict[str, Any]],
    experiments: list[str],
    action_rows: list[dict[str, Any]],
    today: date,
) -> dict[str, Any]:
    sweeps_dir = sounding_root / "sweeps"
    dates = sweep_dates(sweeps_dir)
    findings = open_findings(sweeps_dir)
    rows = repo_rows(repos, session_rows, findings, experiments, today)
    last_sweep = dates[-1] if dates else None
    return {
        "session_window_days": SESSION_WINDOW_DAYS,
        "last_sweep": last_sweep,
        "sweep_stale": last_sweep is None
        or (today - date.fromisoformat(last_sweep)).days > SWEEP_STALE_AFTER_DAYS,
        "sweeps": len(dates),
        "repos": rows,
        # Active rows that name no governed repo: they measure the tooling as a whole.
        "experiments_naming_no_repo": len(experiments) - _named(experiments, repos),
        "issue_proposals": issue_proposals(findings, dates, action_rows),
    }


def _named(experiments: list[str], repos: tuple[Repo, ...]) -> int:
    names = "|".join(re.escape(repo.name) for repo in repos)
    if not names:
        return 0
    pattern = re.compile(rf"(?<![\w-])(?:{names})(?![\w-])", re.IGNORECASE)
    return sum(1 for text in experiments if pattern.search(text))


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _proposal_line(proposals: dict[str, Any]) -> str:
    line = f"{_plural(proposals['undecided'], 'retro proposal')} undecided"
    parts = [
        f"{name}: {', '.join(ids)}"
        for name, ids in (
            ("evidence ok", proposals.get("evidence_ok")),
            ("needs /meta-feedback", proposals.get("needs_feedback")),
            ("person only", proposals.get("person_only")),
            ("not judged", proposals.get("unjudged")),
        )
        if ids
    ]
    return f"{line} ({'; '.join(parts)})" if parts else line


def attention(status: dict[str, Any]) -> list[str]:
    """What is waiting on a person or has stopped, most urgent first. Empty means none."""
    return _loop_lines(status) + _portfolio_lines(status.get("portfolio", {}))


def _loop_lines(status: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    stages = status.get("stages", {})
    for name, stage in stages.items():
        spawn = stage.get("last_spawn") or {}
        if spawn.get("outcome") == "failed":
            lines.append(f"{name}: last unattended run failed ({spawn.get('reason')})")
        elif stage.get("overdue"):
            lines.append(f"{name}: overdue since {stage.get('next_due')}")
    proposals = status.get("proposals", {})
    if proposals.get("undecided"):
        lines.append(_proposal_line(proposals))
    for row in status.get("ledger", {}).get("overdue", []):
        change = row["change"] if len(row["change"]) <= 80 else row["change"][:77] + "..."
        lines.append(f"ledger row past due ({row['due']}): {change}")
    return lines


def _portfolio_lines(portfolio: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for proposal in portfolio.get("issue_proposals", []):
        lines.append(
            f"{proposal['repo']}: a sweep blocker has been open for "
            f"{proposal['sweeps_open']} sweeps, proposed as an issue"
        )
    # One line per repo, so the public page can drop a private repo's line alone.
    for row in portfolio.get("repos", []):
        if row["open_blockers"]:
            lines.append(f"{row['repo']}: {_plural(row['open_blockers'], 'open sweep blocker')}")
    if portfolio.get("sweep_stale"):
        lines.append(f"portfolio sweep is late (last: {portfolio.get('last_sweep') or 'never'})")
    missing = [r["repo"] for r in portfolio.get("repos", []) if not r["cloned"]]
    if missing:
        lines.append(f"not cloned: {', '.join(missing)}")
    return lines


# ---------------------------------------------------------------------------
# Loop Health tab
# ---------------------------------------------------------------------------


def _public(line: str, private: set[str]) -> bool:
    return not mentions_private(line, private)


def render_attention_strip(status: dict[str, Any] | None) -> str:
    """The needs-attention list as a strip. Lines that name a private repo are counted,
    not shown: the page is public."""
    if not status:
        return ""
    private = {
        r["repo"]
        for r in status.get("portfolio", {}).get("repos", [])
        if r["visibility"] == "private"
    }
    lines = status.get("attention", [])
    shown = [line for line in lines if _public(line, private)]
    if not lines:
        body = '<p class="card-note" style="color:var(--good)">Nothing is waiting.</p>'
    else:
        items = "".join(f"<li>{html.escape(line)}</li>" for line in shown)
        hidden = len(lines) - len(shown)
        if hidden:
            items += f"<li>{_plural(hidden, 'more item')} on a private repo (see /meta-wake)</li>"
        body = f'<ul style="margin:8px 0 0 18px;font-size:13px">{items}</ul>'
    as_of = html.escape(str(status.get("collected_at", ""))[:16])
    return (
        '<div class="card" style="border-left:3px solid var(--warn)">'
        f'<div class="card-title">Needs attention</div>{body}'
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        f"From loop-status.json, {_plural(len(lines), 'item')}, as of {as_of}.</p></div>"
    )


def _judge_by_decision(judged: dict[str, Any]) -> str:
    """The match count per decision, and what one fixed label would have matched.

    Empty for a status file written before the counts were kept, or with nothing compared.
    """
    classes = judged.get("by_decision")
    if not classes or not judged["compared"]:
        return ""
    parts = [
        f"{classes[outcome]['agreed']} of {classes[outcome]['compared']} {outcome}"
        for outcome in ("accepted", "rejected")
    ]
    return (
        f" By decision: {parts[0]}, {parts[1]}. A judge that gave every proposal the same "
        f"label would match {judged['constant']} of {judged['compared']}."
    )


def render_judge_card(status: dict[str, Any] | None) -> str:
    """How often the judge's label on a retro proposal matched what a person then decided."""
    judged = (status or {}).get("judge")
    if not judged:
        return ""
    compared, agreed = judged["compared"], judged["agreed"]
    if not compared:
        headline = "No decided proposal has a judge label yet"
    else:
        headline = f"{agreed} of {compared} judge labels matched the decision"
    note = (
        ""
        if judged["enough"]
        else f" Too few to read: the rate means something from {judged['minimum']} decisions."
    )
    items = "".join(f"<li>{html.escape(line)}</li>" for line in judged["disagreed"])
    misses = f'<ul style="margin:8px 0 0 18px;font-size:13px">{items}</ul>' if items else ""
    return (
        '<div class="card"><div class="card-title">Judge agreement</div>'
        f'<p class="card-note">{headline}.{note}{_judge_by_decision(judged)}</p>{misses}'
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        "evidence-ok counts as a match with accepted, needs-feedback with rejected. "
        "The labels are advisory; <code>telemetry --judge-proposals --replay</code> labels "
        "decided findings.</p></div>"
    )


def render_portfolio_card(status: dict[str, Any] | None) -> str:
    """One row per governed repo. A private repo's findings are withheld."""
    portfolio = (status or {}).get("portfolio") or {}
    rows = portfolio.get("repos") or []
    if not rows:
        return ""
    labels = public_labels((row["repo"], row["visibility"]) for row in rows)
    body = ""
    for row in rows:
        private = row["visibility"] == "private"
        findings = "private" if private else str(row["open_findings"])
        blockers = "private" if private else str(row["open_blockers"])
        if not row["reviewed"]:
            findings = blockers = "not reviewed"
        name = html.escape(labels[row["repo"]]) + ("" if row["cloned"] else " (not cloned)")
        body += (
            f"<tr><td>{name}</td><td>{row['sessions_7d']}</td><td>{findings}</td>"
            f"<td>{blockers}</td><td>{row['open_experiments']}</td></tr>"
        )
    window = portfolio.get("session_window_days", SESSION_WINDOW_DAYS)
    return (
        '<div class="card"><div class="card-title">Loop by repo</div>'
        '<p class="card-note">Every repo in <code>repos.toml</code>. Findings and blockers '
        "are the open rows of the portfolio sweep's ledger.</p>"
        '<div class="table-view"><table><thead><tr><th>Repo</th>'
        f"<th>Sessions ({window}d)</th><th>Open findings</th><th>Open blockers</th>"
        "<th>Experiments</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        f"{len(rows)} repos; last sweep {html.escape(str(portfolio.get('last_sweep') or 'never'))}"
        f" ({portfolio.get('sweeps', 0)} sweeps on record). Experiments are the active ledger "
        f"rows that name the repo; {portfolio.get('experiments_naming_no_repo', 0)} name none.</p>"
        "</div>"
    )

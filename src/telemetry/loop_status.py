"""Metacognition-loop status: when each stage last ran, when it is next due, what waits.

One file, `.sounding/telemetry/loop-status.json`, written by `telemetry --loop-status`.
The session-start nudge, `/meta-wake` and the Loop Health tab read it or call the
functions here; none of them derives a stage date on its own. Before this module the
same three dates were derived in four places (the nudge, the cron script, the wake skill
and the dashboard), and two of the four had drifted: the wake skill looked for a feedback
header that the log never wrote.

The due rules mirror `src/tools/jobs/telemetry-cron.sh`, which is the scheduler. If a rule
changes there, change the constant here.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from telemetry import portfolio, retro_judge
from telemetry.atomic import write_text_atomic
from telemetry.repos import Repo, load_repos

STATUS_FILENAME = "loop-status.json"

# telemetry-cron.sh spawns insights when the log is more than 3 days old: day 4.
INSIGHTS_DUE_AFTER_DAYS = 4
# telemetry-cron.sh spawns a retro when no retro report is newer than 7 days.
RETRO_DUE_AFTER_DAYS = 7
# telemetry-cron.sh spawns feedback, from the daily retro job, when the insights log
# has a section newer than the last feedback run: the day after that section at most.
FEEDBACK_DUE_AFTER_DAYS = 1

_INSIGHTS_DATE = re.compile(r"^## (\d{4}-\d{2}-\d{2})", re.MULTILINE)
_FEEDBACK_RUN = re.compile(r"^# Feedback Run\s*[—-]\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)
_RETRO_ROUND = re.compile(r"^## R(\d+)", re.MULTILINE)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_FINDING = re.compile(r"^### (F\d+\w*)", re.MULTILINE)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _valid(day: str) -> str | None:
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    return day


def last_insights_date(sounding_root: Path) -> str | None:
    """Newest `## YYYY-MM-DD` header in insights-log.md. Max date, never file position:
    the log is not reliably newest-first."""
    days = [
        d
        for d in _INSIGHTS_DATE.findall(_read(sounding_root / "insights" / "insights-log.md"))
        if _valid(d)
    ]
    return max(days, default=None)


def last_feedback_date(sounding_root: Path) -> str | None:
    """Newest `# Feedback Run — YYYY-MM-DD` header in feedback-log.md."""
    days = [
        d
        for d in _FEEDBACK_RUN.findall(_read(sounding_root / "telemetry" / "feedback-log.md"))
        if _valid(d)
    ]
    return max(days, default=None)


def last_retro_round(sounding_root: Path) -> tuple[int, str] | None:
    """(round number, date) of the last retro that was applied.

    A retro counts as applied when tooling-ledger-log.md has its `## R<N>` header. The
    sections are not in date order, so every header is dated from the 120 characters
    after it and the latest date wins. With no dated header, the highest round number
    wins and the date is "".
    """
    text = _read(sounding_root / "tooling-ledger-log.md")
    rounds: list[tuple[str, int]] = []
    for match in _RETRO_ROUND.finditer(text):
        found = _DATE.search(text[match.start() : match.start() + 120])
        day = _valid(found.group()) if found else None
        rounds.append((day or "", int(match.group(1))))
    if not rounds:
        return None
    day, number = max(rounds)
    return number, day


def newest_retro_report(sounding_root: Path) -> Path | None:
    """The retro report the scheduler's 7-day rule looks at: newest `*-retro*.md` by mtime."""
    reports = list((sounding_root / "insights").glob("*-retro*.md"))
    return max(reports, key=lambda p: p.stat().st_mtime, default=None)


def _action_rows(actions_log: Path) -> list[dict[str, Any]]:
    rows = []
    for line in _read(actions_log).splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def last_spawn(rows: list[dict[str, Any]], action: str) -> dict[str, str] | None:
    """The newest real attempt at *action*. Declines are skipped: "already ran today"
    says nothing about whether the last attempt worked."""
    for row in reversed(rows):
        if row.get("action") == action and row.get("outcome") != "declined":
            return {
                "ts": str(row.get("ts", "")),
                "outcome": str(row.get("outcome", "")),
                "reason": str(row.get("reason", "")),
            }
    return None


def last_graduation(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest day `telemetry --graduate` moved ledger rows, and how many it moved."""
    days = [
        str(row.get("ts", ""))[:10]
        for row in rows
        if row.get("action") == "graduate_ledger_row" and row.get("outcome") == "acted"
    ]
    days = [day for day in days if _valid(day)]
    if not days:
        return None
    newest = max(days)
    return {"date": newest, "rows": days.count(newest)}


def proposal_counts(sounding_root: Path, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Findings in the newest unattended retro report against the decisions logged for it.

    A finding is decided once actions.jsonl holds an accepted or rejected
    `retro_proposal` row for it. A deferred finding stays undecided, as it does at wake.
    """
    reports = sorted((sounding_root / "insights").glob("*-retro-auto.md"))
    if not reports:
        return {
            "report": None,
            "findings": 0,
            "decided": 0,
            "deferred": 0,
            "undecided": 0,
            "evidence_ok": [],
            "needs_feedback": [],
            "person_only": [],
            "unjudged": [],
        }
    report = reports[-1]
    findings = set(_FINDING.findall(_read(report)))
    outcome_by_finding: dict[str, str] = {}
    for row in rows:
        target = row.get("target")
        if (
            row.get("action") == "retro_proposal"
            and isinstance(target, dict)
            and target.get("report") == report.name
        ):
            outcome_by_finding[str(target.get("finding"))] = str(row.get("outcome"))
    decided = {f for f in findings if outcome_by_finding.get(f) in ("accepted", "rejected")}
    deferred = {f for f in findings if outcome_by_finding.get(f) == "deferred"}
    judged = retro_judge.labels(report.name, rows)
    waiting = sorted(findings - decided)
    return {
        "report": report.name,
        "findings": len(findings),
        "decided": len(decided),
        "deferred": len(deferred),
        "undecided": len(findings) - len(decided),
        # The judge's label on each finding still waiting (`telemetry --judge-proposals`).
        "evidence_ok": [f for f in waiting if _label(judged, f) == retro_judge.LABEL_EVIDENCE_OK],
        "needs_feedback": [
            f for f in waiting if _label(judged, f) == retro_judge.LABEL_NEEDS_FEEDBACK
        ],
        "person_only": [f for f in waiting if _label(judged, f) == retro_judge.LABEL_PERSON_ONLY],
        "unjudged": [f for f in waiting if f not in judged],
    }


def _label(judged: dict[str, dict[str, Any]], finding: str) -> str | None:
    return judged.get(finding, {}).get("label")


def _age_days(day: str | None, today: date) -> int | None:
    return (today - date.fromisoformat(day)).days if day else None


def _feedback_due(
    insights_last: str | None, feedback_last: str | None, today: date
) -> tuple[str | None, bool]:
    """(next due date, overdue) for feedback, which follows insights and has no clock of
    its own. Nothing is due while the last feedback run is as new as the insights log."""
    if not insights_last or (feedback_last and feedback_last >= insights_last):
        return None, False
    return _due(insights_last, FEEDBACK_DUE_AFTER_DAYS, today)


def _due(day: str | None, after_days: int, today: date) -> tuple[str | None, bool]:
    """(next due date, overdue). A stage that never ran is due now. Overdue starts the
    day after the due date, so a job that runs later the same day is not flagged."""
    if not day:
        return today.isoformat(), True
    next_due = date.fromisoformat(day) + timedelta(days=after_days)
    return next_due.isoformat(), today > next_due


def collect(
    sounding_root: Path,
    store: Path | None = None,
    now: datetime | None = None,
    repos: tuple[Repo, ...] | None = None,
) -> dict:
    """Every stage's last run, next due date and waiting work, as one JSON-ready dict.

    `overdue` means the scheduler should have run the stage by now and has not: the
    signal that a job is not loaded or its spawn keeps failing. Feedback is due only
    while the insights log is newer than the last feedback run.
    """
    now = now or datetime.now(UTC)
    today = now.astimezone().date()
    rows = _action_rows(sounding_root / "telemetry" / "actions.jsonl")

    capture: dict[str, Any] = {"last": None, "age_days": None}
    if store is not None and store.exists():
        captured = datetime.fromtimestamp(store.stat().st_mtime, tz=UTC)
        capture = {
            "last": captured.isoformat(timespec="seconds"),
            "age_days": (today - captured.astimezone().date()).days,
        }

    insights_last = last_insights_date(sounding_root)
    insights_due, insights_overdue = _due(insights_last, INSIGHTS_DUE_AFTER_DAYS, today)

    feedback_last = last_feedback_date(sounding_root)
    feedback_due, feedback_overdue = _feedback_due(insights_last, feedback_last, today)

    report = newest_retro_report(sounding_root)
    report_day = (
        datetime.fromtimestamp(report.stat().st_mtime, tz=UTC).astimezone().date().isoformat()
        if report
        else None
    )
    retro_due, retro_overdue = _due(report_day, RETRO_DUE_AFTER_DAYS, today)
    applied = last_retro_round(sounding_root)

    ledger_rows, overdue_rows = _ledger_rows(sounding_root / "tooling-ledger.md", today)

    status: dict[str, Any] = {
        "collected_at": now.isoformat(timespec="seconds"),
        "stages": {
            "capture": capture,
            "insights": {
                "last": insights_last,
                "age_days": _age_days(insights_last, today),
                "next_due": insights_due,
                "overdue": insights_overdue,
                "last_spawn": last_spawn(rows, "spawn_insights"),
            },
            "feedback": {
                "last": feedback_last,
                "age_days": _age_days(feedback_last, today),
                "next_due": feedback_due,
                "overdue": feedback_overdue,
                "last_spawn": last_spawn(rows, "spawn_feedback"),
            },
            "retro": {
                "last_report": report.name if report else None,
                "last_report_date": report_day,
                "age_days": _age_days(report_day, today),
                "next_due": retro_due,
                "overdue": retro_overdue,
                "last_applied": f"R{applied[0]}" if applied else None,
                "last_applied_date": (applied[1] or None) if applied else None,
                "last_spawn": last_spawn(rows, "spawn_retro"),
            },
        },
        "proposals": proposal_counts(sounding_root, rows),
        # The judge's labels against the decisions a person then made (#182).
        "judge": retro_judge.agreement(rows),
        "ledger": {
            "active": len(ledger_rows),
            "overdue": overdue_rows,
            "last_graduation": last_graduation(rows),
        },
        "portfolio": portfolio.collect(
            sounding_root,
            repos if repos is not None else load_repos(),
            _session_rows(store),
            ledger_rows,
            rows,
            today,
        ),
    }
    status["attention"] = portfolio.attention(status)
    return status


def _session_rows(store: Path | None) -> list[dict[str, Any]]:
    if store is None or not store.exists():
        return []
    from telemetry.factstore import read_all

    try:
        return read_all(store)
    except (OSError, ValueError, sqlite3.Error):
        return []


def _ledger_rows(ledger: Path, today: date) -> tuple[list[str], list[dict[str, str]]]:
    """(text of each active ledger row, the rows past their due date). A row is past
    due whether or not it has ever been scored: either way it needs a decision."""
    from telemetry import graduation

    active = graduation.active_rows(_read(ledger))
    overdue = [
        {"change": row.change, "due": due.isoformat()}
        for row in active
        if today > (due := graduation.due_date(row))
    ]
    return [f"{row.change} {row.metric} {row.status}" for row in active], overdue


def write(sounding_root: Path, store: Path | None = None) -> Path:
    """Collect and write loop-status.json. Returns the path written."""
    path = sounding_root / "telemetry" / STATUS_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(collect(sounding_root, store), indent=1) + "\n")
    return path

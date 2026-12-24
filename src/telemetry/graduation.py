"""Ledger auto-graduation: the one change the metacognition loop applies unattended.

An active tooling-ledger row is moved to `tooling-ledger-log.md` as `verified` when
its typed verdict has read `confirmed` on registered signals for
`STREAK_SPAN_DAYS`, which is two insights runs in a row. Every move writes a
`graduate_ledger_row` row to `actions.jsonl`. Nothing else is auto-applied: a row
that fails, trends, names an unregistered signal or whose lever was never applied
stays where it is, for `/meta-retro` to propose on.

The verdicts come from the `experiment_verdicts` table, which `telemetry --facts`
appends to on every run. This module scores nothing itself, so it cannot graduate a
row on a reading the dashboard does not also show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import structlog

from telemetry import actions, signals
from telemetry.atomic import write_text_atomic
from telemetry.verdicts import VERDICT_CONFIRMED, parse_metric

log = structlog.get_logger(__name__)

ACTION = "graduate_ledger_row"

# The confirmed streak must cover this many days from its first run to its last.
# Insights is due every 4 days, so this is two insights runs in a row. `--facts`
# scores daily and sometimes several times a day; counting those runs instead
# would graduate a row on two readings taken minutes apart.
STREAK_SPAN_DAYS = 4

# The newest verdict must be this recent. An older one means scoring has stopped,
# and a streak that ended a month ago says nothing about today.
FRESH_WITHIN_DAYS = 2

# Not `## R<N>`: loop_status reads those headers as retro rounds.
SECTION_PREFIX = "## Auto-graduated — "
_SECTION_NOTE = (
    "Moved here by `uv run telemetry --graduate`, not by a retro round: each row's "
    f"typed verdict read `confirmed` on registered signals for {STREAK_SPAN_DAYS} days "
    "or more. Each move is a `graduate_ledger_row` row in `actions.jsonl`."
)
_LOG_TABLE_HEADER = "| Date | Change | Area | Verdict | Evidence |\n|---|---|---|---|---|"

_ROW = re.compile(r"^\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|\s*$")
_ROW_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# The ledger's own convention: a row whose lever is only proposed stays a hypothesis.
_LEVER_NOT_APPLIED = re.compile(r"\bPROPOSED\b|(?i:\bnot (?:yet )?(?:applied|deployed)\b)")


@dataclass(frozen=True)
class LedgerRow:
    """One active ledger row, with the line it came from."""

    line: str
    date: str
    change: str
    area: str
    metric: str
    status: str


@dataclass(frozen=True)
class Decision:
    """What graduation decided for one active row, and why."""

    row: LedgerRow
    graduate: bool
    reason: str
    evidence: str = ""
    confirmed_since: str = ""
    confirmed_runs: int = 0


def active_rows(ledger_text: str) -> list[LedgerRow]:
    """The dated rows of the active ledger table. Header and prose lines are not rows."""
    rows = []
    for line in ledger_text.splitlines():
        m = _ROW.match(line)
        if not m:
            continue
        day, change, area, metric, status = (m.group(i).strip() for i in range(1, 6))
        if not _ROW_DATE.match(day):
            continue
        # Stripped the way dashboard.sources.parse_ledger strips it, because that is
        # the metric text the verdict rows carry.
        rows.append(LedgerRow(line, day, change, area, metric.strip("`") or "—", status))
    return rows


def _run_day(verdict_row: dict[str, Any]) -> date | None:
    try:
        return datetime.fromisoformat(str(verdict_row.get("run_at", ""))).date()
    except ValueError:
        return None


def _not_eligible(row: LedgerRow) -> str | None:
    """Why *row* can never graduate as written, whatever its verdicts say. None if it can."""
    if _LEVER_NOT_APPLIED.search(row.change) or _LEVER_NOT_APPLIED.search(row.status):
        return "lever not applied: the row says it is only proposed"
    clauses = parse_metric(row.metric)
    if not clauses:
        return "no typed metric to score"
    for clause in clauses:
        state = signals.state_of(clause.signal)
        if state != signals.REGISTERED:
            return f"signal `{clause.signal}` is {state}"
    return None


def decide(row: LedgerRow, verdicts: list[dict[str, Any]], today: date) -> Decision:
    """Whether *row* graduates today. `verdicts` is the whole verdict table, oldest first."""
    if reason := _not_eligible(row):
        return Decision(row, False, reason)

    history = [
        v
        for v in verdicts
        if v.get("experiment") == row.change and v.get("date") == row.date and _run_day(v)
    ]
    if not history:
        return Decision(row, False, "never scored")
    history.sort(key=lambda v: str(v["run_at"]))

    # The streak ends at the newest run and stops at the first run that was not
    # `confirmed`, or that scored a different metric: a rewritten row starts again.
    streak: list[dict[str, Any]] = []
    for verdict in reversed(history):
        if verdict.get("verdict") != VERDICT_CONFIRMED or verdict.get("metric") != row.metric:
            break
        streak.append(verdict)
    newest = history[-1]
    if not streak:
        if newest.get("metric") != row.metric:
            return Decision(row, False, "not scored since its metric was rewritten")
        return Decision(row, False, f"latest verdict is {newest.get('verdict')}")

    last_day = _run_day(streak[0])
    first_day = _run_day(streak[-1])
    assert last_day and first_day  # history keeps only rows with a readable run_at
    if (today - last_day).days > FRESH_WITHIN_DAYS:
        return Decision(row, False, f"last scored {last_day.isoformat()}: scoring has stopped")
    span = (last_day - first_day).days
    if span < STREAK_SPAN_DAYS:
        return Decision(
            row,
            False,
            f"confirmed for {span} of {STREAK_SPAN_DAYS} days (since {first_day.isoformat()})",
            confirmed_since=first_day.isoformat(),
            confirmed_runs=len(streak),
        )
    return Decision(
        row,
        True,
        f"confirmed on {len(streak)} runs in a row, "
        f"{first_day.isoformat()} to {last_day.isoformat()}",
        evidence=str(streak[0].get("evidence", "")),
        confirmed_since=first_day.isoformat(),
        confirmed_runs=len(streak),
    )


def _cell(text: str) -> str:
    """A value made safe for one Markdown table cell."""
    return " ".join(text.replace("|", "/").split())


def _log_row(decision: Decision) -> str:
    row = decision.row
    evidence = f"`{_cell(row.metric)}` — auto-graduated: {decision.reason}."
    if decision.evidence:
        evidence += f" Last reading: {_cell(decision.evidence)}."
    return f"| {row.date} | {row.change} | {row.area} | verified | {evidence} |"


def _append_to_log(log_text: str, rows: list[str], today: date) -> str:
    """Add *rows* under today's auto-graduation section, opening it if it is not the last."""
    header = SECTION_PREFIX + today.isoformat()
    lines = log_text.rstrip("\n").splitlines()
    last_header = next((ln for ln in reversed(lines) if ln.startswith("## ")), None)
    if last_header == header and lines and lines[-1].startswith("|"):
        return "\n".join([*lines, *rows]) + "\n"
    section = [header, "", _SECTION_NOTE, "", _LOG_TABLE_HEADER, *rows]
    return "\n".join([*lines, "", *section] if lines else section) + "\n"


def graduate(
    ledger_path: Path,
    log_path: Path,
    actions_log: Path,
    verdicts: list[dict[str, Any]],
    *,
    today: date,
    dry_run: bool = False,
) -> list[Decision]:
    """Decide every active row and move the ones that graduate. Returns every decision.

    The log is written before the ledger, so a crash between the two leaves a row in
    both files, where the next run or a reader can see it, and never in neither.
    """
    if not ledger_path.exists():
        return []
    ledger_text = ledger_path.read_text(encoding="utf-8")
    decisions = [decide(row, verdicts, today) for row in active_rows(ledger_text)]
    moving = [d for d in decisions if d.graduate]
    if not moving or dry_run:
        return decisions

    log_text = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    write_text_atomic(log_path, _append_to_log(log_text, [_log_row(d) for d in moving], today))

    gone = {d.row.line for d in moving}
    kept = [ln for ln in ledger_text.splitlines() if ln not in gone]
    write_text_atomic(ledger_path, "\n".join(kept) + "\n")

    for decision in moving:
        record = actions._log_record(
            ACTION,
            {
                "experiment": decision.row.change[:120],
                "date": decision.row.date,
                "metric": decision.row.metric,
            },
            actions.OUTCOME_ACTED,
            decision.reason,
            decision.evidence,
        )
        actions._append_action_log(record, actions_log, dry_run=False)
        log.info("graduation.row_graduated", date=decision.row.date, metric=decision.row.metric)
    return decisions

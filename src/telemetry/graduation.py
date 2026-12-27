"""Ledger auto-graduation: the one change the metacognition loop applies unattended.

An active tooling-ledger row is moved to `tooling-ledger-log.md` as `verified` when
its typed verdict has read `confirmed` on registered signals for
`STREAK_SPAN_DAYS`, which is two insights runs in a row, and still reads `confirmed`
on the sessions after the first of those runs alone (#213): each reading covers
everything since the row started, so without that the two are mostly the same
sessions. A row that has read `failed`
for as long is moved too, once its due date has passed: as `failed`, or as
`made-worse` when its reading moved away from the target while it was scored (#180).
Before that rule a failing row stayed in the active ledger until a person closed it,
so the archive recorded successes on its own and failures only at a retro.

Every move writes a `graduate_ledger_row` row to `actions.jsonl`. Nothing else is
auto-applied: a row that trends, names an unregistered signal or whose lever was
never applied stays where it is, for `/meta-retro` to propose on.

The verdicts come from the `experiment_verdicts` table, which `telemetry --facts`
appends to on every run. The one thing scored here is that second window, which can
only hold a row back: no row graduates on a reading the dashboard does not show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

from telemetry import actions, signals
from telemetry.atomic import write_text_atomic
from telemetry.signals import SignalSources
from telemetry.verdicts import VERDICT_CONFIRMED, VERDICT_FAILED, parse_metric, score_metric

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

# What the archive's Verdict cell says. `made-worse` is a failure whose reading also
# moved away from its target; the Experiments tab counts both against the hit rate.
ARCHIVE_VERIFIED = "verified"
ARCHIVE_FAILED = "failed"
ARCHIVE_MADE_WORSE = "made-worse"

# A row with no `due <date>` in its Status is due this long after it was written:
# the ledger's own convention of two retro rounds.
DEFAULT_DUE_DAYS = 10

# Not `## R<N>`: loop_status reads those headers as retro rounds.
# The most rows one run may move. Graduation is the one change the loop applies with no
# person present, in files git does not track: a scoring bug or a mis-registered signal
# must not be able to empty the active ledger in one run. Rows over the cap stay, with
# this in their reason, and are next in line on the following run.
MAX_GRADUATIONS_PER_RUN = 3
HELD_OVER_CAP = "held for review: over the per-run cap"

SECTION_PREFIX = "## Auto-graduated — "
_SECTION_NOTE = (
    "Moved here by `uv run telemetry --graduate`, not by a retro round: each row's "
    f"typed verdict read the same on registered signals for {STREAK_SPAN_DAYS} days or "
    "more: `confirmed` for a `verified` row, `failed` past the due date for a `failed` "
    "or `made-worse` row. Each move is a `graduate_ledger_row` row in `actions.jsonl`."
)
_LOG_TABLE_HEADER = "| Date | Change | Area | Verdict | Evidence |\n|---|---|---|---|---|"

_ROW = re.compile(r"^\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|\s*$")
_ROW_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# The ledger's own convention: a row whose lever is only proposed stays a hypothesis.
_LEVER_NOT_APPLIED = re.compile(r"\bPROPOSED\b|(?i:\bnot (?:yet )?(?:applied|deployed)\b)")
_DUE = re.compile(r"\b(?:due|by) (\d{4}-\d{2}-\d{2})\b")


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
    # The archive's Verdict cell for a row that moves: one of the ARCHIVE_* words.
    verdict: str = ""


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


def due_date(row: LedgerRow) -> date:
    """When *row* has to be decided: its `due <date>`, or the default after its start."""
    for cell in (row.status, row.metric):
        if m := _DUE.search(cell):
            try:
                return date.fromisoformat(m.group(1))
            except ValueError:
                continue
    return date.fromisoformat(row.date) + timedelta(days=DEFAULT_DUE_DAYS)


def _reading(verdict_row: dict[str, Any], signal: str) -> float | None:
    """The value the scorer wrote for *signal* in this run's evidence, if it wrote one."""
    m = re.search(re.escape(signal) + r"=(-?\d+(?:\.\d+)?)", str(verdict_row.get("evidence", "")))
    return float(m.group(1)) if m else None


def _moved_away(row: LedgerRow, runs: list[dict[str, Any]]) -> str | None:
    """How a failing ratio moved away from its target over *runs* (oldest first), or None.

    Only a one-clause `ratio:` row is read. A ratio is a rate, so two readings compare.
    A count since the start date only grows, and would read as worse on every row.
    """
    clauses = parse_metric(row.metric)
    if len(clauses) != 1 or clauses[0].metric_type != "ratio" or clauses[0].comparator is None:
        return None
    first, last = (_reading(run, clauses[0].signal) for run in (runs[0], runs[-1]))
    if first is None or last is None:
        return None
    worse = last > first if clauses[0].comparator == "below" else last < first
    if not worse:
        return None
    return f"{first:g}% on {_run_day(runs[0])} to {last:g}% on {_run_day(runs[-1])}"


def _unsized(verdict: dict[str, Any], row: LedgerRow) -> bool:
    """A `confirmed` ratio reading stored before readings carried a sample size (#213)."""
    return (
        verdict.get("verdict") == VERDICT_CONFIRMED
        and any(c.metric_type == "ratio" for c in parse_metric(row.metric))
        and ", n=" not in str(verdict.get("evidence", ""))
    )


def _streak(history: list[dict[str, Any]], row: LedgerRow) -> list[dict[str, Any]]:
    """The newest runs that all read the newest verdict on the row's metric, newest first.

    It stops at the first run that read something else, or that scored a different
    metric: a rewritten row starts again. It stops too at a run scored with another
    calculation version of a signal (#195): the two readings measured different things.
    A `confirmed` ratio reading with no sample size ends it as well, unless it is the
    newest one.
    """
    wanted = history[-1].get("verdict")
    versions = history[-1].get("versions")
    streak: list[dict[str, Any]] = []
    for verdict in reversed(history):
        if verdict.get("verdict") != wanted or verdict.get("metric") != row.metric:
            break
        if not signals.same_calculation(verdict.get("versions"), versions):
            break
        if streak and _unsized(verdict, row):
            break
        streak.append(verdict)
    return streak


def _closing_verdict(
    row: LedgerRow, same_metric: list[dict[str, Any]], today: date
) -> tuple[str, str] | str:
    """`(archive verdict, extra reason)` for a row that failed its span, or why it waits."""
    due = due_date(row)
    if today <= due:
        return f"failing, and not yet due: archived as failed if it still fails after {due}"
    if moved := _moved_away(row, same_metric):
        return ARCHIVE_MADE_WORSE, f"; past its due date {due}; moved away from its target, {moved}"
    return ARCHIVE_FAILED, f"; past its due date {due}"


def decide(
    row: LedgerRow,
    verdicts: list[dict[str, Any]],
    today: date,
    sources: SignalSources,
) -> Decision:
    """Whether *row* leaves the ledger today. `verdicts` is the whole verdict table and
    `sources` is what the second window of a confirmed streak is scored on."""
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

    newest = history[-1]
    if newest.get("metric") != row.metric:
        return Decision(row, False, "not scored since its metric was rewritten")
    word = str(newest.get("verdict"))
    if word not in (VERDICT_CONFIRMED, VERDICT_FAILED):
        reason = f"latest verdict is {word}"
        if today > (due := due_date(row)):
            reason += f"; overdue since {due}, so it needs a decision at the next retro"
        return Decision(row, False, reason)

    return _decide_streak(row, history, word, today, sources)


def _decide_streak(
    row: LedgerRow,
    history: list[dict[str, Any]],
    word: str,
    today: date,
    sources: SignalSources,
) -> Decision:
    """The decision for a row whose newest verdict, *word*, is confirmed or failed."""
    streak = _streak(history, row)
    last_day = _run_day(streak[0])
    first_day = _run_day(streak[-1])
    assert last_day and first_day  # history keeps only rows with a readable run_at
    if (today - last_day).days > FRESH_WITHIN_DAYS:
        return Decision(row, False, f"last scored {last_day.isoformat()}: scoring has stopped")
    span = (last_day - first_day).days
    confirmed = word == VERDICT_CONFIRMED
    since_day = first_day.isoformat() if confirmed else ""
    since_runs = len(streak) if confirmed else 0
    if span < STREAK_SPAN_DAYS:
        reason = f"{word} for {span} of {STREAK_SPAN_DAYS} days (since {first_day.isoformat()})"
        return Decision(row, False, reason, confirmed_since=since_day, confirmed_runs=since_runs)

    held = (
        f"{word} on {len(streak)} runs in a row, {first_day.isoformat()} to {last_day.isoformat()}"
    )
    evidence = str(streak[0].get("evidence", ""))
    if confirmed:
        # The first run of the streak read the sessions up to its own day. These are the
        # ones after it, so the two windows share none.
        later = score_metric(row.metric, sources, since=first_day.isoformat())
        if later.verdict != VERDICT_CONFIRMED:
            reason = (
                f"{held}, but the sessions after {first_day.isoformat()} alone read "
                f"{later.verdict}: {later.evidence}"
            )
            return Decision(
                row, False, reason, confirmed_since=since_day, confirmed_runs=since_runs
            )
        return Decision(
            row,
            True,
            held,
            evidence=evidence,
            verdict=ARCHIVE_VERIFIED,
            confirmed_since=since_day,
            confirmed_runs=since_runs,
        )
    # Only runs on the newest calculation: a reading from an older version is not a
    # point the newest one moved away from.
    comparable = [
        v
        for v in history
        if v.get("metric") == row.metric
        and signals.same_calculation(v.get("versions"), history[-1].get("versions"))
    ]
    closing = _closing_verdict(row, comparable, today)
    if isinstance(closing, str):
        return Decision(row, False, closing)
    archive_verdict, extra = closing
    return Decision(row, True, held + extra, evidence=evidence, verdict=archive_verdict)


def _cell(text: str) -> str:
    """A value made safe for one Markdown table cell."""
    return " ".join(text.replace("|", "/").split())


def _log_row(decision: Decision) -> str:
    row = decision.row
    evidence = f"`{_cell(row.metric)}` — auto-graduated: {decision.reason}."
    if decision.evidence:
        evidence += f" Last reading: {_cell(decision.evidence)}."
    return f"| {row.date} | {row.change} | {row.area} | {decision.verdict} | {evidence} |"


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
    sources: SignalSources,
    dry_run: bool = False,
) -> list[Decision]:
    """Decide every active row and move the ones that graduate. Returns every decision.

    The log is written before the ledger, so a crash between the two leaves a row in
    both files, where the next run or a reader can see it, and never in neither.
    """
    if not ledger_path.exists():
        return []
    ledger_text = ledger_path.read_text(encoding="utf-8")
    decisions = [decide(row, verdicts, today, sources) for row in active_rows(ledger_text)]
    eligible = [d for d in decisions if d.graduate]
    over_cap = {id(d) for d in eligible[MAX_GRADUATIONS_PER_RUN:]}
    decisions = [
        replace(
            d,
            graduate=False,
            reason=f"{HELD_OVER_CAP} of {MAX_GRADUATIONS_PER_RUN} ({d.reason})",
        )
        if id(d) in over_cap
        else d
        for d in decisions
    ]
    moving = [d for d in decisions if d.graduate]
    if not moving or dry_run:
        return decisions

    # .sounding/ is git-ignored, so there is no history to revert a wrong graduation.
    # The day's first run keeps the ledger as it was; later runs leave that copy alone.
    backup = ledger_path.with_name(f"{ledger_path.name}.bak-{today.isoformat()}")
    if not backup.exists():
        write_text_atomic(backup, ledger_text)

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
                "verdict": decision.verdict,
            },
            actions.OUTCOME_ACTED,
            decision.reason,
            decision.evidence,
        )
        actions._append_action_log(record, actions_log, dry_run=False)
        log.info(
            "graduation.row_graduated",
            date=decision.row.date,
            metric=decision.row.metric,
            verdict=decision.verdict,
        )
    return decisions


# --- Re-check of what the archive calls verified (#180) -------------------------------

_ARCHIVED_METRIC = re.compile(r"^`([^`]+)`")


@dataclass(frozen=True)
class Recheck:
    """One archived `verified` row scored again on today's data."""

    date: str
    change: str
    metric: str
    verdict: str  # a VERDICT_* word, or "" when the row cannot be scored again
    evidence: str


def recheck_verified(log_text: str, sources: SignalSources) -> list[Recheck]:
    """Score every archived `verified` row again, on the data since its start date.

    A row is scored only when its Evidence cell opens with the typed metric and every
    signal in it is registered. The rest come back with an empty verdict and the reason:
    they were verified by a person reading a file or a count, and nothing can repeat that.
    This reads the archive and changes nothing in it.
    """
    out: list[Recheck] = []
    for line in log_text.splitlines():
        m = _ROW.match(line)
        if not m:
            continue
        day, change, _area, verdict, evidence = (m.group(i).strip() for i in range(1, 6))
        if not _ROW_DATE.match(day) or verdict.strip("*").lower() != ARCHIVE_VERIFIED:
            continue
        found = _ARCHIVED_METRIC.match(evidence)
        metric = found.group(1) if found else ""
        clauses = parse_metric(metric)
        if not clauses:
            out.append(Recheck(day, change, metric, "", "no typed metric in the Evidence cell"))
            continue
        states = {c.signal: signals.state_of(c.signal) for c in clauses}
        blocked = [
            f"`{name}` is {state}" for name, state in states.items() if state != signals.REGISTERED
        ]
        if blocked:
            out.append(Recheck(day, change, metric, "", "; ".join(blocked)))
            continue
        scored = score_metric(metric, sources, since=day)
        out.append(Recheck(day, change, metric, scored.verdict, scored.evidence))
    return out

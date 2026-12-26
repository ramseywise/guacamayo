"""Evidence that a graduated change caused its drop, and that the drop lasts (#194).

A graduated ledger row shows that a metric crossed its target after a change. It does not
show that the change caused it. This module records, for each row that graduates, the
readings that a claim of cause needs beside the verdict:

- **before and after**: the same signal over the window since the change and over a window
  of the same length before it, with the session count behind each number;
- **the trend before the change**: three windows of that length, so a metric that was
  already moving is visible;
- **a comparison reading**: the same signal over the same window, on sessions the change
  could not reach. A ledger row names the repos its change reaches with `scope: <repo>` in
  its Status cell; the comparison group is every other repo. A row with no scope, or whose
  signal is not read from rows that carry a repo, has no comparison group, and the record
  says why. None is invented;
- **the net change**: where there is a comparison group, the change in the scoped repos
  minus the change in the other repos over the same two windows (a difference in
  differences). It takes out whatever moved every repo alike, and nothing else. A signal
  that is a plain count gets none, since groups of different size do not move by the same
  amount;
- **rechecks** 4 and 8 weeks after graduation, stored beside the original verdict.

The record lives in `.sounding/telemetry/graduation-evidence.json`. `render_table` turns it
into the tracked page `docs/loop-evidence.md`, which names no private repo.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from telemetry import signals
from telemetry.atomic import write_text_atomic
from telemetry.graduation import ACTION, LedgerRow
from telemetry.repos import mentions_private
from telemetry.signal_types import (
    KIND_ACTIONS,
    KIND_HOOKLOG,
    KIND_REPOFILE,
    PERCENT,
    Signal,
    SignalSources,
    short_window,
    with_unit,
)
from telemetry.verdicts import parse_metric, score_metric

EVIDENCE_FILE = "graduation-evidence.json"
DOC_PATH = Path(__file__).resolve().parents[2] / "docs" / "loop-evidence.md"

# Windows of the row's own length read before the change. The newest is the "before" reading.
TREND_WINDOWS = 3
RECHECK_WEEKS = (4, 8)
# The table the issue asks for is read as evidence from this many rows up.
ROWS_NEEDED = 5

_SCOPE = re.compile(r"\bscope:\s*`?([A-Za-z0-9_-]+(?:\s*,\s*[A-Za-z0-9_-]+)*)")
_UNKNOWN_REPOS = frozenset({"", "unknown"})

NO_GROUP_PRESENT_STATE = (
    "the signal reads files or branches as they are today, so there are no other sessions "
    "to read it on"
)
NO_GROUP_LOG = "the signal reads a log whose rows carry no repo"
NO_GROUP_NO_SCOPE = "the row names no `scope:`, so the change is taken to reach every repo"
NO_HISTORY = "the signal describes the present and has no earlier reading"
NO_DIFFERENCE_COUNT = (
    "the signal is a count, which grows with the number of sessions read, so the two groups "
    "cannot be set against each other"
)
NO_DIFFERENCE_DATA = "one of the four readings has no data"


def scope_of(row: LedgerRow) -> list[str]:
    """The repos a row says its change reaches: `scope: a, b` in its Status cell."""
    found = _SCOPE.search(row.status)
    if not found:
        return []
    return [name.strip().lower() for name in found.group(1).split(",") if name.strip()]


def _session_repo(row: dict[str, Any]) -> str:
    """A session's repo: the last part of `project`, which is a name or a path."""
    return Path(str(row.get("project") or "")).name.lower()


def _by_repo(sources: SignalSources, keep: Callable[[str], bool]) -> SignalSources:
    """The rows of *sources* whose repo passes *keep*. The logs carry no repo on their rows
    and are emptied."""

    def kept(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in rows if keep(str(r.get("repo") or "").lower())]

    return replace(
        sources,
        sessions=[r for r in sources.sessions if keep(_session_repo(r))],
        git_activity=kept(sources.git_activity),
        prs=kept(sources.prs),
        issues=kept(sources.issues),
        findings=kept(sources.findings),
        branches=kept(sources.branches),
        hook_log=[],
        hook_pass_log=[],
        actions=[],
    )


def outside(sources: SignalSources, repos: list[str]) -> SignalSources:
    """The rows of *sources* from repos other than *repos*: the comparison group.

    A session whose repo is unknown is left out, since nothing places it outside the
    change.
    """
    excluded = set(repos) | _UNKNOWN_REPOS
    return _by_repo(sources, lambda repo: repo not in excluded)


def inside(sources: SignalSources, repos: list[str]) -> SignalSources:
    """The rows of *sources* from *repos*: the sessions the change reaches."""
    scope = set(repos)
    return _by_repo(sources, lambda repo: repo in scope)


def _no_group_reason(sig: Signal, scope: list[str]) -> str | None:
    """Why *sig* has no comparison group for a change with this scope, or None if it has."""
    if sig.snapshot or sig.kind in (KIND_REPOFILE, "presence"):
        return NO_GROUP_PRESENT_STATE
    if sig.kind in (KIND_HOOKLOG, KIND_ACTIONS):
        return NO_GROUP_LOG
    if not scope:
        return NO_GROUP_NO_SCOPE
    return None


def _reading(name: str, sources: SignalSources, start: str, end: str) -> dict[str, Any]:
    """One signal over the rows dated after *start* and up to *end*, with its session count."""
    window = sources.since(start, end)
    days = window.session_days()
    coverage = signals.coverage_of(name, window)
    return {
        "value": signals.resolve(name, window),
        **({"coverage": coverage} if coverage else {}),
        "sessions": len(window.sessions),
        "days": len(days),
        "first_day": days[0] if days else None,
        "from": start,
        "to": end,
    }


def _signal_evidence(
    sig: Signal, sources: SignalSources, start: date, today: date, scope: list[str]
) -> dict[str, Any]:
    span = max((today - start).days, 1)
    after = _reading(sig.name, sources, start.isoformat(), today.isoformat())
    out: dict[str, Any] = {
        "signal": sig.name,
        "version": sig.version,
        "rebuildable": bool(sig.definition and sig.definition.rebuildable),
        "after": after,
    }
    if sig.snapshot or sig.kind in (KIND_REPOFILE, "presence"):
        out["before"] = None
        out["trend"] = []
        out["no_history"] = NO_HISTORY
    else:
        edges = [start - timedelta(days=span * i) for i in range(TREND_WINDOWS, -1, -1)]
        out["trend"] = [
            _reading(sig.name, sources, a.isoformat(), b.isoformat())
            for a, b in itertools.pairwise(edges)
        ]
        out["before"] = out["trend"][-1]

    reason = _no_group_reason(sig, scope)
    if reason:
        out["comparison"] = {"value": None, "sessions": 0, "reason": reason}
        out["difference"] = {"value": None, "reason": reason}
    else:
        group = _reading(sig.name, outside(sources, scope), start.isoformat(), today.isoformat())
        if group["value"] is None:
            group["reason"] = "the other repos have no data for this signal in the window"
        out["comparison"] = group
        out["difference"] = _difference(sig, sources, start, today, scope)
    return out


def _difference(
    sig: Signal, sources: SignalSources, start: date, today: date, scope: list[str]
) -> dict[str, Any]:
    """The change in the scoped repos minus the change in the other repos.

    Four readings of one signal: each group over the window since the change and over the
    window of the same length before it. `value` is (scope after - scope before) -
    (others after - others before), in the signal's own unit (points, for a percentage).
    It is None, with the reason, when a reading has no data or the signal is a count.

    The before and after readings beside it in the record cover every repo, because that
    is what the verdict scored; these cover each group alone.
    """
    if sig.definition and sig.definition.count:
        return {"value": None, "reason": NO_DIFFERENCE_COUNT}
    span = max((today - start).days, 1)
    earlier = (start - timedelta(days=span)).isoformat()
    out: dict[str, Any] = {}
    for name, group in (("scope", inside(sources, scope)), ("others", outside(sources, scope))):
        out[name] = {
            "before": _reading(sig.name, group, earlier, start.isoformat()),
            "after": _reading(sig.name, group, start.isoformat(), today.isoformat()),
        }
    values = [out[g][w]["value"] for g in ("scope", "others") for w in ("before", "after")]
    if any(v is None for v in values):
        return out | {"value": None, "reason": NO_DIFFERENCE_DATA}
    scope_before, scope_after, others_before, others_after = values
    return out | {"value": (scope_after - scope_before) - (others_after - others_before)}


def collect(row: LedgerRow, verdict: str, sources: SignalSources, today: date) -> dict[str, Any]:
    """The evidence record for one row, as of *today*. *verdict* is the archive's word."""
    start = date.fromisoformat(row.date)
    scope = scope_of(row)
    clauses = parse_metric(row.metric)
    readings = []
    for clause in clauses:
        sig = signals.lookup(clause.signal)
        if sig is None or sig.resolver is None:
            continue
        entry = _signal_evidence(sig, sources, start, today, scope)
        entry["comparator"] = clause.comparator
        entry["threshold"] = clause.threshold
        entry["is_percent"] = clause.is_percent
        readings.append(entry)
    return {
        "experiment": row.change,
        "date": row.date,
        "area": row.area,
        "metric": row.metric,
        "verdict": verdict,
        "graduated_on": today.isoformat(),
        "scope": scope,
        "signals": readings,
        "rechecks": {},
    }


def load(path: Path) -> list[dict[str, Any]]:
    """Every evidence record, oldest graduation first. An absent file is no records."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("rows", []))


def _save(path: Path, rows: list[dict[str, Any]]) -> None:
    rows = sorted(rows, key=lambda r: (r.get("graduated_on", ""), r.get("date", "")))
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps({"rows": rows}, indent=1) + "\n")


def record(path: Path, entry: dict[str, Any]) -> None:
    """Store *entry*, replacing an earlier record of the same row."""
    key = (entry["experiment"], entry["date"])
    rows = [r for r in load(path) if (r.get("experiment"), r.get("date")) != key]
    _save(path, [*rows, entry])


# --- Rechecks ---------------------------------------------------------------------------


def due_rechecks(entry: dict[str, Any], today: date) -> list[int]:
    """The recheck weeks that have come round for *entry* and are not yet stored."""
    graduated = date.fromisoformat(entry["graduated_on"])
    done = entry.get("rechecks", {})
    return [
        weeks
        for weeks in RECHECK_WEEKS
        if today >= graduated + timedelta(weeks=weeks) and str(weeks) not in done
    ]


def run_rechecks(
    path: Path, sources: SignalSources, today: date
) -> list[tuple[dict[str, Any], int]]:
    """Score and store every recheck that is due. Returns `(entry, weeks)` for each stored.

    The verdict is the row's own metric scored again on everything since its start date.
    The reading beside it covers only the time since graduation, so a drop that has not
    lasted shows even when the whole period still meets the target. When two rechecks
    are due at once the job did not run in time for the first: it is stored as missed,
    never filled with the later reading.
    """
    rows = load(path)
    stored: list[tuple[dict[str, Any], int]] = []
    for entry in rows:
        due = due_rechecks(entry, today)
        if not due:
            continue
        rechecks = entry.setdefault("rechecks", {})
        for weeks in due[:-1]:
            rechecks[str(weeks)] = {"missed": True, "on": today.isoformat()}
        weeks = due[-1]
        scored = score_metric(entry["metric"], sources, since=entry["date"])
        names = [s["signal"] for s in entry.get("signals", [])]
        rechecks[str(weeks)] = {
            "on": today.isoformat(),
            "verdict": scored.verdict,
            "evidence": scored.evidence,
            "versions": signals.versions_text(names),
            "readings": [
                {"signal": name} | _reading(name, sources, entry["graduated_on"], today.isoformat())
                for name in names
            ],
        }
        stored.append((entry, weeks))
    if stored:
        _save(path, rows)
    return stored


# --- The published table ----------------------------------------------------------------

_LIMITS = """\
## What this table cannot show

- **One developer.** Every session is one person's work. A change in what that person
  worked on moves these numbers as much as any rule or hook does.
- **No randomisation.** No session was assigned to have the change or not. The comparison
  group is other repos, which differ from the changed repo in more than the change. A
  comparison reading that stayed flat while the changed group moved is consistent with
  the change having caused the move. It does not prove it.
- **Small counts.** The session count is beside each number. A reading on fewer than about
  30 sessions moves by several points from one long session.
- **No comparison for most rows.** A rule in the global instructions reaches every repo,
  and a signal read from a log or from files has no other group to be read on. Those rows
  say so. For them the only evidence is before against after, and the trend before.
- **The net change is arithmetic, not a test.** It is the change in the scoped repos minus
  the change in the other repos. It reads as the effect of the change only if the two
  groups would have moved alike without it, which nothing here checks, and it has no
  interval: with one developer and a handful of repos there is no honest one to give.
  The sessions behind each of its four readings are beside it.
- **Readings marked † depend on files or logs as they are today**, not as they were in
  the window, so the before reading is an estimate.
- **The windows are chosen after the fact.** The after window ends on the day the row
  graduated, which is the day its verdict had held for four days. A window that ends on a
  good reading overstates the effect; the rechecks at 4 and 8 weeks are the correction.
"""


def _number(reading: dict[str, Any] | None, unit: str, dagger: str = "") -> str:
    if not reading:
        return "none"
    if reading.get("missed"):
        return "not run in time"
    value = reading.get("value")
    sessions = reading.get("sessions", 0)
    shown = "no data" if value is None else with_unit(f"{value:g}", unit) + dagger
    # Records from before 2026-12-26 hold no day count, so they get no label.
    label = short_window(reading.get("days", 0), reading.get("first_day"))
    notes = [f"{sessions} sessions", label, reading.get("coverage")]
    return f"{shown} ({', '.join(note for note in notes if note)})"


def _trend(sig: dict[str, Any], unit: str) -> str:
    trend = sig.get("trend") or []
    if not trend:
        return sig.get("no_history", "none")
    values = [r.get("value") for r in trend]
    text = " → ".join("no data" if v is None else with_unit(f"{v:g}", unit) for v in values)
    text += f" ({', '.join(str(r.get('sessions', 0)) for r in trend)} sessions)"
    known = [v for v in values if v is not None]
    if len(known) >= 2 and sig.get("comparator") in ("below", "above"):
        toward = known[-1] < known[0] if sig["comparator"] == "below" else known[-1] > known[0]
        if toward:
            text += ". **Already moving toward the target before the change.**"
    return text


def _comparison(sig: dict[str, Any], unit: str) -> str:
    group = sig.get("comparison") or {}
    if group.get("value") is None:
        return f"None: {group.get('reason', 'not recorded')}."
    return f"{_number(group, unit)} in other repos"


def _signed(value: float, unit: str) -> str:
    return with_unit(f"{value:+.3g}", "points" if unit == PERCENT else unit)


def _net_change(sig: dict[str, Any], unit: str) -> str:
    diff = sig.get("difference")
    if diff is None:
        return "None: recorded before this column existed."
    if diff.get("value") is None:
        return f"None: {diff.get('reason', 'not recorded')}."
    changes = []
    for name, label in (("scope", "scoped repos"), ("others", "other repos")):
        before, after = diff[name]["before"], diff[name]["after"]
        changes.append(
            f"{label} {_signed(after['value'] - before['value'], unit)} "
            f"({before['sessions']} then {after['sessions']} sessions)"
        )
    return f"**{_signed(diff['value'], unit)}**: {changes[0]}, {changes[1]}"


def _recheck(entry: dict[str, Any], weeks: int, unit_by_signal: dict[str, str]) -> str:
    check = entry.get("rechecks", {}).get(str(weeks))
    if check is None:
        due = date.fromisoformat(entry["graduated_on"]) + timedelta(weeks=weeks)
        return f"due {due.isoformat()}"
    if check.get("missed"):
        return "not run in time"
    readings = "; ".join(
        _number(r, unit_by_signal.get(r.get("signal", ""), "")) for r in check.get("readings", [])
    )
    text = f"{check.get('verdict')} on {check.get('on')}: {readings} after graduation"
    recorded = ",".join(f"{s['signal']}={s['version']}" for s in entry.get("signals", []))
    if not signals.same_calculation(recorded, check.get("versions")):
        text += ". Calculation changed since graduation: not comparable"
    return text


def _cell(text: str) -> str:
    return " ".join(str(text).replace("|", "/").split())


def _table_row(entry: dict[str, Any], private: set[str]) -> str:
    hidden = mentions_private([entry.get("experiment"), entry.get("metric")], private)
    change = "(names a private repo; withheld)" if hidden else _cell(entry["experiment"])[:220]
    metric = "(withheld)" if hidden else f"`{_cell(entry['metric'])}`"
    sigs = entry.get("signals", [])
    unit = {
        s["signal"]: signals.unit_of(s["signal"]) or (PERCENT if s.get("is_percent") else "")
        for s in sigs
    }

    def per_signal(render: Any) -> str:
        if not sigs:
            return "no scorable signal"
        return "<br>".join(_cell(render(s, unit[s["signal"]])) for s in sigs)

    def before(s: dict[str, Any], unit: str) -> str:
        if not s.get("before"):
            return str(s.get("no_history", "none"))
        return _number(s["before"], unit, "" if s.get("rebuildable") else "†")

    cells = [
        f"{entry['date']}, {_cell(entry.get('area', ''))}<br>{metric}",
        change,
        f"{entry.get('verdict')} on {entry.get('graduated_on')}",
        per_signal(before),
        per_signal(lambda s, u: _number(s.get("after"), u)),
        per_signal(_comparison),
        per_signal(_net_change),
        per_signal(_trend),
        _cell(_recheck(entry, RECHECK_WEEKS[0], unit)),
        _cell(_recheck(entry, RECHECK_WEEKS[1], unit)),
    ]
    return "| " + " | ".join(cells) + " |"


def graduated_without_evidence(rows: list[dict[str, Any]], actions: list[dict[str, Any]]) -> int:
    """How many rows `actions.jsonl` says graduated that have no evidence record."""
    recorded = {(str(r.get("date")), str(r.get("metric"))) for r in rows}
    moved = {
        (str(a.get("target", {}).get("date")), str(a.get("target", {}).get("metric")))
        for a in actions
        if a.get("action") == ACTION and a.get("outcome") == "acted"
    }
    return len(moved - recorded)


def render_table(
    rows: list[dict[str, Any]],
    private: set[str],
    *,
    today: date,
    unrecorded: int = 0,
    preview: bool = False,
) -> str:
    """The page `docs/loop-evidence.md`, from the evidence records.

    With *preview* the rows are active ledger rows read as if they graduated today; the
    Status section says so and the page is not the published one.
    """
    counts = {
        word: sum(1 for r in rows if r.get("verdict") == word)
        for word in ("verified", "failed", "made-worse")
    }
    with_group = sum(
        1
        for r in rows
        if any((s.get("comparison") or {}).get("value") is not None for s in r.get("signals", []))
    )
    lines = [
        "# Loop evidence: did a graduated change cause its drop, and does it last?",
        "",
        "<!-- Generated by `uv run telemetry --loop-evidence` from the graduation evidence",
        "     record. Do not edit: run the command again. -->",
        "",
        f"Generated {today.isoformat()}.",
        "",
        "The metacognition loop moves a tooling-ledger row to the archive when its typed",
        "verdict has held for four days. That shows the metric crossed its target after the",
        "change. This page holds what is known about whether the change caused it: a reading",
        "before and after over windows of the same length, the trend before the change, the",
        "same signal on sessions the change could not reach, and the same metric scored again",
        "4 and 8 weeks later. Each number has its session count beside it. Signal definitions",
        "are in [signals.md](signals.md).",
        "",
        "## Status",
        "",
    ]
    if preview:
        lines += [
            (
                f"**Preview: {len(rows)} active rows, none graduated.** These are the readings "
                "that would be recorded if each row graduated today."
            ),
        ]
    elif not rows:
        lines += [
            "**No row has graduated yet, so there is no evidence to show.** The loop's claim",
            "to improve the metrics it tracks is untested. The first rows are recorded here",
            "when they graduate; nothing on this page is filled in by hand.",
        ]
    else:
        lines += [
            (
                f"{len(rows)} graduated rows: {counts['verified']} verified, {counts['failed']} "
                f"failed, {counts['made-worse']} made worse. {with_group} of {len(rows)} have a "
                "comparison reading; the rest state why they have none."
            ),
        ]
        if len(rows) < ROWS_NEEDED:
            lines += [
                "",
                f"**Fewer than {ROWS_NEEDED} rows: too few to read as evidence either way.**",
            ]
    if unrecorded:
        lines += [
            "",
            (
                f"{unrecorded} rows graduated before this record existed, or their evidence could "
                "not be written. They are not in the table."
            ),
        ]
    if rows:
        lines += [
            "",
            "## Active rows (preview)" if preview else "## Graduated rows",
            "",
            (
                "| Row | Change applied | Verdict | Before | After | Comparison | Net change | Trend "
                f"before the change (oldest first) | Recheck, {RECHECK_WEEKS[0]} weeks | Recheck, "
                f"{RECHECK_WEEKS[1]} weeks |"
            ),
            "|---|---|---|---|---|---|---|---|---|---|",
            *(_table_row(r, private) for r in rows),
            "",
            (
                "Before and after are the same signal over windows of the same length either side "
                "of the row's date, on every repo. Net change is the change in the scoped repos minus the "
                "change in the other repos over those two windows, each group read alone; a "
                "negative figure means the scoped repos fell further. "
                "The trend is three such windows before the change. A recheck "
                "verdict scores the metric on everything since the row's date; the reading beside "
                "it covers only the time since graduation."
            ),
        ]
    lines += ["", _LIMITS]
    return "\n".join(lines)

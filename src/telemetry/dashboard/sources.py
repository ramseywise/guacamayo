"""Parsers for the files the dashboard reads besides the session store: the tooling ledger, review findings, eval results, the actions log and the hook log."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path
from typing import Any

import structlog

from telemetry.factstore import (
    read_verdicts,
)
from telemetry.repos import load_repos
from telemetry.verdicts import parse_metric

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Tooling-ledger experiments
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Experiment:
    """One tooling-ledger experiment row."""

    name: str
    metric: str
    status: str
    date: str


# ---------------------------------------------------------------------------
# Ledger parsing (Step 7)
# ---------------------------------------------------------------------------

_LEDGER_ROW = re.compile(
    r"^\|\s*([^|]+)\s*\|\s*([^|]+)\s*\|\s*([^|]+)\s*\|\s*([^|]+)\s*\|\s*([^|]+)\s*\|"
)
_HEADER_CELL = re.compile(r"^-+$")


def parse_ledger(ledger_path: Path, log_path: Path | None = None) -> list[Experiment]:
    """Parse tooling-ledger.md (and optionally tooling-ledger-log.md) into Experiment rows.

    Active ledger schema: | Date | Change | Area | Metric | Status |
    Log ledger schema:    | Date | Change | Area | Verdict | Evidence |
    Both are 5-column tables. Rows with rollup/batch markers in the date cell are
    skipped (not parseable as individual experiments). Malformed rows degrade to
    'skipped N rows' logged at WARNING — never crash the dashboard build.

    Returns the list deduplicated by (date, name) — the log may contain superseded
    entries that are re-archived from the active ledger.
    """
    experiments: list[Experiment] = []
    skipped = 0

    def _parse_5col_table(text: str, is_log: bool) -> None:
        nonlocal skipped
        for line in text.splitlines():
            m = _LEDGER_ROW.match(line)
            if not m:
                continue
            cells = [m.group(i).strip() for i in range(1, 6)]
            # 5th cell is Status in the active ledger but Evidence in the log —
            # named neutrally because its meaning depends on `is_log` below.
            date_cell, change_cell, _area_cell, metric_cell, evidence_or_status_cell = cells
            # Skip header and separator rows
            if _HEADER_CELL.match(date_cell) or date_cell.lower() in ("date", "---"):
                continue
            if _HEADER_CELL.match(evidence_or_status_cell) or evidence_or_status_cell.lower() in (
                "status",
                "verdict",
                "---",
            ):
                continue
            # Skip rollup/batch rows (not individual experiments)
            if any(kw in date_cell.lower() for kw in ("rollup", "batch", "2026-07 (rollup)")):
                skipped += 1
                continue
            # Guard the cell that actually carries the verdict for this file:
            # metric_cell for the log, the 5th cell for the active ledger.
            verdict_cell = metric_cell if is_log else evidence_or_status_cell
            if not change_cell or not verdict_cell:
                skipped += 1
                continue
            # The two files do NOT share a positional layout:
            #   active: | Date | Change | Area | Metric  | Status   |
            #   log:    | Date | Change | Area | Verdict | Evidence |
            # So for the log the verdict sits in the 4th cell and free-text
            # evidence in the 5th. Reading the 5th as status (the pre-GUA-137
            # behaviour) fed evidence prose into _status_key, which is what
            # produced 40+ "statuses" like `0`, `R3` and `.venv\` and hid 43
            # already-closed verdicts one column over.
            if is_log:
                effective_status = metric_cell
                effective_metric = evidence_or_status_cell.strip("`") or "—"
            else:
                effective_status = evidence_or_status_cell
                effective_metric = metric_cell.strip("`") or "—"
            experiments.append(
                Experiment(
                    name=change_cell,
                    metric=effective_metric,
                    status=effective_status,
                    date=date_cell,
                )
            )

    if not ledger_path.exists():
        log.warning("dashboard.ledger_missing", path=str(ledger_path))
        return []

    try:
        _parse_5col_table(ledger_path.read_text(encoding="utf-8", errors="replace"), is_log=False)
    except (OSError, ValueError) as exc:
        log.warning("dashboard.ledger_parse_error", path=str(ledger_path), error=str(exc))

    if log_path and log_path.exists():
        try:
            _parse_5col_table(log_path.read_text(encoding="utf-8", errors="replace"), is_log=True)
        except (OSError, ValueError) as exc:
            log.warning("dashboard.ledger_log_parse_error", path=str(log_path), error=str(exc))

    if skipped:
        log.warning("dashboard.ledger_rows_skipped", skipped=skipped)

    # Dedup by (date, name) keeping last occurrence (log entries supersede earlier active rows).
    seen: dict[tuple[str, str], int] = {}
    for i, exp in enumerate(experiments):
        seen[(exp.date, exp.name)] = i
    return [experiments[i] for i in sorted(seen.values())]


def _status_key(status: str) -> str:
    """Normalise a ledger status/verdict cell to a comparable vocabulary key.

    Lowercased and stripped of markdown emphasis and trailing punctuation, so
    `**VERIFIED**`, `Confirmed present at ...` and `verified` all collapse to
    `verified`/`confirmed`. Every downstream lookup (_STATUS_ORDER, _BADGE,
    _verdict_of) is keyed lowercase; before GUA-137 this returned
    the raw first token, so capitalised cells silently missed every one of them.
    """
    parts = status.split()
    if not parts:
        return ""
    return parts[0].strip("*`_,.:;()[]").lower()


# Closed verdict vocabulary (GUA-137). RESOLVED_* are the terminal states that
# count toward the graduation rate; OPEN_STATUSES are live experiments awaiting a
# verdict, and EXCLUDED_STATUSES are rows retired without ever being tested, which
# are neither a pass nor a failure and so leave the ratio entirely.
# `partial-verified` and `fixed-pending-commit` are deliberate ledger verdicts whose
# rows say "Graduating" in their own evidence — they are graduations with a caveat,
# not open experiments, so they count as confirmed rather than diluting the backlog.
CONFIRMED_STATUSES = frozenset(
    {"confirmed", "verified", "partial-verified", "fixed-pending-commit"}
)
# `made-worse` is a failure whose reading also moved away from its target (#180).
FAILED_STATUSES = frozenset({"failed", "made-worse"})
INCONCLUSIVE_STATUSES = frozenset({"inconclusive"})
OPEN_STATUSES = frozenset({"hypothesis", "trending", "applied", "fixed"})
# `failed-lever-gone` closes a row whose lever was removed: a verdict about the lever,
# not about the change, so it is no failure of the experiment.
EXCLUDED_STATUSES = frozenset({"superseded", "dropped", "duplicate", "failed-lever-gone"})


@dataclass(frozen=True)
class GraduationRate:
    """Graduation rate over *resolved* experiments, plus the open backlog.

    Denominator is `resolved` (confirmed + failed + inconclusive), not the whole
    ledger: an untested hypothesis has not failed, it simply has not been scored,
    and diluting the ratio with a growing pile of them makes a healthy loop look
    broken. `open_count` is therefore reported alongside rather than folded in —
    it is the retro signal ("we are accruing hypotheses faster than we test
    them"), which is a different question from "does what we test hold up".

    `unknown` counts rows whose status matched no known vocabulary term; a
    non-zero value means the ledger drifted and the vocabulary needs extending,
    so it is surfaced rather than silently bucketed.
    """

    confirmed: int = 0
    failed: int = 0
    inconclusive: int = 0
    open_count: int = 0
    excluded: int = 0
    unknown: int = 0
    unknown_samples: tuple[str, ...] = ()

    @property
    def resolved(self) -> int:
        """Experiments with a terminal verdict — the graduation-rate denominator."""
        return self.confirmed + self.failed + self.inconclusive

    @property
    def rate_pct(self) -> float | None:
        """Percent of resolved experiments that graduated. None when nothing resolved."""
        if not self.resolved:
            return None
        return self.confirmed / self.resolved * 100

    @property
    def total(self) -> int:
        return self.resolved + self.open_count + self.excluded + self.unknown


def _grad_rate_text(grad: GraduationRate) -> str:
    """Human-readable graduation rate, explicit about the resolved denominator."""
    if grad.rate_pct is None:
        return "no resolved experiments yet"
    return f"{grad.rate_pct:.0f}% graduation rate ({grad.confirmed}/{grad.resolved} resolved)"


def compute_graduation(experiments: list[Experiment]) -> GraduationRate:
    """Tally ledger rows into the closed verdict vocabulary (GUA-137)."""
    confirmed = failed = inconclusive = open_count = excluded = unknown = 0
    unknown_samples: list[str] = []
    for exp in experiments:
        key = _status_key(exp.status)
        if key in CONFIRMED_STATUSES:
            confirmed += 1
        elif key in FAILED_STATUSES:
            failed += 1
        elif key in INCONCLUSIVE_STATUSES:
            inconclusive += 1
        elif key in OPEN_STATUSES:
            open_count += 1
        elif key in EXCLUDED_STATUSES:
            excluded += 1
        else:
            unknown += 1
            if len(unknown_samples) < 5 and key:
                unknown_samples.append(key)
    if unknown:
        log.warning(
            "dashboard.ledger_unknown_status",
            count=unknown,
            samples=unknown_samples,
        )
    return GraduationRate(
        confirmed=confirmed,
        failed=failed,
        inconclusive=inconclusive,
        open_count=open_count,
        excluded=excluded,
        unknown=unknown,
        unknown_samples=tuple(unknown_samples),
    )


# ---------------------------------------------------------------------------
# Regime-band annotations (LIB-59) — bind ledger experiments to friction charts
# ---------------------------------------------------------------------------
#
# MVP scope: exactly one verified mapping. The ledger's ~32 experiments span
# four metric types (absence/presence/ratio/count-drop); most name process or
# git/GitHub events the factstore cannot observe as a chart timeseries at all
# (see verdicts.py module docstring). Building a general mapping engine for
# rows that have nothing to point at is out of scope — this is a closed
# registry, extended only when a new ledger signal has a real chart to land
# on. Keyed by the ledger signal slug (the text after `<type>:`, e.g.
# "execution-sessions-with-skills"), not the raw metric cell, so ledger
# comparator/threshold prose can vary without breaking the mapping.
LEDGER_METRIC_MAPPING: dict[str, str] = {
    "execution-sessions-with-skills": "execution_skill_compliance_pct",
}


def _experiment_signals(experiment: Experiment) -> list[str]:
    """Signal slugs named by an experiment's ledger metric cell (0, 1, or many)."""
    return [clause.signal.strip().lower() for clause in parse_metric(experiment.metric)]


def warn_unmapped_experiments(experiments: list[Experiment]) -> list[str]:
    """Build-time check: which parsed experiments have no annotation mapping.

    Returns the list of unmapped signal slugs (deduplicated, order preserved)
    and logs one WARNING per slug so a newly added ledger experiment surfaces
    instead of silently never appearing as an annotation. This is a warning,
    not a failure — most ledger rows (absence/presence meta-signals) are
    legitimately unchartable, so an unmapped signal is expected, not broken.
    """
    seen: dict[str, None] = {}
    for exp in experiments:
        for signal in _experiment_signals(exp):
            if signal and signal not in LEDGER_METRIC_MAPPING:
                seen.setdefault(signal, None)
    for signal in seen:
        log.warning("dashboard.ledger_signal_unmapped", signal=signal)
    return list(seen)


def parse_findings(path: Path) -> list[dict]:
    """Read review-findings JSONL, parse each line, return list of finding dicts.

    Malformed lines are skipped with a warning so a single bad write never
    breaks the dashboard render.
    """
    findings: list[dict] = []
    if not path.exists():
        return findings
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            findings.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("dashboard.findings_parse_error", line=i, path=str(path))
    return findings


# ---------------------------------------------------------------------------
# Hook activity (guard-hook fires from ~/.claude/hooks/lib.sh logging)
# ---------------------------------------------------------------------------
#
# Two logs, written by two different lib.sh helpers:
#   .hook-log.jsonl      -- log_event, carries exit_code (2 = block, 0 = warn)
#   .hook-pass-log.jsonl -- log_pass, no exit_code, silent OKs, capped by tail
#
# Both are written by shell `printf` with only `tr '"\\' '..'` sanitising the
# context field, so a logged multi-line command embeds real newlines and splits
# one record across several physical lines.  `strict=False` does NOT rescue those
# (it relaxes control chars *within* a string, not a string cut in half by
# splitlines), so the reader below also stitches continuation fragments back
# together before parsing.  strict=False is still passed for the raw-control-char
# case the sanitiser likewise misses (e.g. a literal tab in a command).

# Every hook that sources lib.sh -- used to report which guards have never fired.
KNOWN_HOOKS = (
    "branch_guard",
    "ci_drift_warn",
    "destructive_cmd_guard",
    "docs_drift_warn",
    "docs_hygiene",
    "function_complexity_warning",
    "issue_label_sync",
    "memory_duplication_guard",
    "memory_route_guard",
    "pip_guard",
    "review-verdict-gate",
    "risky_git_guard",
    "secrets_scan",
    "task_complete_check",
)

# Hooks wired to call log_pass; pass counts for anything else are absent, not zero.
PASS_LOGGING_HOOKS = ("risky_git_guard", "branch_guard")


def parse_hook_log(path: Path) -> list[dict]:
    """Read a hook JSONL log, tolerating records broken across physical lines.

    Records are emitted by shell printf, so an unescaped newline inside the
    `context` field splits one JSON object over several lines. Lines are
    re-joined until they parse (or the record is abandoned), and parsing uses
    strict=False so raw control characters inside strings are accepted.

    Malformed records are skipped with a warning -- one bad write never breaks
    the dashboard render. Returns [] when the file is absent.
    """
    events: list[dict] = []
    if not path.exists():
        return events
    buf = ""
    buf_start = 0
    for i, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not buf:
            if not raw.strip():
                continue
            buf, buf_start = raw, i
        else:
            # Continuation of a record whose context field contained a newline.
            buf += "\n" + raw
        try:
            obj = json.loads(buf, strict=False)
        except json.JSONDecodeError:
            # A truncating `tail` can orphan a fragment with no opening brace;
            # give up on it rather than swallowing every following line.
            if not buf.lstrip().startswith("{"):
                log.warning("dashboard.hook_log_parse_error", line=buf_start, path=str(path))
                buf = ""
            continue
        if isinstance(obj, dict):
            events.append(obj)
        buf = ""
    if buf:
        log.warning("dashboard.hook_log_truncated_record", line=buf_start, path=str(path))
    return events


@dataclass
class HookActivity:
    """Per-hook block/warn/pass counts plus the roll-ups the card header needs."""

    rows: list[dict] = field(default_factory=list)
    blocks: int = 0
    warns: int = 0
    passes: int = 0
    seen: int = 0
    known: int = len(KNOWN_HOOKS)
    silent: list[str] = field(default_factory=list)
    since: str = ""


def build_hook_activity(event_log: Path, pass_log: Path) -> HookActivity:
    """Aggregate block/warn/pass counts per hook from the two lib.sh logs.

    Blocks are exit_code 2, warns are exit 0 with a message. Passes come from the
    separate pass log, which only a couple of hooks write and which lib.sh caps --
    so pass counts are floor values, and hooks that never call log_pass get None
    (rendered as an em dash) rather than a misleading 0.
    """
    stats: dict[str, dict[str, int]] = {}
    timestamps: list[str] = []

    for ev in parse_hook_log(event_log):
        hook = ev.get("hook")
        if not hook:
            continue
        entry = stats.setdefault(hook, {"blocks": 0, "warns": 0, "passes": 0})
        if ev.get("exit_code") == 2:
            entry["blocks"] += 1
        else:
            entry["warns"] += 1
        if ts := ev.get("ts"):
            timestamps.append(ts)

    for ev in parse_hook_log(pass_log):
        hook = ev.get("hook")
        if not hook:
            continue
        stats.setdefault(hook, {"blocks": 0, "warns": 0, "passes": 0})["passes"] += 1
        if ts := ev.get("ts"):
            timestamps.append(ts)

    rows = [
        {
            "hook": hook,
            "blocks": s["blocks"],
            "warns": s["warns"],
            # None (not 0) for hooks that never call log_pass -- absence of data.
            "passes": s["passes"] if hook in PASS_LOGGING_HOOKS else None,
        }
        for hook, s in stats.items()
    ]
    rows.sort(key=lambda r: (-r["blocks"], -r["warns"], r["hook"]))

    return HookActivity(
        rows=rows,
        blocks=sum(r["blocks"] for r in rows),
        warns=sum(r["warns"] for r in rows),
        passes=sum(s["passes"] for s in stats.values()),
        seen=len(rows),
        silent=sorted(h for h in KNOWN_HOOKS if h not in stats),
        since=min(timestamps, default="")[:10],
    )


# A due date in a ledger status: "due 08-17" or "due 2026-09-15". The year is
# frequently omitted, so it is inferred from the experiment's own date.
_DUE_RE = re.compile(r"due\s+(?:(\d{4})-)?(\d{1,2})-(\d{1,2})", re.IGNORECASE)


def _latest_verdicts(store: Path | None) -> dict[str, dict[str, Any]]:
    """Newest verdict row per experiment name, keyed for the ledger join.

    `experiment_verdicts` is append-only — one row per experiment per insights
    run — so the current call is the row with the greatest `run_at`.
    """
    if store is None:
        return {}
    latest: dict[str, dict[str, Any]] = {}
    for row in read_verdicts(store):
        name = str(row.get("experiment") or "")
        run_at = str(row.get("run_at") or "")
        if not name:
            continue
        prev = latest.get(name)
        if prev is None or run_at >= str(prev.get("run_at") or ""):
            latest[name] = row
    return latest


def _experiment_due(experiment: Experiment) -> str | None:
    """The due date named in a ledger status, as an ISO date, or None."""
    m = _DUE_RE.search(experiment.status)
    if not m:
        return None
    year, month, day = m.groups()
    if year is None:
        # Infer from the row's own date; a due month before the start month
        # means the deadline rolled into the following year.
        base = experiment.date[:4]
        if not base.isdigit():
            return None
        year = base
        if experiment.date[5:7].isdigit() and int(month) < int(experiment.date[5:7]):
            year = str(int(base) + 1)
    try:
        return _date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Skill eval results (GUA #47 / LIB #64) — eval-results.jsonl aggregation
# ---------------------------------------------------------------------------


def parse_eval_results(path: Path) -> list[dict]:
    """Read eval-results.jsonl, parse each line, return list of result dicts.

    Schema: date, repo, skill, eval_id, status, score, notes.
    Malformed lines are skipped with a warning — a single bad write must not
    break the dashboard render.
    """
    results: list[dict] = []
    if not path.exists():
        return results
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            results.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("dashboard.eval_results_parse_error", line=i, path=str(path))
    return results


# ---------------------------------------------------------------------------
# Automated actions tile (GUA-119, Step 8)
# ---------------------------------------------------------------------------


def parse_actions_log(path: Path) -> list[dict[str, Any]]:
    """Read actions.jsonl, parse each line, return list of record dicts.

    Schema per record: {ts, action, outcome, reason, evidence, ...}.
    Outcomes: "acted" | "declined" from actions.py, plus "failed" from telemetry-cron.sh.
    Outcomes emitted by meta-wake (human decisions): "accepted" | "rejected" | "deferred".
    Malformed lines are skipped with a warning — a single bad write must not
    break the dashboard render.
    """
    records: list[dict[str, Any]] = []
    if not path.exists():
        return records
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("dashboard.actions_log_parse_error", line=i, path=str(path))
    return records


def _private_repos() -> frozenset[str]:
    """Repos registered private in repos.toml. Their names and figures stay off the page:
    the dashboard is committed to a public repo."""
    return frozenset(r.name for r in load_repos() if r.visibility == "private")


# ---------------------------------------------------------------------------
# Pipeline health region (GUA-138)
# ---------------------------------------------------------------------------

_RETRO_HEADER = re.compile(r"^## R\d+", re.MULTILINE)


# The four-way split the signal registry made possible (GUA-151 step 2). A
# verdict row lands in exactly one bucket; the two residual buckets exist so a
# row the patterns do not recognise is *shown*, never silently dropped.
_DECISIVE_VERDICTS = frozenset({"confirmed", "failed", "trending"})


def _gap_bucket(row: dict[str, Any]) -> str:
    """Classify one verdict row by the typed reason its evidence carries.

    The patterns mirror the evidence strings `verdicts._measure` and
    `score_metric` emit — the registry states are not stored as a column, so
    the evidence line is the join key.
    """
    if str(row.get("verdict") or "") in _DECISIVE_VERDICTS:
        return "decisive"
    evidence = str(row.get("evidence") or "")
    if "needs a collection change" in evidence:
        return "needs-collection"
    if "unobservable by design" in evidence:
        return "unobservable"
    if "no typed metric" in evidence:
        return "no-typed-metric"
    if "unregistered signal" in evidence:
        return "unregistered"
    return "other"


_HARNESS_HOOK_THRESHOLD = 5


def _retro_rounds(ledger_log_path: Path | None) -> list[tuple[int, str]]:
    """(round number, date) per retro round in tooling-ledger-log.md.

    Headers are not chronological in the file, so every header is scanned and
    dated from the 120 chars that follow it (same approach as the
    pipeline-health retro cell). Rounds without a parseable date carry "".
    """
    if not ledger_log_path or not ledger_log_path.exists():
        return []
    text = ledger_log_path.read_text(encoding="utf-8", errors="replace")
    rounds: dict[int, str] = {}
    for match in _RETRO_HEADER.finditer(text):
        num_match = re.search(r"\d+", match.group())
        if not num_match:
            continue
        num = int(num_match.group())
        snippet = text[match.start() : match.start() + 120]
        date_match = re.search(r"\d{4}-\d{2}-\d{2}", snippet)
        rounds.setdefault(num, date_match.group() if date_match else "")
    return sorted(rounds.items())

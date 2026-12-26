"""Signal states, source kinds, and the two records every resolver and registry entry uses.

Split from `telemetry/signals.py`, which re-exports every name here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Self

# ---------------------------------------------------------------------------
# Registry states
# ---------------------------------------------------------------------------

REGISTERED = "registered"
NEEDS_COLLECTION = "needs-collection"
UNOBSERVABLE = "unobservable"
UNREGISTERED = "unregistered"

# Source kinds -- what a resolver reads. Used by the skill to tell an author
# which collection path a new signal would depend on.
KIND_SESSION = "session"
KIND_GIT = "git"
KIND_HOOKLOG = "hooklog"
KIND_FINDINGS = "findings"
KIND_REPOFILE = "repofile"
KIND_ACTIONS = "actions"

PERCENT = "%"
PER_100_SESSIONS = "per 100 sessions"
PER_100_TOOL_CALLS = "per 100 tool calls"

MIN_WINDOW_DAYS = 7
"""Distinct session days a window needs before a reading is labelled "since X" (#206).

A reading of 0.13 came from 36 sessions on one day and was printed as "since" a date nine
days earlier. Below a week, the label names the days there are.
"""


def with_unit(value: object, unit: str) -> str:
    """*value* with its unit: `12%`, `12 per 100 sessions`, or `12` when it has none."""
    return f"{value}{unit}" if unit in ("", PERCENT) else f"{value} {unit}"


def short_window(days: int, first: str | None) -> str | None:
    """`3 days from <first>` when the window has under a week of data, else None."""
    if not first or not 0 < days < MIN_WINDOW_DAYS:
        return None
    return f"{days} day{'s' if days != 1 else ''} from {first}"


class Reading(float):
    """A ratio's value with the sample size it was computed over (#213).

    A float, so every caller that reads only the value is unchanged. `n` is the
    denominator; for a cost-weighted share it is the number of sessions scored.
    """

    n: int

    def __new__(cls, value: float, n: int) -> Self:
        self = super().__new__(cls, value)
        self.n = n
        return self

    def __reduce__(self) -> tuple[type[Reading], tuple[float, int]]:
        return type(self), (float(self), self.n)


@dataclass
class SignalSources:
    """Everything a resolver may read, assembled once per scoring run.

    Every field defaults to empty/None so a caller that only has session rows
    (the pre-2026-08-19 signature) still works -- resolvers needing an absent
    source return None ("no data"), never a fabricated zero.
    """

    sessions: list[dict[str, Any]] = field(default_factory=list)
    git_activity: list[dict[str, Any]] = field(default_factory=list)
    prs: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    hook_log: list[dict[str, Any]] = field(default_factory=list)
    hook_pass_log: list[dict[str, Any]] = field(default_factory=list)
    branches: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    """Rows of `.sounding/telemetry/actions.jsonl`: what the scheduled jobs did."""
    workspace: Path | None = None
    home: Path | None = None
    """The user's home, for `~/.claude/agents/`. None means user-level agents are not read."""

    def since(self, start: str, until: str | None = None) -> SignalSources:
        """Only the rows dated after `start` (YYYY-MM-DD), and up to `until` when given.

        The start day itself is left out: a row dated that day may have come before
        the change. The `until` day is kept. Undated rows are left out too, since nothing
        places them after the start.
        `branches` and repo files describe the present and have no history to cut.
        """

        def after(rows: list[dict[str, Any]], *columns: str) -> list[dict[str, Any]]:
            dated = ((r, str(next((r[c] for c in columns if r.get(c)), ""))[:10]) for r in rows)
            return [r for r, day in dated if day > start and (until is None or day <= until)]

        return replace(
            self,
            sessions=after(self.sessions, "date"),
            git_activity=after(self.git_activity, "date"),
            prs=after(self.prs, "created_date"),
            issues=after(self.issues, "created_date"),
            # `date` is when the review ran; `occurred` is when the code was written.
            findings=after(self.findings, "occurred", "date"),
            hook_log=after(self.hook_log, "ts"),
            hook_pass_log=after(self.hook_pass_log, "ts"),
            actions=after(self.actions, "ts"),
        )

    def session_days(self) -> list[str]:
        """The distinct days that have a session, oldest first."""
        return sorted({str(r["date"])[:10] for r in self.sessions if r.get("date")})

    def window_label(self, start: str) -> str:
        """How to name this window, cut by `since(start)`: by its days when they are few."""
        days = self.session_days()
        return short_window(len(days), days[0] if days else None) or f"since {start}"


@dataclass(frozen=True)
class Definition:
    """What one registered signal measures, stated so a reading can be checked (#195).

    `version` is the calculation version. Raise it, and add a line to `changes`, whenever
    the resolver's meaning changes: a different population, numerator, denominator or
    threshold. A reading is stored with the version that produced it, and two readings
    with different versions are not compared.
    """

    sources: str
    """The events, columns or files the resolver reads."""
    calculation: str
    denominator: str
    """What the value is divided by, or why it is a plain count."""
    missing: str
    """When the resolver returns None, and what it does with rows that lack the input."""
    rebuildable: bool
    """True when a past reading can be computed again from the session store alone."""
    rebuild_note: str = ""
    """Why not, or what a rebuild depends on. Required when `rebuildable` is False."""
    count: bool = False
    """True when the value is a total with no denominator, so it grows with the number of
    sessions, repos or days read. Two groups of different size are not compared on it."""
    unit: str = ""
    """`PERCENT` for a share, `per 100 ...` for a rate, empty for a plain number. A rate can
    pass 100, so it is never printed with a percent sign."""
    version: int = 1
    changes: tuple[str, ...] = ()
    """One line per version after the first: `v2 (2026-12-24): what changed`."""


@dataclass(frozen=True)
class Signal:
    """One declared signal name.

    `resolver` is None for every non-REGISTERED state; `remedy` says what would
    have to change for the name to become scorable, and is required for
    NEEDS_COLLECTION and UNOBSERVABLE so no entry can be parked without an
    explanation an author can act on.
    """

    name: str
    state: str
    kind: str | None = None
    resolver: Callable[[SignalSources], float | None] | None = None
    description: str = ""
    remedy: str = ""
    snapshot: bool = False
    """True when the value describes the present, so a start date does not apply."""
    coverage: Callable[[SignalSources], str] | None = None
    """How much of its input the value covers, printed with each reading. For a signal that
    joins rows, where the ones it could not join would otherwise go unseen (#207)."""
    definition: Definition | None = None
    """Attached from `signal_definitions.DEFINITIONS`; required for a REGISTERED signal."""

    @property
    def version(self) -> int:
        """The calculation version, or 0 for a signal that computes nothing."""
        return self.definition.version if self.definition else 0


def normalize(name: str) -> str:
    """Normalise a ledger slug to a registry key (see verdicts._normalize_signal)."""
    return name.strip().strip("`").strip().lower()

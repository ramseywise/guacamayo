"""Signal states, source kinds, and the two records every resolver and registry entry uses.

Split from `telemetry/signals.py`, which re-exports every name here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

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

    def since(self, start: str) -> SignalSources:
        """Only the rows dated after `start` (YYYY-MM-DD).

        The start day itself is left out: a row dated that day may have come before
        the change. Undated rows are left out too, since nothing places them after it.
        `branches` and repo files describe the present and have no history to cut.
        """

        def after(rows: list[dict[str, Any]], *columns: str) -> list[dict[str, Any]]:
            return [
                r for r in rows if str(next((r[c] for c in columns if r.get(c)), ""))[:10] > start
            ]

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


def normalize(name: str) -> str:
    """Normalise a ledger slug to a registry key (see verdicts._normalize_signal)."""
    return name.strip().strip("`").strip().lower()

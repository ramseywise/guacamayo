"""Dataset registry: who owns each store, who writes it, and who may read it.

This is the contract behind `docs/architecture/ownership.md`. Every file or directory
the pipeline reads or writes is declared once here with an owner, a single writer and a
classification. `tests/telemetry/test_datasets.py` checks the declarations against git:
a non-public dataset must be ignored and untracked, and a tracked dataset built from
non-public data must name the gate that makes it safe to publish.

The registry describes; it does not move or guard data at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Classification(StrEnum):
    """Who may read a dataset.

    PUBLIC    committed to this public repo.
    PRIVATE   local only: work state and telemetry about the user's own repos.
    SENSITIVE local only, and never summarised into anything public: transcripts,
              identity files, reflections.
    """

    PUBLIC = "public"
    PRIVATE = "private"
    SENSITIVE = "sensitive"


@dataclass(frozen=True)
class Dataset:
    """One store.

    `path` is relative to the repo root, or starts with `~` when it lives outside it.
    `derived_from` names the datasets this one is computed from. `gate` names the code
    that strips non-public content before a PUBLIC dataset is written. `known_gap`
    records a missing or partial gate, so the hole is stated and not implied closed.
    """

    name: str
    path: str
    owner: str
    writer: str
    classification: Classification
    derived_from: tuple[str, ...] = ()
    gate: str | None = None
    known_gap: str | None = None

    @property
    def in_repo(self) -> bool:
        return not self.path.startswith("~")


_PUB, _PRIV, _SENS = Classification.PUBLIC, Classification.PRIVATE, Classification.SENSITIVE

DATASETS: tuple[Dataset, ...] = (
    # Raw capture: owned outside this repo.
    Dataset("transcripts", "~/.claude/projects", "claude-code", "Claude Code", _SENS),
    Dataset(
        "transcript-archive",
        "~/workspace/librarian/data/raw/sessions",
        "librarian",
        "librarian session sync",
        _SENS,
        derived_from=("transcripts",),
    ),
    Dataset(
        "sessions-store",
        "~/workspace/librarian/data/sessions.db",
        "librarian",
        "telemetry --facts",
        _PRIV,
        derived_from=("transcripts", "transcript-archive"),
    ),
    # Identity: single writer is /meta-dream, except the accumulator and handover.
    Dataset("identity-seeds", ".sounding/sounding.md", "guacamayo", "/meta-dream", _SENS),
    Dataset("user-seed", ".sounding/user.md", "guacamayo", "/meta-dream", _SENS),
    Dataset("portfolio-seed", ".sounding/portfolio.md", "guacamayo", "/meta-dream", _SENS),
    Dataset("growth", ".sounding/growth", "guacamayo", "/meta-grow, /meta-dream", _SENS),
    Dataset("reflections", ".sounding/reflections", "guacamayo", "/meta-dream", _SENS),
    Dataset("handover", ".sounding/notes", "guacamayo", "/meta-grow, /meta-dream", _PRIV),
    # Telemetry state derived from the store, GitHub and hooks.
    Dataset(
        "telemetry-state",
        ".sounding/telemetry",
        "guacamayo",
        "telemetry CLI, hooks, telemetry-cron.sh, /meta-wake, /meta-feedback",
        _PRIV,
        derived_from=("sessions-store",),
    ),
    Dataset(
        "insights-log",
        ".sounding/insights",
        "guacamayo",
        "/meta-insights, /meta-retro",
        _PRIV,
        derived_from=("sessions-store", "telemetry-state"),
    ),
    Dataset(
        "tooling-ledger", ".sounding/tooling-ledger.md", "guacamayo", "/track, /meta-retro", _PRIV
    ),
    Dataset(
        "eval-results", ".sounding/eval-results.jsonl", "guacamayo", "scripts/eval-runner.sh", _PRIV
    ),
    Dataset("sweeps", ".sounding/sweeps", "guacamayo", "telemetry --sweep", _PRIV),
    Dataset(
        "review-findings", ".claude/docs/review-findings.jsonl", "guacamayo", "review-cli", _PRIV
    ),
    Dataset("plans", ".claude/docs/plans", "guacamayo", "workflow skills", _PRIV),
    Dataset("logs", "logs", "guacamayo", "launchd jobs", _PRIV),
    # Public: committed.
    Dataset("repo-registry", "repos.toml", "guacamayo", "hand-edited", _PUB),
    Dataset("queue", ".sounding/queue.md", "guacamayo", "/meta-dream", _PUB),
    Dataset("refs", ".sounding/refs", "guacamayo", "/meta-dream", _PUB),
    Dataset(
        "dashboard",
        "docs/dashboard.html",
        "guacamayo",
        "telemetry --facts",
        _PUB,
        derived_from=(
            "sessions-store",
            "telemetry-state",
            "tooling-ledger",
            "eval-results",
            "sweeps",
            "review-findings",
            "growth",
        ),
        gate="telemetry.repos.publishable",
    ),
)

_BY_NAME: dict[str, Dataset] = {d.name: d for d in DATASETS}


def get(name: str) -> Dataset:
    """The dataset called `name`. Raises KeyError for an undeclared name."""
    return _BY_NAME[name]


def non_public_sources(dataset: Dataset) -> list[Dataset]:
    """Every non-public dataset `dataset` is computed from, directly or through others."""
    found: dict[str, Dataset] = {}
    pending = list(dataset.derived_from)
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        source = get(name)
        if source.classification is not Classification.PUBLIC:
            found[name] = source
        pending.extend(source.derived_from)
    return sorted(found.values(), key=lambda d: d.name)

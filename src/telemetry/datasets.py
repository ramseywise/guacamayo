"""Dataset registry: who owns each store, who writes it, and who may read it.

This is the contract behind `docs/architecture/ownership.md`. Every file or directory
the pipeline reads or writes is declared once here with an owner, a single writer and a
classification. `tests/telemetry/test_datasets.py` checks the declarations against git:
a non-public dataset must be ignored and untracked, and a tracked dataset built from
non-public data must say, per source, what it takes from it. No tracked dataset is built
from non-public data today: the tracked page holds sample numbers, and the page built from
the real store is local. That page still declares its sources, because it is the one shown
to other people. `test_publication_boundary.py` builds a page from sources holding planted
markers and holds those statements to what the pipeline does.

The registry describes; it does not move or guard data at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Classification(StrEnum):
    """Who may read a dataset.

    PUBLIC    committed to this public repo.
    PRIVATE   local only: work state and telemetry about the user's own repos.
    SENSITIVE local only: transcripts, identity files, reflections. A public dataset
              may take a count or a measure from one, never its text.
    """

    PUBLIC = "public"
    PRIVATE = "private"
    SENSITIVE = "sensitive"


class Release(StrEnum):
    """What a page shown to other people takes from one non-public source.

    COUNT    how many files or rows, or the newest date. No text.
    MEASURES numbers computed over rows, with the names of tools, skills, hooks, models
             and repos. No free text.
    TEXT     text from the source is shown as it was written.
    """

    COUNT = "count"
    MEASURES = "measures"
    TEXT = "text"


@dataclass(frozen=True)
class Source:
    """One non-public source of a page shown to other people, and what crosses from it.

    `repo_gate` names the code that drops rows about a repo registered private. It does
    nothing else: it does not look for personal text. `takes` says in words what is shown.
    """

    name: str
    release: Release
    takes: str
    repo_gate: str | None = None


@dataclass(frozen=True)
class Dataset:
    """One store.

    `path` is relative to the repo root, or starts with `~` when it lives outside it.
    `derived_from` names the datasets this one is computed from. A dataset meant to be
    shown to other people lists each of them in `sources` instead, with what it takes.
    `known_gap` records a hole in that boundary, so it is stated and not implied closed.
    """

    name: str
    path: str
    owner: str
    writer: str
    classification: Classification
    derived_from: tuple[str, ...] = ()
    sources: tuple[Source, ...] = ()
    known_gap: str | None = None

    @property
    def in_repo(self) -> bool:
        return not self.path.startswith("~")


_PUB, _PRIV, _SENS = Classification.PUBLIC, Classification.PRIVATE, Classification.SENSITIVE
_REPO_GATE = "telemetry.dashboard.sources._private_repos"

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
        "eval-results",
        ".sounding/eval-results.jsonl",
        "guacamayo",
        "src/tools/jobs/eval-runner.sh",
        _PRIV,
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
    # The tracked page: the layout, filled from made-up sessions. Nothing real reaches it.
    Dataset("dashboard-sample", "docs/dashboard.html", "guacamayo", "make sample", _PUB),
    # The page built from the real store. It stays local, and it still declares what it
    # takes from each source: it is the page that gets shown to other people.
    Dataset(
        "dashboard",
        "data/dashboard.html",
        "guacamayo",
        "telemetry --facts",
        _PRIV,
        sources=(
            Source(
                "sessions-store",
                Release.MEASURES,
                "Sums, rates and distributions over sessions, findings, verdicts and git "
                "activity. Names of tools, skills, models, agents and repos. No prompt, "
                "reply, command, file path or finding title.",
                repo_gate=_REPO_GATE,
            ),
            Source(
                "telemetry-state",
                Release.TEXT,
                "Loop decisions from actions.jsonl with their reason text, and scope "
                "decisions. From the hook logs only hook names and counts; from the "
                "feedback log only the date of the last run.",
                repo_gate=_REPO_GATE,
            ),
            Source(
                "tooling-ledger",
                Release.TEXT,
                "Experiment names, metrics and statuses as written in the ledger.",
            ),
            Source("insights-log", Release.COUNT, "The date of the newest insights run."),
            Source("reflections", Release.COUNT, "How many reflection files exist."),
            Source("logs", Release.COUNT, "When the scheduled jobs last ran."),
        ),
        known_gap=(
            "Text from actions.jsonl and the tooling ledger is published as written; "
            "nothing checks it for personal detail. Regions retired from injection "
            "still hold the text they had when they were retired."
        ),
    ),
)

_BY_NAME: dict[str, Dataset] = {d.name: d for d in DATASETS}


def get(name: str) -> Dataset:
    """The dataset called `name`. Raises KeyError for an undeclared name."""
    return _BY_NAME[name]


def non_public_sources(dataset: Dataset) -> list[Dataset]:
    """Every non-public dataset `dataset` is computed from, directly or through others."""
    found: dict[str, Dataset] = {}
    pending = [*dataset.derived_from, *(s.name for s in dataset.sources)]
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

"""Repo-level cost attribution: the session -> repo join and its two snags.

Extracted from ramseywise/librarian tests/unit/test_repo_economics.py @ aa3166e
(GUA-93); librarian keeps its copy until Phase 5. Imports retargeted to telemetry.*.

The join these tests guard replaced a broken one. `sessions.project` holds the
*launch* directory, which is the bare workspace root for 86% of July sessions, so
`basename(project) == repo` matched 20% of spend and left major repos with cost
but no commits (and vice versa). Attribution now comes from `session_repos`,
derived from every `cwd` in the transcript.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from telemetry import sessions
from telemetry.dashboard import (
    _repo_effort_card,
    render_decision_log_region,
)
from telemetry.dashboard.tabs import cost_efficiency, loop_health
from telemetry.factstore import ALL_COLUMNS, upsert
from telemetry.gitstore import upsert_commits
from telemetry.sessions import _session_repos


def _session(
    session_id: str, date: str, cost: float, repos: dict[str, int], **kw: object
) -> dict[str, Any]:
    row = {
        "session_id": session_id,
        "date": date,
        "project": kw.get("project", "/Users/wiseer/workspace"),
        "era": kw.get("era", "jsonl"),
        "regime": "telemetry-v1",
        "source_path": "test",
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_units": cost,
        "compacted": False,
        "is_meta": kw.get("is_meta", False),
        "session_repos": json.dumps(repos),
    }
    return {col: row.get(col) for col in ALL_COLUMNS}


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return tmp_path / "facts.db"


# --- parser: resolving repos from cwd ---------------------------------------


@pytest.fixture(autouse=True)
def _pin_workspace_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """WORKSPACE_ROOT derives from HOME, which is /home/runner in CI -- pin it
    to the root the hardcoded cwd paths below assume."""
    monkeypatch.setattr(sessions, "WORKSPACE_ROOT", "/Users/wiseer/workspace")


def test_session_repos_counts_every_cwd_not_just_the_first() -> None:
    """The launch dir is the workspace root; the repo shows up in later records."""
    records = [
        {"cwd": "/Users/wiseer/workspace"},
        {"cwd": "/Users/wiseer/workspace/librarian"},
        {"cwd": "/Users/wiseer/workspace/librarian/app"},
    ]
    assert _session_repos(records) == {"librarian": 2}


def test_session_repos_returns_full_distribution_for_multi_repo_sessions() -> None:
    """22% of sessions touch >1 repo -- the caller needs the split, not a winner."""
    records = [{"cwd": "/Users/wiseer/workspace/librarian"}] * 3 + [
        {"cwd": "/Users/wiseer/workspace/atlas"}
    ]
    assert _session_repos(records) == {"librarian": 3, "atlas": 1}


def test_session_repos_empty_when_session_never_leaves_root() -> None:
    """SNAG 2: workspace-root-only sessions are real, and name no repo."""
    assert _session_repos([{"cwd": "/Users/wiseer/workspace"}] * 5) == {}


def test_session_repos_ignores_paths_outside_the_workspace() -> None:
    records = [{"cwd": "/Users/wiseer/.claude/skills"}, {"cwd": "/tmp"}, {}]
    assert _session_repos(records) == {}


# --- SNAG 1: note-era rows must not enter the join --------------------------


# --- SNAG 2: workspace-root sessions are dropped, and counted ---------------


# --- cost splitting ---------------------------------------------------------


# --- commits side -----------------------------------------------------------


def _git_row(repo: str, date: str, commits: int, bot: int = 0) -> dict[str, Any]:
    return {
        "repo": repo,
        "date": date,
        "commits": commits,
        "commits_bot": bot,
        "commits_claude_trailer": 0,
        "insertions": 0,
        "deletions": 0,
        "files_changed": 0,
    }


# --- privacy: a private repo never reaches the committed page -----------------


@pytest.fixture
def _closed_is_private(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop_health, "_private_repos", lambda: frozenset({"closed"}))
    monkeypatch.setattr(cost_efficiency, "_private_repos", lambda: frozenset({"closed"}))


@pytest.mark.usefixtures("_closed_is_private")
def test_effort_card_omits_private_repos(store: Path) -> None:
    upsert(
        [
            _session("a", "2026-07-16", 300.0, {"open": 1}),
            _session("b", "2026-07-16", 900.0, {"closed": 1}),
        ],
        store,
    )
    upsert_commits(
        [_git_row("open", "2026-07-16", 20), _git_row("closed", "2026-07-16", 40)], store
    )

    card = _repo_effort_card(store, None)

    assert "<td>open</td>" in card
    assert "closed" not in card
    # The bar is scaled to the largest *shown* repo, so the hidden one cannot be inferred.
    assert "width:100%" in card


@pytest.mark.usefixtures("_closed_is_private")
def test_effort_card_is_empty_when_only_private_repos_have_activity(store: Path) -> None:
    upsert([_session("b", "2026-07-16", 900.0, {"closed": 1})], store)
    upsert_commits([_git_row("closed", "2026-07-16", 40)], store)
    assert _repo_effort_card(store, None) == ""


@pytest.mark.usefixtures("_closed_is_private")
def test_decision_log_omits_decisions_about_private_repos() -> None:
    records = [
        {
            "ts": "2026-07-16T00:00:00Z",
            "action": "triage",
            "outcome": "accepted",
            "target": {"repo": "open", "issue_num": 1},
        },
        {
            "ts": "2026-07-16T00:00:00Z",
            "action": "triage",
            "outcome": "accepted",
            "target": {"repo": "closed", "issue_num": 2},
        },
    ]
    out = render_decision_log_region(records)
    assert "open#1" in out
    assert "closed" not in out


@pytest.mark.usefixtures("_closed_is_private")
@pytest.mark.parametrize(
    "fields",
    [
        {"target": {"repo": "closed", "issue_num": 2}},
        {"target": {"key": "abc", "file": "/Users/wiseer/workspace/closed/src/a.py"}},
        {"target": {"repo": "open"}, "reason": "blocked by closed#7"},
        {"target": {"repo": "open"}, "evidence": ["sweep of closed, 2026-12-21"]},
    ],
    ids=["target-repo", "target-path", "reason", "evidence-list"],
)
def test_decision_log_drops_a_row_that_names_a_private_repo_anywhere(
    fields: dict[str, Any],
) -> None:
    """The private name can sit in the target, in a path, or in free text (#190 item 12)."""
    shown = {
        "ts": "2026-07-16T00:00:00Z",
        "action": "triage",
        "outcome": "accepted",
        "target": {"repo": "open", "issue_num": 1},
    }
    hidden = {"ts": "2026-07-16T00:00:00Z", "action": "triage", "outcome": "accepted", **fields}

    out = render_decision_log_region([shown, hidden])

    assert "open#1" in out
    assert "closed" not in out


def test_effort_card_orders_tied_repos_by_name(store: Path) -> None:
    """Repos with equal cost came out in set-iteration order, which changes per process."""
    names = ["zeta", "alpha", "mid", "beta", "omega", "gamma", "delta", "kappa"]
    upsert_commits([_git_row(name, "2026-07-16", 20) for name in names], store)

    card = _repo_effort_card(store, None)

    positions = [card.index(f"<td>{name}</td>") for name in sorted(names)]
    assert positions == sorted(positions)

"""Sessions no person ran are left out of every derived figure, in one place (#206)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from review.driver import DRIVER_ENTRYPOINT
from telemetry import signals
from telemetry.__main__ import _build_signal_sources
from telemetry.automated import (
    EVAL,
    REVIEW,
    REVIEW_SURFACE,
    SWEEP,
    TEMP,
    automated_kind,
    is_fixture_hook_row,
)
from telemetry.dashboard import registry
from telemetry.dashboard.scope import SCOPE_TAILS, render_scope_line
from telemetry.dashboard.sources import build_hook_activity
from telemetry.factstore import read_all, upsert

TEMP_ROOT = "/private/var/folders/f9/abc0000gn/T"
FIXTURE_PLAN = f"{TEMP_ROOT}/tmp.9Js/.claude/docs/plans/b-1.md"

AUTOMATED = [
    (f"{TEMP_ROOT}/review-n00u3ytl/project", REVIEW),
    ("/Users/x/workspace/guacamayo/.sounding/sweeps/checkouts/kiez", SWEEP),
    ("/Users/x/workspace/guacamayo/evals/review/cases", EVAL),
    (f"{TEMP_ROOT}/tmpab12/project", TEMP),
    ("/var/folders/f9/abc/T/pytest-of-x/pytest-1/repo", TEMP),
    ("/private/tmp/claude-501/s/1/scratchpad", TEMP),
    ("/private/tmp", TEMP),
    ("/tmp/probe", TEMP),
]
KEPT = [
    "/Users/x/workspace/guacamayo",
    "guacamayo",
    "unknown",
    "",
    None,
    "/Users/x/workspace/tmp",
    "/Users/x/workspace/review-tools/project",
    "/Users/x/workspace/evals",
    "/tmpfiles/repo",
]


def _session(
    session_id: str, project: str | None, date: str = "2026-12-20", **over: object
) -> dict:
    row: dict = {
        "session_id": session_id,
        "date": date,
        "project": project,
        "era": "jsonl",
        "regime": "telemetry-v1",
        "source_path": f"/x/{session_id}",
        "input_tokens": 500,
        "output_tokens": 200,
        "cache_read_tokens": 300,
        "cache_write_tokens": 40,
        "cost_units": 10.0,
        "max_context": 200_000,
        "compacted": False,
        "is_meta": False,
        "session_intent": "execution",
        "bash_antipatterns": 7,
        "agent_calls": 3,
        "agent_calls_model_set": 1,
        "models": json.dumps({"claude-fable-5": 4.0}),
        "tool_counts": json.dumps({"Read": 150, "TodoWrite": 1}),
        "tool_errors": json.dumps({"file_not_found": 9}),
        "tool_sequence": json.dumps(["Read", "Edit", "Bash", "Read", "Edit", "Bash"]),
        "agent_spawns": json.dumps([{"type": "general-purpose", "model": "haiku"}]),
    }
    row.update(over)
    return row


@pytest.mark.parametrize(("project", "kind"), AUTOMATED)
def test_an_automated_project_is_named_by_kind(project: str, kind: str) -> None:
    assert automated_kind({"project": project, "surface": "sdk-py"}) == kind


@pytest.mark.parametrize("project", KEPT)
def test_a_session_someone_ran_is_kept(project: str | None) -> None:
    assert automated_kind({"project": project, "surface": "claude-vscode"}) is None


def test_the_tag_is_enough_without_a_known_path() -> None:
    row = {"project": "/Users/x/workspace/kiez", "surface": REVIEW_SURFACE}
    assert automated_kind(row) == REVIEW


def test_the_driver_and_the_classifier_agree_on_the_tag() -> None:
    assert DRIVER_ENTRYPOINT == REVIEW_SURFACE


def test_read_all_leaves_automated_sessions_out_unless_asked(tmp_path: Path) -> None:
    store = tmp_path / "s.db"
    rows = [_session(f"a{i}", p) for i, (p, _) in enumerate(AUTOMATED)]
    upsert([*rows, _session("mine", "/Users/x/workspace/guacamayo")], store)

    assert [r["session_id"] for r in read_all(store)] == ["mine"]
    assert len(read_all(store, include_automated=True)) == len(AUTOMATED) + 1


def _sources(tmp_path: Path, automated: bool, own: bool) -> signals.SignalSources:
    """The bundle verdict scoring reads, from a store and hook log on disk."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = tmp_path / "s.db"
    log = tmp_path / "hook-log.jsonl"
    sessions, hooks = [], []
    if own:
        sessions += [
            _session(f"m{i}", "/Users/x/workspace/guacamayo", bash_antipatterns=1) for i in range(6)
        ]
        hooks += [{"hook": "risky_git_guard", "context": "git push blocked"}]
    if automated:
        sessions += [
            _session(f"a{i}-{n}", project)
            for i, (project, _) in enumerate(AUTOMATED)
            for n in range(6)
        ]
        hooks += [
            {"hook": hook, "context": f"reject: {FIXTURE_PLAN}"}
            for hook in ("risky_git_guard", "task_complete_check", "only_in_fixtures")
        ]
    upsert(sessions, store)
    log.write_text(
        "".join(
            json.dumps({"ts": "2026-12-20T10:00:00Z", "exit_code": 2, "repo": "galactus"} | h)
            + "\n"
            for h in hooks
        )
    )
    return _build_signal_sources(store, tmp_path / "workspace", log, log)


def test_no_registered_signal_counts_an_automated_session(tmp_path: Path) -> None:
    """Every registered signal reads the same with and without the automated rows."""
    alone = _sources(tmp_path / "alone", automated=False, own=True)
    mixed = _sources(tmp_path / "mixed", automated=True, own=True)
    names = signals.registered_names()

    assert {n: signals.resolve(n, mixed) for n in names} == {
        n: signals.resolve(n, alone) for n in names
    }


def test_a_store_of_only_automated_sessions_gives_session_signals_no_data(tmp_path: Path) -> None:
    only = _sources(tmp_path, automated=True, own=False)
    for sig in signals.all_signals():
        if sig.state == signals.REGISTERED and sig.kind in (
            signals.KIND_SESSION,
            signals.KIND_HOOKLOG,
        ):
            assert signals.resolve(sig.name, only) is None, sig.name


@pytest.mark.parametrize(
    ("context", "fixture"),
    [
        (f"reject: {FIXTURE_PLAN}", True),
        (f"pass: {FIXTURE_PLAN}", True),
        ("/tmp/wt-44/src/import.ts", True),
        ("git commit blocked (target=/var/folders/0k/T/tmp.4h/checkout)", True),
        ("git push blocked", False),
        ("reject: /Users/x/workspace/galactus/.claude/docs/plans/a.md", False),
        # A real session that reads or removes a temp file is still a real session.
        ("tail -5 /private/tmp/claude-501/x/tasks/b.output", False),
        ("rm -rf /tmp/gal-39-worktree", False),
    ],
)
def test_a_hook_row_is_a_fixture_when_the_path_it_judged_is_temporary(
    context: str, fixture: bool
) -> None:
    assert is_fixture_hook_row({"context": context, "repo": "galactus"}) is fixture


def test_a_hook_row_logged_from_a_temp_directory_is_a_fixture() -> None:
    assert is_fixture_hook_row({"context": "git push blocked", "repo": "tmp"})


def test_the_hook_tile_leaves_fixtures_out_and_counts_a_pass_as_a_pass(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    base = {"ts": "2026-12-20T10:00:00Z", "hook": "plan_status_validate", "repo": "galactus"}
    log.write_text(
        "".join(
            json.dumps(base | row) + "\n"
            for row in (
                {"exit_code": 2, "context": f"reject: {FIXTURE_PLAN}"},
                {"exit_code": 0, "context": f"pass: {FIXTURE_PLAN}"},
                {"exit_code": 2, "context": "reject: /Users/x/a.md"},
                {"exit_code": 0, "context": "pass: /Users/x/a.md"},
                {"exit_code": 0, "context": "warn: /Users/x/a.md"},
            )
        )
    )
    activity = build_hook_activity(log, tmp_path / "absent.jsonl")
    assert (activity.blocks, activity.warns, activity.passes) == (1, 1, 1)


def test_the_scope_line_states_how_many_sessions_were_excluded(tmp_path: Path) -> None:
    store = tmp_path / "s.db"
    rows = [_session(f"a{i}", p) for i, (p, _) in enumerate(AUTOMATED)]
    upsert([*rows, _session("mine", "/Users/x/workspace/guacamayo")], store)

    line = render_scope_line(store, ())

    assert "1 work sessions" in line
    assert (
        "Excluded from every figure: 8 sessions no person ran "
        "(1 review driver, 1 sweep, 1 eval, 5 in a temp directory)"
    ) in line


def test_the_scope_line_says_so_when_nothing_was_excluded(tmp_path: Path) -> None:
    store = tmp_path / "s.db"
    upsert([_session("mine", "/Users/x/workspace/guacamayo")], store)
    assert "Excluded from every figure: 0 sessions no person ran." in render_scope_line(store, ())


def test_every_tab_opens_with_the_scope_line() -> None:
    assert set(SCOPE_TAILS) <= set(registry.REGIONS)
    assert len(SCOPE_TAILS) == 7

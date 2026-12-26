"""Numbers and verdicts that used to be wrong without looking wrong."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from telemetry import dashboard, sweep
from telemetry.atomic import write_text_atomic
from telemetry.factstore import read_findings, upsert_findings
from telemetry.recurrence import compute_recurrence
from telemetry.signals import SignalSources, resolve
from telemetry.verdicts import MIN_SESSIONS_SINCE_START, score_metric
from tests.telemetry.test_sweep import (  # noqa: F401 — clone is a fixture, used by name
    _commit,
    _finding,
    _git,
    _no_gh,
    _repo,
    clone,
)

START = "2026-06-10"


def _sessions(date: str, n: int, **columns: Any) -> list[dict[str, Any]]:
    return [{"session_id": f"{date}-{i}", "date": date, **columns} for i in range(n)]


def _blocks(date: str, hook: str = "task_complete_check") -> dict[str, Any]:
    return {"hook": hook, "ts": f"{date}T10:00:00Z", "exit_code": 2}


# --- experiments are judged on what happened after they started -------------


def test_data_from_before_the_start_does_not_fail_an_experiment() -> None:
    sources = SignalSources(
        sessions=_sessions("2026-06-01", 50, bash_antipatterns=4)
        + _sessions("2026-06-20", MIN_SESSIONS_SINCE_START, bash_antipatterns=0)
    )
    assert score_metric("absence:bash-antipatterns", sources).verdict == "failed"
    assert score_metric("absence:bash-antipatterns", sources, since=START).verdict == "confirmed"


def test_too_few_sessions_after_the_start_is_inconclusive() -> None:
    sources = SignalSources(
        sessions=_sessions("2026-06-01", 50, bash_antipatterns=0)
        + _sessions("2026-06-20", MIN_SESSIONS_SINCE_START - 1, bash_antipatterns=0)
    )
    verdict = score_metric("absence:bash-antipatterns", sources, since=START)
    assert verdict.verdict == "inconclusive"
    assert "only 9 sessions (1 day from 2026-06-20)" in verdict.evidence


def test_the_start_day_itself_does_not_count() -> None:
    sources = SignalSources(sessions=_sessions(START, 50, bash_antipatterns=0))
    assert score_metric("absence:bash-antipatterns", sources, since=START).verdict == "inconclusive"


def test_an_experiment_without_a_start_date_is_inconclusive() -> None:
    sources = SignalSources(sessions=_sessions("2026-06-20", 50, bash_antipatterns=0))
    verdict = score_metric("absence:bash-antipatterns", sources, since="—")
    assert verdict.verdict == "inconclusive"
    assert "start date" in verdict.evidence


def test_a_silent_hook_is_no_data_not_a_clean_record() -> None:
    other = SignalSources(hook_log=[_blocks("2026-06-20", hook="something_else")])
    own = SignalSources(hook_log=[_blocks("2026-06-20")])
    assert resolve("stop-hook-e2e-false-blocks", other) is None
    assert resolve("stop-hook-e2e-false-blocks", own) == 1.0


# --- findings are counted once ----------------------------------------------


def _store_with_unkeyed_copies(tmp_path: Path) -> Path:
    store = tmp_path / "sessions.db"
    row = {
        "id": "CR-001",
        "repo": "r",
        "file": "a.py",
        "title": "Bug",
        "date": "2026-06-01",
        "merge_impact": "blocker",
    }
    upsert_findings([row], store)
    with sqlite3.connect(store) as conn:
        for _ in range(5):
            conn.execute(
                "INSERT INTO findings (id, repo, file, title, date, merge_impact)"
                " VALUES ('CR-001', 'r', 'a.py', 'Bug', '2026-06-01', 'blocker')"
            )
    return store


def test_rows_without_a_uid_are_not_counted(tmp_path: Path) -> None:
    store = _store_with_unkeyed_copies(tmp_path)
    assert len(read_findings(store)) == 1
    assert dashboard._findings_totals(store) == (1, 1)


def test_recurrence_counts_a_problem_once_however_often_it_is_reported() -> None:
    def report(date: str, file: str) -> dict[str, Any]:
        return {
            "repo": "r",
            "file": file,
            "title": "resource leak on exception path",
            "category": "correctness",
            "occurred": date,
            "date": date,
        }

    findings = [report(f"2026-06-0{d}", "a.py") for d in (3, 1, 2)] + [report("2026-06-04", "b.py")]
    group = next(
        g
        for g in compute_recurrence(findings, today="2026-06-05")
        if g.pattern_key == "resource-leak"
    )
    assert group.count == 2
    assert group.first_seen == "2026-06-01"


# --- the sweep reviews every changed file eventually ------------------------


def test_files_over_the_cap_are_reviewed_by_the_next_sweep(
    clone: Path,  # noqa: F811 — the imported fixture, requested by name
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sweep, "MAX_REVIEW_FILES", 2)
    for name in ("b", "c", "d"):
        _commit(clone, f"src/{name}.py")
    _git(clone, "push", "-q", "origin", "HEAD:main")
    reviewed: list[str] = []
    runs = 0

    async def fake_scan(dimension: str, files: list[str], _config: Any) -> list[dict]:
        if dimension == "correctness":
            nonlocal runs
            runs += 1
            reviewed.extend(files)
        return []

    def run(today: str) -> str:
        return sweep.run_sweep(
            [_repo(clone)],
            today=today,
            sweeps_dir=tmp_path / "sweeps",
            board_path=tmp_path / "b.json",
            gh=_no_gh,
            scan_fn=fake_scan,
        ).read_text()

    assert "wait for the next sweep" in run("2026-10-29")
    run("2026-11-05")  # no new commits, but files are waiting
    assert sorted(reviewed) == ["src/a.py", "src/b.py", "src/c.py", "src/d.py"]
    run("2026-11-12")
    assert runs == 2, "nothing is left to review"


# --- the dashboard ----------------------------------------------------------


def test_decision_target_is_escaped() -> None:
    for target in (
        {"repo": "<img src=x>", "issue_num": "<b>"},
        {"repo": "<img src=x>", "branch": "<b>"},
        {"repo": "<img src=x>"},
    ):
        assert "<" not in dashboard._decision_target({"target": target})


def test_one_broken_region_does_not_stop_the_others() -> None:
    def broken() -> str:
        raise ValueError("bad <row>")

    regions, errors = dashboard.render_regions(
        {"BAD": broken, "GOOD": lambda: "<p>ok</p>", "DATA-BLOCK": broken}
    )
    assert regions["GOOD"] == "<p>ok</p>"
    assert "could not be computed" in regions["BAD"]
    assert "bad &lt;row&gt;" in regions["BAD"]
    assert "DATA-BLOCK" not in regions, "HTML inside its <script> would break every chart"
    assert set(errors) == {"BAD", "DATA-BLOCK"}


def test_a_failed_write_leaves_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "findings.json"
    target.write_text("old")

    def fail(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        write_text_atomic(target, "new")
    assert target.read_text() == "old"
    assert list(tmp_path.iterdir()) == [target], "no temp file left behind"


def test_atomic_write_keeps_a_symlink_and_the_file_mode(tmp_path: Path) -> None:
    real = tmp_path / "real.html"
    real.write_text("old")
    real.chmod(0o640)
    link = tmp_path / "link.html"
    link.symlink_to(real)
    write_text_atomic(link, "new")
    assert link.is_symlink()
    assert real.read_text() == "new"
    assert real.stat().st_mode & 0o777 == 0o640

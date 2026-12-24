"""loop-status.json: the one place a loop stage's last run and next due date are derived."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from telemetry import loop_status

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


@pytest.fixture
def sounding(tmp_path: Path) -> Path:
    root = tmp_path / ".sounding"
    (root / "insights").mkdir(parents=True)
    (root / "telemetry").mkdir()
    return root


def _report(sounding: Path, name: str, day: str, body: str = "") -> Path:
    path = sounding / "insights" / name
    path.write_text(body)
    stamp = datetime.fromisoformat(f"{day}T12:00:00").timestamp()
    os.utime(path, (stamp, stamp))
    return path


def _actions(sounding: Path, *rows: dict) -> None:
    (sounding / "telemetry" / "actions.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows)
    )


def _decision(report: str, finding: str, outcome: str) -> dict:
    return {
        "action": "retro_proposal",
        "target": {"report": report, "finding": finding},
        "outcome": outcome,
    }


def test_insights_date_is_the_newest_header_not_the_last_one(sounding: Path) -> None:
    (sounding / "insights" / "insights-log.md").write_text(
        "## 2026-12-20, run\n\n## 2026-11-02, older run appended later\n\n## 2026-99-99\n"
    )
    assert loop_status.last_insights_date(sounding) == "2026-12-20"


def test_feedback_date_reads_the_run_header_the_log_writes(sounding: Path) -> None:
    (sounding / "telemetry" / "feedback-log.md").write_text(
        "# Feedback Run — 2026-11-20\n\n## 2026-12-01 a section, not a run\n"
    )
    assert loop_status.last_feedback_date(sounding) == "2026-11-20"


def test_retro_round_is_the_latest_by_date_not_by_position(sounding: Path) -> None:
    (sounding / "tooling-ledger-log.md").write_text(
        "## R16 — 2026-12-24\n\nrows\n\n## R15 — 2026-12-17\n\n## R3 undated\n"
    )
    assert loop_status.last_retro_round(sounding) == (16, "2026-12-24")


def test_missing_files_mean_never_not_an_error(sounding: Path) -> None:
    assert loop_status.last_insights_date(sounding) is None
    assert loop_status.last_feedback_date(sounding) is None
    assert loop_status.last_retro_round(sounding) is None

    status = loop_status.collect(sounding, now=NOW)
    assert status["stages"]["insights"]["overdue"] is True
    assert status["stages"]["retro"]["overdue"] is True
    assert status["stages"]["retro"]["last_report"] is None
    assert status["stages"]["capture"] == {"last": None, "age_days": None}
    assert status["proposals"]["undecided"] == 0
    assert status["ledger"] == {"active": 0, "overdue": [], "last_graduation": None}


def test_a_deferred_proposal_stays_undecided(sounding: Path) -> None:
    name = "2026-12-24-retro-auto.md"
    _report(sounding, name, "2026-12-24", "### F1: a\n### F2: b\n### F6b: c\n#### not a finding\n")
    _actions(
        sounding,
        _decision(name, "F1", "accepted"),
        _decision(name, "F2", "deferred"),
        _decision("2026-12-01-retro-auto.md", "F6b", "rejected"),
    )
    rows = loop_status._action_rows(sounding / "telemetry" / "actions.jsonl")
    assert loop_status.proposal_counts(sounding, rows) == {
        "report": name,
        "findings": 3,
        "decided": 1,
        "deferred": 1,
        "undecided": 2,
        "evidence_ok": [],
        "needs_feedback": [],
        "person_only": [],
        "unjudged": ["F2", "F6b"],
    }


def test_a_later_decision_replaces_a_deferral(sounding: Path) -> None:
    name = "2026-12-24-retro-auto.md"
    _report(sounding, name, "2026-12-24", "### F1: a\n")
    _actions(sounding, _decision(name, "F1", "deferred"), _decision(name, "F1", "rejected"))
    rows = loop_status._action_rows(sounding / "telemetry" / "actions.jsonl")
    assert loop_status.proposal_counts(sounding, rows)["undecided"] == 0


@pytest.mark.parametrize(
    ("report_day", "next_due", "overdue"),
    [
        ("2026-12-24", "2026-12-31", False),
        # Due today: the 09:30 job may simply not have run yet.
        ("2026-12-17", "2026-12-24", False),
        ("2026-12-16", "2026-12-23", True),
    ],
)
def test_retro_is_overdue_from_the_day_after_it_was_due(
    sounding: Path, report_day: str, next_due: str, overdue: bool
) -> None:
    _report(sounding, f"{report_day}-retro-R1.md", report_day)
    retro = loop_status.collect(sounding, now=NOW)["stages"]["retro"]
    assert (retro["last_report_date"], retro["next_due"], retro["overdue"]) == (
        report_day,
        next_due,
        overdue,
    )


@pytest.mark.parametrize(("last", "overdue"), [("2026-12-20", False), ("2026-12-19", True)])
def test_insights_is_overdue_past_day_four(sounding: Path, last: str, overdue: bool) -> None:
    (sounding / "insights" / "insights-log.md").write_text(f"## {last}\n")
    insights = loop_status.collect(sounding, now=NOW)["stages"]["insights"]
    assert insights["overdue"] is overdue
    assert insights["age_days"] == (NOW.date() - datetime.fromisoformat(last).date()).days


@pytest.mark.parametrize(
    ("insights", "feedback", "next_due", "overdue"),
    [
        ("2026-12-20", "2026-12-20", None, False),  # the run covers the newest claims
        ("2026-12-20", "2026-12-22", None, False),
        ("2026-12-24", "2026-12-20", "2026-12-25", False),  # due, the job has a day
        ("2026-12-22", "2026-12-20", "2026-12-23", True),
        ("2026-12-22", None, "2026-12-23", True),  # never run, claims waiting
        (None, None, None, False),  # no claims to check
    ],
)
def test_feedback_is_due_only_while_insights_is_newer(
    sounding: Path, insights: str | None, feedback: str | None, next_due: str | None, overdue: bool
) -> None:
    if insights:
        (sounding / "insights" / "insights-log.md").write_text(f"## {insights}\n")
    if feedback:
        (sounding / "telemetry" / "feedback-log.md").write_text(
            f"# Feedback Run — {feedback} (unattended)\n"
        )
    stage = loop_status.collect(sounding, now=NOW)["stages"]["feedback"]
    assert (stage["last"], stage["next_due"], stage["overdue"]) == (feedback, next_due, overdue)


def test_a_failed_feedback_spawn_reaches_the_attention_list(sounding: Path) -> None:
    _actions(
        sounding, {"action": "spawn_feedback", "outcome": "failed", "reason": "claude exited 1"}
    )
    status = loop_status.collect(sounding, now=NOW)
    assert status["stages"]["feedback"]["last_spawn"]["outcome"] == "failed"
    assert "feedback: last unattended run failed (claude exited 1)" in status["attention"]


def test_last_spawn_skips_declines_and_keeps_the_failure_reason(sounding: Path) -> None:
    _actions(
        sounding,
        {"ts": "t1", "action": "spawn_retro", "outcome": "acted", "reason": "ok"},
        {"ts": "t2", "action": "spawn_retro", "outcome": "failed", "reason": "claude exited 3"},
        {"ts": "t3", "action": "spawn_retro", "outcome": "declined", "reason": "lockfile_held"},
        {"ts": "t4", "action": "spawn_insights", "outcome": "acted", "reason": "staleness"},
    )
    stages = loop_status.collect(sounding, now=NOW)["stages"]
    assert stages["retro"]["last_spawn"] == {
        "ts": "t2",
        "outcome": "failed",
        "reason": "claude exited 3",
    }
    assert stages["insights"]["last_spawn"]["ts"] == "t4"


def test_a_broken_actions_line_is_skipped(sounding: Path) -> None:
    (sounding / "telemetry" / "actions.jsonl").write_text(
        'not json\n[1]\n{"action": "spawn_retro", "outcome": "acted", "ts": "t"}\n'
    )
    assert loop_status.collect(sounding, now=NOW)["stages"]["retro"]["last_spawn"]["ts"] == "t"


def test_write_creates_the_file_and_its_folder(tmp_path: Path) -> None:
    sounding = tmp_path / ".sounding"
    path = loop_status.write(sounding)
    assert path == sounding / "telemetry" / "loop-status.json"
    status = json.loads(path.read_text())
    assert set(status) == {
        "collected_at",
        "stages",
        "proposals",
        "judge",
        "ledger",
        "portfolio",
        "attention",
    }
    assert set(status["stages"]) == {"capture", "insights", "feedback", "retro"}
    assert status["stages"]["feedback"]["overdue"] is False

"""Ledger auto-graduation: the one change the loop applies with nobody watching."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from telemetry import graduation, loop_status

TODAY = date(2026, 12, 30)
METRIC = "count-drop:bash-antipatterns-mean below 20"
CHANGE = "R16 successor: dedicated tool before the shell"
HEADER = "# Ledger\n\n| Date | Change | Area | Metric | Status |\n|---|---|---|---|---|\n"


def _line(
    change: str = CHANGE,
    metric: str = METRIC,
    status: str = "hypothesis — work plane; due 2027-01-03",
    day: str = "2026-12-24",
) -> str:
    return f"| {day} | {change} | friction | `{metric}` | {status} |"


def _verdict(run_at: str, verdict: str = "confirmed", **overrides: Any) -> dict[str, Any]:
    row = {
        "experiment": CHANGE,
        "date": "2026-12-24",
        "metric": METRIC,
        "verdict": verdict,
        "evidence": "bash-antipatterns-mean=12.0, below 20",
        "run_at": f"{run_at}T08:02:00+00:00",
    }
    return {**row, **overrides}


HELD = [_verdict("2026-12-26"), _verdict("2026-12-28"), _verdict("2026-12-30")]


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path, Path]:
    ledger = tmp_path / "tooling-ledger.md"
    ledger.write_text(HEADER + _line() + "\n")
    log = tmp_path / "tooling-ledger-log.md"
    log.write_text("## R16 — 2026-12-24\n\nrows\n")
    return ledger, log, tmp_path / "telemetry" / "actions.jsonl"


def _decide(verdicts: list[dict[str, Any]], **row: str) -> graduation.Decision:
    (parsed,) = graduation.active_rows(HEADER + _line(**row))
    return graduation.decide(parsed, verdicts, TODAY)


def test_active_rows_skips_the_header_and_prose() -> None:
    (row,) = graduation.active_rows("prose | with | pipes\n" + HEADER + _line() + "\n")
    assert (row.date, row.change, row.area, row.metric) == (
        "2026-12-24",
        CHANGE,
        "friction",
        METRIC,
    )


def test_a_verdict_confirmed_across_the_span_graduates() -> None:
    decision = _decide(HELD)
    assert decision.graduate
    assert decision.confirmed_since == "2026-12-26"
    assert decision.confirmed_runs == 3
    assert "2026-12-26 to 2026-12-30" in decision.reason


def test_two_runs_on_one_day_are_not_two_runs_in_a_row() -> None:
    same_day = [
        _verdict("2026-12-30"),
        {**_verdict("2026-12-30"), "run_at": "2026-12-30T14:00:00+00:00"},
    ]
    decision = _decide(same_day)
    assert not decision.graduate
    assert "0 of 4 days" in decision.reason


def test_a_streak_shorter_than_the_span_waits() -> None:
    decision = _decide([_verdict("2026-12-28"), _verdict("2026-12-30")])
    assert not decision.graduate
    assert "2 of 4 days (since 2026-12-28)" in decision.reason


def test_a_break_in_the_streak_starts_it_again() -> None:
    verdicts = [
        _verdict("2026-12-25"),
        _verdict("2026-12-27", "trending"),
        _verdict("2026-12-29"),
        _verdict("2026-12-30"),
    ]
    decision = _decide(verdicts)
    assert not decision.graduate
    assert decision.confirmed_since == "2026-12-29"


@pytest.mark.parametrize("verdict", ["trending", "failed", "inconclusive"])
def test_only_confirmed_graduates(verdict: str) -> None:
    decision = _decide([*HELD[:2], _verdict("2026-12-30", verdict)])
    assert not decision.graduate
    assert decision.reason == f"latest verdict is {verdict}"


def test_a_stale_streak_does_not_graduate() -> None:
    """Scoring stopped a week ago: the streak says nothing about today."""
    old = [_verdict("2026-12-15"), _verdict("2026-12-19"), _verdict("2026-12-23")]
    decision = _decide(old)
    assert not decision.graduate
    assert "scoring has stopped" in decision.reason


def test_a_rewritten_metric_starts_the_streak_again() -> None:
    old_metric = [{**v, "metric": "count-drop:bash-antipatterns below 5"} for v in HELD]
    decision = _decide(old_metric)
    assert not decision.graduate
    assert decision.reason == "not scored since its metric was rewritten"

    decision = _decide([*old_metric[:2], _verdict("2026-12-30")])
    assert not decision.graduate
    assert decision.confirmed_since == "2026-12-30"


def test_verdicts_for_another_row_do_not_count() -> None:
    other = [{**v, "experiment": "some other change"} for v in HELD]
    assert _decide(other).reason == "never scored"
    other_date = [{**v, "date": "2026-08-01"} for v in HELD]
    assert _decide(other_date).reason == "never scored"


@pytest.mark.parametrize(
    "row",
    [
        {"change": "Assert the link in quick-pr. PROPOSED, not applied"},
        {"status": "hypothesis — hook not yet deployed; due 2027-01-03"},
        {"status": "hypothesis — Not applied; due 2027-01-03"},
    ],
)
def test_a_row_whose_lever_was_never_applied_stays(row: dict[str, str]) -> None:
    verdicts = [{**v, "experiment": row.get("change", CHANGE)} for v in HELD]
    decision = _decide(verdicts, **row)
    assert not decision.graduate
    assert decision.reason.startswith("lever not applied")


def test_a_row_on_an_unregistered_signal_stays() -> None:
    metric = "count-drop:no-such-signal below 1"
    decision = _decide([{**v, "metric": metric} for v in HELD], metric=metric)
    assert not decision.graduate
    assert decision.reason == "signal `no-such-signal` is unregistered"


def test_every_clause_must_be_registered() -> None:
    metric = "count-drop:bash-antipatterns-mean below 20` + `absence:no-such-signal"
    decision = _decide([{**v, "metric": metric} for v in HELD], metric=metric)
    assert not decision.graduate
    assert "no-such-signal" in decision.reason


def test_a_row_with_no_typed_metric_stays() -> None:
    assert _decide(HELD, metric="—").reason == "no typed metric to score"


def test_graduation_moves_the_row_and_logs_it(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    kept = _line(change="another change", metric="count-drop:file-not-found-errors below 9")
    ledger.write_text(HEADER + _line() + "\n" + kept + "\n\nNotes after the table.\n")

    decisions = graduation.graduate(ledger, log, actions_log, HELD, today=TODAY)

    assert [d.graduate for d in decisions] == [True, False]
    assert ledger.read_text() == HEADER + kept + "\n\nNotes after the table.\n"

    log_text = log.read_text()
    assert log_text.startswith("## R16 — 2026-12-24\n\nrows\n\n## Auto-graduated — 2026-12-30\n")
    (log_row,) = [ln for ln in log_text.splitlines() if ln.startswith("| 2026-12-24")]
    assert f"| {CHANGE} | friction | verified | `{METRIC}` — auto-graduated" in log_row
    assert "Last reading: bash-antipatterns-mean=12.0, below 20." in log_row

    (record,) = [json.loads(ln) for ln in actions_log.read_text().splitlines()]
    assert record["action"] == "graduate_ledger_row"
    assert record["outcome"] == "acted"
    assert record["plane"] == "metacognition"
    assert record["target"] == {"experiment": CHANGE, "date": "2026-12-24", "metric": METRIC}
    assert "3 runs in a row" in record["reason"]


def test_the_log_row_reads_back_as_a_verified_experiment(files: tuple[Path, Path, Path]) -> None:
    from telemetry.dashboard.sources import parse_ledger

    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY)
    (exp,) = parse_ledger(ledger, log)
    assert (exp.name, exp.date, exp.status) == (CHANGE, "2026-12-24", "verified")


def test_the_auto_section_is_not_read_as_a_retro_round(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY)
    assert loop_status.last_retro_round(log.parent) == (16, "2026-12-24")


def test_a_second_graduation_the_same_day_joins_the_section(
    files: tuple[Path, Path, Path],
) -> None:
    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY)
    second = "a second change"
    ledger.write_text(HEADER + _line(change=second) + "\n")
    graduation.graduate(
        ledger, log, actions_log, [{**v, "experiment": second} for v in HELD], today=TODAY
    )
    log_text = log.read_text()
    assert log_text.count("## Auto-graduated — 2026-12-30") == 1
    assert log_text.count("| verified |") == 2
    assert log_text.rstrip().splitlines()[-1].startswith(f"| 2026-12-24 | {second} |")


def test_dry_run_decides_and_moves_nothing(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    before = (ledger.read_text(), log.read_text())
    (decision,) = graduation.graduate(ledger, log, actions_log, HELD, today=TODAY, dry_run=True)
    assert decision.graduate
    assert (ledger.read_text(), log.read_text()) == before
    assert not actions_log.exists()


def test_nothing_to_graduate_writes_nothing(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    before = (ledger.read_text(), log.read_text())
    (decision,) = graduation.graduate(ledger, log, actions_log, [], today=TODAY)
    assert not decision.graduate
    assert (ledger.read_text(), log.read_text()) == before
    assert not actions_log.exists()


def test_a_missing_ledger_is_no_decisions(tmp_path: Path) -> None:
    assert (
        graduation.graduate(
            tmp_path / "none.md", tmp_path / "log.md", tmp_path / "a.jsonl", HELD, today=TODAY
        )
        == []
    )


def test_a_pipe_in_the_evidence_cannot_break_the_log_table(
    files: tuple[Path, Path, Path],
) -> None:
    ledger, log, actions_log = files
    verdicts = [{**v, "evidence": "a | b\nc"} for v in HELD]
    graduation.graduate(ledger, log, actions_log, verdicts, today=TODAY)
    (log_row,) = [ln for ln in log.read_text().splitlines() if ln.startswith("| 2026-12-24")]
    assert log_row.count("|") == 6
    assert "Last reading: a / b c." in log_row


def test_loop_status_reports_the_last_graduation(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY)
    rows = loop_status._action_rows(actions_log)
    moved = loop_status.last_graduation(rows)
    assert moved is not None
    assert moved["rows"] == 1
    assert loop_status.last_graduation([]) is None
    assert loop_status.last_graduation([{"action": "spawn_retro", "outcome": "acted"}]) is None

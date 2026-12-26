"""Ledger auto-graduation: the one change the loop applies with nobody watching."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from telemetry import graduation, loop_status
from telemetry.signals import SignalSources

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


def _sources(antipatterns: int = 12, sessions: int = 12) -> SignalSources:
    """Sessions after the first confirmed run, for the second window of a streak."""
    rows = [{"date": "2026-12-29", "bash_antipatterns": antipatterns}] * sessions
    return SignalSources(sessions=rows)


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path, Path]:
    ledger = tmp_path / "tooling-ledger.md"
    ledger.write_text(HEADER + _line() + "\n")
    log = tmp_path / "tooling-ledger-log.md"
    log.write_text("## R16 — 2026-12-24\n\nrows\n")
    return ledger, log, tmp_path / "telemetry" / "actions.jsonl"


def _decide(verdicts: list[dict[str, Any]], **row: str) -> graduation.Decision:
    (parsed,) = graduation.active_rows(HEADER + _line(**row))
    return graduation.decide(parsed, verdicts, TODAY, _sources())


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


@pytest.mark.parametrize("verdict", ["trending", "inconclusive"])
def test_a_verdict_that_decides_nothing_stays(verdict: str) -> None:
    decision = _decide([*HELD[:2], _verdict("2026-12-30", verdict)])
    assert not decision.graduate
    assert decision.reason == f"latest verdict is {verdict}"


def test_one_failed_run_after_a_confirmed_streak_stays() -> None:
    decision = _decide([*HELD[:2], _verdict("2026-12-30", "failed")])
    assert not decision.graduate
    assert decision.reason == "failed for 0 of 4 days (since 2026-12-30)"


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


def test_a_run_moves_no_more_rows_than_the_cap_and_backs_up_the_ledger(
    files: tuple[Path, Path, Path],
) -> None:
    ledger, log, actions_log = files
    count = graduation.MAX_GRADUATIONS_PER_RUN + 2
    lines = [_line(change=f"change {n}") for n in range(count)]
    before = HEADER + "\n".join(lines) + "\n"
    ledger.write_text(before)
    held = [{**v, "experiment": f"change {n}"} for n in range(count) for v in HELD]

    decisions = graduation.graduate(ledger, log, actions_log, held, today=TODAY, sources=_sources())

    cap = graduation.MAX_GRADUATIONS_PER_RUN
    assert [d.graduate for d in decisions] == [True] * cap + [False] * 2
    assert all(graduation.HELD_OVER_CAP in d.reason for d in decisions[cap:])
    assert ledger.read_text() == HEADER + "\n".join(lines[cap:]) + "\n"
    assert len(actions_log.read_text().splitlines()) == cap
    backup = ledger.with_name(f"{ledger.name}.bak-{TODAY.isoformat()}")
    assert backup.read_text() == before

    # A second run the same day moves the held rows and leaves the first backup alone.
    graduation.graduate(ledger, log, actions_log, held, today=TODAY, sources=_sources())
    assert ledger.read_text() == HEADER
    assert backup.read_text() == before


def test_graduation_moves_the_row_and_logs_it(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    kept = _line(change="another change", metric="count-drop:file-not-found-errors below 9")
    ledger.write_text(HEADER + _line() + "\n" + kept + "\n\nNotes after the table.\n")

    decisions = graduation.graduate(ledger, log, actions_log, HELD, today=TODAY, sources=_sources())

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
    assert record["target"] == {
        "experiment": CHANGE,
        "date": "2026-12-24",
        "metric": METRIC,
        "verdict": "verified",
    }
    assert "3 runs in a row" in record["reason"]


def test_the_log_row_reads_back_as_a_verified_experiment(files: tuple[Path, Path, Path]) -> None:
    from telemetry.dashboard.sources import parse_ledger

    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY, sources=_sources())
    (exp,) = parse_ledger(ledger, log)
    assert (exp.name, exp.date, exp.status) == (CHANGE, "2026-12-24", "verified")


def test_the_auto_section_is_not_read_as_a_retro_round(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY, sources=_sources())
    assert loop_status.last_retro_round(log.parent) == (16, "2026-12-24")


def test_a_second_graduation_the_same_day_joins_the_section(
    files: tuple[Path, Path, Path],
) -> None:
    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY, sources=_sources())
    second = "a second change"
    ledger.write_text(HEADER + _line(change=second) + "\n")
    graduation.graduate(
        ledger,
        log,
        actions_log,
        [{**v, "experiment": second} for v in HELD],
        today=TODAY,
        sources=_sources(),
    )
    log_text = log.read_text()
    assert log_text.count("## Auto-graduated — 2026-12-30") == 1
    assert log_text.count("| verified |") == 2
    assert log_text.rstrip().splitlines()[-1].startswith(f"| 2026-12-24 | {second} |")


def test_dry_run_decides_and_moves_nothing(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    before = (ledger.read_text(), log.read_text())
    (decision,) = graduation.graduate(
        ledger, log, actions_log, HELD, today=TODAY, sources=_sources(), dry_run=True
    )
    assert decision.graduate
    assert (ledger.read_text(), log.read_text()) == before
    assert not actions_log.exists()


def test_nothing_to_graduate_writes_nothing(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    before = (ledger.read_text(), log.read_text())
    (decision,) = graduation.graduate(ledger, log, actions_log, [], today=TODAY, sources=_sources())
    assert not decision.graduate
    assert (ledger.read_text(), log.read_text()) == before
    assert not actions_log.exists()


def test_a_missing_ledger_is_no_decisions(tmp_path: Path) -> None:
    assert (
        graduation.graduate(
            tmp_path / "none.md",
            tmp_path / "log.md",
            tmp_path / "a.jsonl",
            HELD,
            today=TODAY,
            sources=_sources(),
        )
        == []
    )


def test_a_pipe_in_the_evidence_cannot_break_the_log_table(
    files: tuple[Path, Path, Path],
) -> None:
    ledger, log, actions_log = files
    verdicts = [{**v, "evidence": "a | b\nc"} for v in HELD]
    graduation.graduate(ledger, log, actions_log, verdicts, today=TODAY, sources=_sources())
    (log_row,) = [ln for ln in log.read_text().splitlines() if ln.startswith("| 2026-12-24")]
    assert log_row.count("|") == 6
    assert "Last reading: a / b c." in log_row


def test_loop_status_reports_the_last_graduation(files: tuple[Path, Path, Path]) -> None:
    ledger, log, actions_log = files
    graduation.graduate(ledger, log, actions_log, HELD, today=TODAY, sources=_sources())
    rows = loop_status._action_rows(actions_log)
    moved = loop_status.last_graduation(rows)
    assert moved is not None
    assert moved["rows"] == 1
    assert loop_status.last_graduation([]) is None
    assert loop_status.last_graduation([{"action": "spawn_retro", "outcome": "acted"}]) is None


# --- A failure leaves the ledger too (#180) -----------------------------------------

RATIO = "ratio:agent-calls-on-session-default below 10%"
PAST_DUE = "hypothesis — work plane; due 2026-12-29"


def _failed(run_at: str, reading: float = 31.0, metric: str = RATIO) -> dict[str, Any]:
    evidence = f"agent-calls-on-session-default={reading}%, 21.0pt from below 10.0% threshold"
    return _verdict(run_at, "failed", metric=metric, evidence=evidence)


FAILING = [_failed("2026-12-26"), _failed("2026-12-28"), _failed("2026-12-30")]


def test_a_row_failing_past_its_due_date_is_archived_as_failed() -> None:
    decision = _decide(FAILING, metric=RATIO, status=PAST_DUE)
    assert decision.graduate
    assert decision.verdict == "failed"
    assert decision.reason == (
        "failed on 3 runs in a row, 2026-12-26 to 2026-12-30; past its due date 2026-12-29"
    )


def test_a_failing_row_is_not_closed_before_its_due_date() -> None:
    """A lever gets its two retro rounds, however badly the first readings go."""
    decision = _decide(FAILING, metric=RATIO)  # due 2027-01-03
    assert not decision.graduate
    assert "not yet due" in decision.reason
    assert "2027-01-03" in decision.reason


def test_a_row_with_no_due_date_is_due_ten_days_after_it_started() -> None:
    (row,) = graduation.active_rows(HEADER + _line(metric=RATIO, status="hypothesis"))
    assert graduation.due_date(row) == date(2027, 1, 3)


def test_a_by_date_in_the_metric_is_the_due_date() -> None:
    metric = "count-drop:human-merged-prs-without-closing-links below 1 by 2026-12-27"
    (row,) = graduation.active_rows(HEADER + _line(metric=metric, status="hypothesis"))
    assert graduation.due_date(row) == date(2026, 12, 27)


def test_a_ratio_that_moved_away_from_its_target_is_made_worse() -> None:
    runs = [_failed("2026-12-26", 24.0), _failed("2026-12-28", 30.5), _failed("2026-12-30", 41.0)]
    decision = _decide(runs, metric=RATIO, status=PAST_DUE)
    assert decision.graduate
    assert decision.verdict == "made-worse"
    assert "24% on 2026-12-26 to 41% on 2026-12-30" in decision.reason


def test_a_failing_ratio_that_improved_is_failed_not_made_worse() -> None:
    runs = [_failed("2026-12-26", 41.0), _failed("2026-12-30", 24.0)]
    assert _decide(runs, metric=RATIO, status=PAST_DUE).verdict == "failed"


def test_made_worse_is_measured_from_the_first_scoring_not_the_failed_streak() -> None:
    """The row trended at 18% before it failed: that reading is where it started."""
    trending = _verdict(
        "2026-12-25",
        "trending",
        metric=RATIO,
        evidence="agent-calls-on-session-default=18.0%, within 8.0pt of below 10.0% threshold",
    )
    runs = [trending, _failed("2026-12-26", 41.0), _failed("2026-12-30", 30.0)]
    assert _decide(runs, metric=RATIO, status=PAST_DUE).verdict == "made-worse"


def test_a_count_is_never_called_made_worse() -> None:
    """A count since the start date only grows, so a higher one says nothing."""
    metric = "absence:bash-antipatterns"
    runs = [
        _verdict(day, "failed", metric=metric, evidence=f"bash-antipatterns={n} (expected 0)")
        for day, n in (("2026-12-26", 3), ("2026-12-30", 9))
    ]
    assert _decide(runs, metric=metric, status=PAST_DUE).verdict == "failed"


def test_a_trending_row_past_due_stays_and_says_it_is_overdue() -> None:
    """Trending is not a failure. A person closes it; the loop only says it is late."""
    runs = [_verdict("2026-12-28", "trending"), _verdict("2026-12-30", "trending")]
    decision = _decide(runs, status=PAST_DUE)
    assert not decision.graduate
    assert decision.reason.startswith("latest verdict is trending; overdue since 2026-12-29")


def test_a_failed_row_is_written_to_the_log_and_the_action_log(
    files: tuple[Path, Path, Path],
) -> None:
    from telemetry.dashboard.sources import parse_ledger

    ledger, log, actions_log = files
    ledger.write_text(HEADER + _line(metric=RATIO, status=PAST_DUE) + "\n")
    graduation.graduate(ledger, log, actions_log, FAILING, today=TODAY, sources=_sources())

    assert CHANGE not in ledger.read_text()
    assert f"| friction | failed | `{RATIO}` — auto-graduated: failed on 3 runs" in log.read_text()
    (record,) = [json.loads(ln) for ln in actions_log.read_text().splitlines()]
    assert record["target"]["verdict"] == "failed"
    (exp,) = parse_ledger(ledger, log)
    assert exp.status == "failed"


# --- Re-check of archived verified rows (#180) ----------------------------------------


def test_recheck_scores_only_verified_rows_with_a_registered_typed_metric() -> None:
    from telemetry.signals import SignalSources

    log = (
        "## R16 — 2026-12-24\n\n| Date | Change | Area | Verdict | Evidence |\n|---|---|---|---|---|\n"
        "| 2026-12-01 | typed | friction | verified | `absence:bash-antipatterns` — read 0. |\n"
        "| 2026-12-01 | by hand | workflow | verified | Confirmed present in CLAUDE.md |\n"
        "| 2026-12-01 | no signal | workflow | verified | `presence:nobody-declared-this` — seen |\n"
        "| 2026-12-01 | a failure | friction | failed | `absence:bash-antipatterns` — read 9. |\n"
    )
    typed, by_hand, no_signal = graduation.recheck_verified(log, SignalSources(sessions=[]))

    # No sessions since the start date: the scorer says so and confirms nothing.
    assert (typed.change, typed.verdict) == ("typed", "inconclusive")
    assert "sessions since 2026-12-01" in typed.evidence
    assert (by_hand.verdict, by_hand.evidence) == ("", "no typed metric in the Evidence cell")
    assert no_signal.verdict == ""
    assert "`nobody-declared-this` is unregistered" in no_signal.evidence


# --- Two confirmed readings over separate sessions (#213) ----------------------------


@pytest.mark.parametrize(
    ("sources", "later"),
    [
        (_sources(antipatterns=40), "trending"),
        (_sources(sessions=3), "inconclusive"),
    ],
)
def test_a_streak_waits_until_the_later_window_confirms_on_its_own(
    sources: SignalSources, later: str
) -> None:
    (row,) = graduation.active_rows(HEADER + _line())
    decision = graduation.decide(row, HELD, TODAY, sources)
    assert not decision.graduate
    assert f"the sessions after 2026-12-26 alone read {later}" in decision.reason


def test_sessions_the_first_reading_saw_are_not_in_the_later_window() -> None:
    rows = [{"date": "2026-12-26", "bash_antipatterns": 1}] * 50
    (row,) = graduation.active_rows(HEADER + _line())
    assert not graduation.decide(row, HELD, TODAY, SignalSources(sessions=rows)).graduate


def test_a_confirmed_ratio_stored_without_a_sample_size_does_not_count() -> None:
    old = "agent-calls-on-session-default=0% below 10%"
    days = ("2026-12-26", "2026-12-28")
    runs = [_verdict(day, metric=RATIO, evidence=old) for day in days]
    runs.append(_verdict("2026-12-30", metric=RATIO, evidence=f"{old}, n=200"))
    decision = _decide(runs, metric=RATIO)
    assert not decision.graduate
    assert decision.confirmed_since == "2026-12-30"

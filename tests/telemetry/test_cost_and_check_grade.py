"""USD pricing (#211), active time, check grades and duplicate transcripts (#212)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from telemetry import check_grade, pricing, signal_resolvers
from telemetry.consistency import duplicate_sessions
from telemetry.gitstore import _checks
from telemetry.issue_cost import _pr_of_branch
from telemetry.pricing import Price
from telemetry.sessions import (
    CHECK_CLAIMED,
    CHECK_NO_EDITS,
    CHECK_NONE,
    CHECK_SELF,
    _active_minutes,
    _check_grade,
    parse_session,
)
from telemetry.signal_types import SignalSources

PRICES = {
    "claude-fable-5-2": Price(100.0, 500.0, 10.0, 125.0),
    "claude-haiku-5-5": Price(1.0, 5.0, 0.1, 1.25),
}
T0 = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)


def _usage(**tokens: Any) -> dict[str, Any]:
    return {"input_tokens": 1000, "output_tokens": 1000, **tokens}


# --- pricing ---------------------------------------------------------------------------


def test_one_hour_cache_writes_are_split_from_five_minute_ones() -> None:
    buckets: dict[str, dict[str, int]] = {}
    usage = _usage(
        cache_creation_input_tokens=300,
        cache_creation={"ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 200},
    )
    pricing.add_usage(buckets, "claude-haiku-5-5", usage)
    assert buckets["claude-haiku-5-5"]["cache_write_1h"] == 200
    assert buckets["claude-haiku-5-5"]["cache_write_5m"] == 100


def test_synthetic_records_are_not_priced() -> None:
    buckets: dict[str, dict[str, int]] = {}
    pricing.add_usage(buckets, pricing.SYNTHETIC_MODEL, _usage())
    assert buckets == {}


def test_an_unlisted_model_is_unpriced_never_zero() -> None:
    buckets: dict[str, dict[str, int]] = {}
    pricing.add_usage(buckets, "claude-new-9", _usage())
    row = pricing.price_fact_row(buckets, lambda: PRICES)
    assert row["cost_coverage"] == pricing.COVERAGE_NONE
    assert row["cost_usd"] is None
    assert json.loads(row["unpriced_models"]) == ["claude-new-9"]


def test_a_mixed_session_is_partial_and_carries_no_total() -> None:
    buckets: dict[str, dict[str, int]] = {}
    pricing.add_usage(buckets, "claude-haiku-5-5", _usage())
    pricing.add_usage(buckets, "claude-new-9", _usage())
    row = pricing.price_fact_row(buckets, lambda: PRICES)
    assert row["cost_coverage"] == pricing.COVERAGE_PARTIAL
    assert row["cost_usd"] is None


def test_a_dated_snapshot_prices_as_its_alias() -> None:
    assert pricing.price_for("claude-haiku-5-5-20260101", PRICES) == PRICES["claude-haiku-5-5"]


def test_fable_share_is_a_share_of_usd_not_of_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """One Fable and one Haiku request of equal tokens: Fable is ~99% of cost, not 50%."""
    buckets: dict[str, dict[str, int]] = {}
    pricing.add_usage(buckets, "claude-fable-5-2", _usage())
    pricing.add_usage(buckets, "claude-haiku-5-5", _usage())
    row = {"date": "2026-12-26", **pricing.price_fact_row(buckets, lambda: PRICES)}
    unpriced = {
        "date": "2026-12-26",
        **pricing.price_fact_row({"claude-new-9": {}}, lambda: PRICES),
    }
    monkeypatch.setattr(signal_resolvers, "load_prices", lambda: PRICES)
    share = signal_resolvers._fable_share_of_cost_pct(SignalSources(sessions=[row, unpriced]))
    assert share == pytest.approx(99.0, abs=0.1)
    assert getattr(share, "n", None) == 1, "the unpriced session is left out"


def test_a_missing_price_table_prices_nothing(tmp_path: Path) -> None:
    pricing.load_prices.cache_clear()
    try:
        assert pricing.load_prices(tmp_path / "absent.py") == {}
    finally:
        pricing.load_prices.cache_clear()


# --- active time -----------------------------------------------------------------------


def _user(minute: float, text: str = "go") -> dict[str, Any]:
    return {
        "type": "user",
        "timestamp": (T0 + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z"),
        "message": {"role": "user", "content": text},
        "sessionId": "s1",
    }


def test_active_time_caps_an_idle_gap_and_wall_clock_does_not(tmp_path: Path) -> None:
    records = [_user(0), _user(5), _user(305)]
    assert _active_minutes(records) == 35.0
    path = tmp_path / "s1.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    session = parse_session(path)
    assert session is not None
    assert session["active_minutes"] == 35.0
    assert session["duration_minutes"] == pytest.approx(305.0)


def test_active_time_needs_two_timestamps() -> None:
    assert _active_minutes([_user(0)]) is None


# --- check grades ----------------------------------------------------------------------


def _assistant(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}}


def _tool_use(tid: str, name: str, **inp: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def _result(tid: str, *, error: bool = False) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": tid, "content": "ok", "is_error": error}
    return {"type": "user", "message": {"role": "user", "content": [block]}}


EDIT = _assistant(_tool_use("e1", "Edit", file_path="a.py", old_string="a", new_string="b"))


def test_no_edit_is_not_graded() -> None:
    assert _check_grade([_assistant({"type": "text", "text": "hello"})]) == CHECK_NO_EDITS


def test_a_passing_check_after_the_last_edit_is_self_checked() -> None:
    records = [EDIT, _assistant(_tool_use("b1", "Bash", command="uv run pytest -q")), _result("b1")]
    assert _check_grade(records) == CHECK_SELF


def test_a_failing_check_with_a_pass_claim_is_only_claimed() -> None:
    records = [
        EDIT,
        _assistant(_tool_use("b1", "Bash", command="uv run pytest -q")),
        _result("b1", error=True),
        _assistant({"type": "text", "text": "All tests pass now."}),
    ]
    assert _check_grade(records) == CHECK_CLAIMED


def test_a_check_before_the_last_edit_does_not_count() -> None:
    records = [_assistant(_tool_use("b1", "Bash", command="ruff check .")), _result("b1"), EDIT]
    assert _check_grade(records) == CHECK_NONE


def _pr(checks: str, **extra: Any) -> dict[str, Any]:
    return {"repo": "guacamayo", "number": 1, "head_ref": "feat/x", "checks": checks, **extra}


def _graded(grade: str, branch: str = "feat/x") -> dict[str, Any]:
    return {
        "project": "/Users/someone/workspace/guacamayo",
        "branch": branch,
        "date": "2026-12-26",
        "check_grade": grade,
    }


def test_a_session_whose_pr_passed_ci_is_externally_verified() -> None:
    pr_of = _pr_of_branch([_pr("pass")])
    assert (
        check_grade.effective_grade(_graded(CHECK_NONE), pr_of) == check_grade.EXTERNALLY_VERIFIED
    )
    assert check_grade.effective_grade(_graded(CHECK_NO_EDITS), pr_of) == CHECK_NO_EDITS
    assert check_grade.effective_grade(_graded(CHECK_CLAIMED, "other"), pr_of) == CHECK_CLAIMED
    failing = _pr_of_branch([_pr("fail")])
    assert check_grade.effective_grade(_graded(CHECK_CLAIMED), failing) == CHECK_CLAIMED


def test_the_signal_counts_unchecked_sessions_that_changed_files() -> None:
    sessions = [
        _graded(CHECK_NONE),  # upgraded by the passing PR
        _graded(CHECK_SELF, "b"),
        _graded(CHECK_CLAIMED, "c"),
        _graded(CHECK_NONE, "d"),
        _graded(CHECK_NO_EDITS, "e"),
        {"date": "2026-12-26"},  # parsed before grades existed
    ]
    reading = check_grade._unchecked_pct(SignalSources(sessions=sessions, prs=[_pr("pass")]))
    assert reading == 50.0
    assert getattr(reading, "n", None) == 4
    assert check_grade._unchecked_pct(SignalSources(sessions=[_graded(CHECK_NO_EDITS)])) is None


def test_the_repo_table_lists_the_worst_repo_first() -> None:
    worse = [{**_graded(CHECK_NONE, "z"), "project": "/w/alpha"} for _ in range(5)]
    better = [{**_graded(CHECK_SELF, "z"), "project": "/w/beta"} for _ in range(5)]
    repos = check_grade.by_repo(SignalSources(sessions=better + worse))
    assert [r.repo for r in repos] == ["alpha", "beta"]
    assert "| alpha | 5 | 100% |" in check_grade.render(SignalSources(sessions=better + worse))


@pytest.mark.parametrize(
    ("rollup", "expected"),
    [
        (None, None),
        ([], "none"),
        ([{"conclusion": "SUCCESS"}, {"conclusion": "SKIPPED"}], "pass"),
        ([{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}], "fail"),
        ([{"state": "SUCCESS"}, {"status": "IN_PROGRESS", "conclusion": ""}], "pending"),
    ],
)
def test_pr_checks_are_read_from_the_rollup(rollup: Any, expected: str | None) -> None:
    pr = {} if rollup is None else {"statusCheckRollup": rollup}
    assert _checks(pr) == expected


# --- duplicate transcripts -------------------------------------------------------------


def test_one_session_in_two_project_dirs_is_listed_fullest_first(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    (tmp_path / "worktree").mkdir()
    (tmp_path / "repo" / "abc.jsonl").write_text("x" * 10)
    (tmp_path / "worktree" / "abc.jsonl").write_text("x" * 4)
    (tmp_path / "repo" / "solo.jsonl").write_text("x")
    assert duplicate_sessions(tmp_path) == {"abc": [("repo", 10), ("worktree", 4)]}
    assert duplicate_sessions(tmp_path / "absent") == {}


def test_a_price_table_built_from_dataclasses_loads(tmp_path: Path) -> None:
    """librarian's table is a dict of dataclasses, which needs its module in sys.modules
    while it runs; without that every model read as unpriced (found 2026-12-26)."""
    table = tmp_path / "pricing.py"
    table.write_text(
        "from dataclasses import dataclass\n\n"
        "@dataclass(frozen=True)\n"
        "class ModelPrice:\n"
        "    input: float\n    output: float\n    cache_read: float\n    cache_write: float\n\n"
        "PRICES = {'claude-haiku-5-5': ModelPrice(1.0, 5.0, 0.1, 1.25)}\n"
    )
    pricing.load_prices.cache_clear()
    try:
        assert pricing.load_prices(table) == {"claude-haiku-5-5": PRICES["claude-haiku-5-5"]}
    finally:
        pricing.load_prices.cache_clear()

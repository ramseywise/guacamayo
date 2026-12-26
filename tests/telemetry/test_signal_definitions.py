"""Every registered signal carries a definition and a calculation version (#195)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from telemetry import graduation, signal_docs, signals
from telemetry.dashboard.tabs.experiments import render_verdict_trajectories_region
from telemetry.factstore import append_verdicts, read_verdicts
from telemetry.signal_definitions import DEFINITIONS
from telemetry.signal_types import SignalSources

REGISTERED = [s for s in signals.all_signals() if s.resolver is not None]


def test_there_are_registered_signals_to_check() -> None:
    assert len(REGISTERED) >= 36


@pytest.mark.parametrize("signal", REGISTERED, ids=lambda s: s.name)
def test_a_registered_signal_has_a_full_definition_and_a_version(signal: Any) -> None:
    definition = signal.definition
    assert definition is not None, f"{signal.name}: add an entry to signal_definitions.py"
    for field in ("sources", "calculation", "denominator", "missing"):
        assert getattr(definition, field).strip(), f"{signal.name}: `{field}` is empty"
    assert definition.version >= 1
    assert signal.version == definition.version
    if not definition.rebuildable:
        assert definition.rebuild_note.strip(), f"{signal.name}: say why it cannot be rebuilt"


@pytest.mark.parametrize("signal", REGISTERED, ids=lambda s: s.name)
def test_a_version_above_one_says_what_changed(signal: Any) -> None:
    assert len(signal.definition.changes) == signal.definition.version - 1


@pytest.mark.parametrize("signal", REGISTERED, ids=lambda s: s.name)
def test_a_signal_is_marked_as_a_count_exactly_when_its_denominator_says_so(signal: Any) -> None:
    """`count` keeps loop evidence from setting two groups of different size against each
    other on a total. The denominator text is what a reader sees, so the two must agree."""
    says_count = signal.definition.denominator.startswith(("None: a count", "None: an absolute"))
    assert signal.definition.count is says_count


def test_no_definition_is_left_without_its_signal() -> None:
    assert set(DEFINITIONS) == {s.name for s in REGISTERED}


def test_the_rendered_docs_are_the_tracked_docs() -> None:
    assert signal_docs.DOC_PATH.read_text(encoding="utf-8") == signal_docs.render(), (
        "docs/signals.md is out of date: run `uv run telemetry --signal-docs`"
    )


def test_the_docs_check_fails_on_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale = tmp_path / "signals.md"
    stale.write_text("old\n")
    monkeypatch.setattr(signal_docs, "DOC_PATH", stale)

    assert signal_docs.main(["--check"]) == 1
    assert signal_docs.main([]) == 0
    assert signal_docs.main(["--check"]) == 0


def test_versions_text_names_each_registered_signal_once() -> None:
    text = signals.versions_text(
        ["bash-antipatterns-mean", "execution-sessions-with-skills", "bash-antipatterns-mean"]
    )
    assert text == "bash-antipatterns-mean=2,execution-sessions-with-skills=3"
    assert signals.versions_text(["no-such-signal"]) == ""
    assert signals.version_of("no-such-signal") is None


def test_only_two_recorded_and_different_versions_are_a_change() -> None:
    assert signals.same_calculation("a=1", "a=1")
    assert not signals.same_calculation("a=1", "a=2")
    assert signals.same_calculation(None, "a=2")
    assert signals.same_calculation("a=1", "")


# --- The version is stored with each reading ---------------------------------------------


def _stored(**overrides: Any) -> dict[str, Any]:
    row = {
        "experiment": "nudge",
        "date": "2026-12-01",
        "metric": "count-drop:bash-antipatterns-mean below 20",
        "verdict": "confirmed",
        "evidence": "bash-antipatterns-mean=12.0, below 20",
    }
    return {**row, **overrides}


def test_a_verdict_is_stored_with_the_versions_that_produced_it(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    append_verdicts(
        [_stored(versions="bash-antipatterns-mean=1")], store, run_at="2026-12-02T00:00:00Z"
    )
    append_verdicts([_stored()], store, run_at="2026-12-03T00:00:00Z")

    first, second = read_verdicts(store)
    assert first["versions"] == "bash-antipatterns-mean=1"
    assert second["versions"] is None


def test_a_store_made_before_versions_gains_the_column(tmp_path: Path) -> None:
    import sqlite3

    store = tmp_path / "facts.db"
    with sqlite3.connect(store) as conn:
        conn.execute(
            "CREATE TABLE experiment_verdicts (experiment TEXT, date TEXT, metric TEXT, "
            "verdict TEXT, evidence TEXT, run_at TEXT, PRIMARY KEY (experiment, date, run_at))"
        )
        conn.execute(
            "INSERT INTO experiment_verdicts VALUES "
            "('nudge', '2026-12-01', 'm', 'trending', 'e', '2026-12-01T00:00:00Z')"
        )
    append_verdicts([_stored(versions="x=2")], store, run_at="2026-12-02T00:00:00Z")

    old, new = read_verdicts(store)
    assert old["versions"] is None
    assert new["versions"] == "x=2"


# --- A trend breaks where the version changed --------------------------------------------


def _run(day: str, versions: str | None, verdict: str = "confirmed") -> dict[str, Any]:
    return _stored(verdict=verdict, versions=versions, run_at=f"{day}T08:00:00+00:00")


def test_the_trajectory_marks_a_break_where_the_calculation_changed() -> None:
    out = render_verdict_trajectories_region(
        [_run("2026-12-02", "a=1"), _run("2026-12-03", "a=1"), _run("2026-12-04", "a=2")]
    )
    assert out.count("verdict-break") == 1
    assert out.count("verdict-arrow") == 1
    assert out.index("verdict-arrow") < out.index("verdict-break")


def test_runs_stored_before_versions_do_not_break_the_trajectory() -> None:
    out = render_verdict_trajectories_region(
        [_run("2026-12-02", None), _run("2026-12-03", "a=1"), _run("2026-12-04", "a=1")]
    )
    assert "verdict-break" not in out


LEDGER = (
    "| Date | Change | Area | Metric | Status |\n|---|---|---|---|---|\n"
    "| 2026-12-01 | nudge | friction | `count-drop:bash-antipatterns-mean below 20` "
    "| hypothesis; due 2026-12-20 |\n"
)


def _decide(runs: list[dict[str, Any]]) -> graduation.Decision:
    from datetime import date

    (row,) = graduation.active_rows(LEDGER)
    later = SignalSources(sessions=[{"date": "2026-12-07", "bash_antipatterns": 12}] * 12)
    return graduation.decide(row, runs, date(2026, 12, 8), later)


def test_a_streak_on_one_calculation_graduates() -> None:
    held = [
        _run(day, "bash-antipatterns-mean=1") for day in ("2026-12-04", "2026-12-06", "2026-12-08")
    ]
    assert _decide(held).graduate


def test_a_streak_does_not_run_across_a_calculation_change() -> None:
    runs = [
        _run("2026-12-04", "bash-antipatterns-mean=1"),
        _run("2026-12-06", "bash-antipatterns-mean=1"),
        _run("2026-12-08", "bash-antipatterns-mean=2"),
    ]
    decision = _decide(runs)
    assert not decision.graduate
    assert "0 of 4 days" in decision.reason


# --- A window with an end ----------------------------------------------------------------


def test_since_with_an_end_keeps_the_end_day_and_drops_the_start_day() -> None:
    sources = SignalSources(
        sessions=[
            {"date": d} for d in ("2026-12-01", "2026-12-02", "2026-12-05T09:00", "2026-12-06")
        ]
    )
    window = sources.since("2026-12-01", "2026-12-05")
    assert [r["date"] for r in window.sessions] == ["2026-12-02", "2026-12-05T09:00"]
    assert len(sources.since("2026-12-01").sessions) == 3

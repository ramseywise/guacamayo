"""A reading says which days it covers and what unit it is in (#206)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from telemetry import loop_evidence, signals
from telemetry.dashboard import parse_ledger
from telemetry.dashboard.tabs.experiments import render_experiments_region
from telemetry.factstore import append_verdicts
from telemetry.graduation import LedgerRow
from telemetry.signals import SignalSources
from telemetry.verdicts import relabel_units, score_metric

PER_SESSIONS = "file-not-found-per-100-sessions"
PER_CALLS = "file-not-found-per-100-tool-calls"


def _rows(days: list[str], each: int = 12) -> list[dict]:
    return [
        {
            "session_id": f"{day}-{i}",
            "date": day,
            "project": "/Users/x/workspace/guacamayo",
            "bash_antipatterns": 3,
            "tool_counts": '{"Read": 100}',
            "tool_errors": '{"file_not_found": 1}',
        }
        for day in days
        for i in range(each)
    ]


ONE_DAY = SignalSources(sessions=_rows(["2026-12-25"], 36))
SEVEN_DAYS = SignalSources(sessions=_rows([f"2026-12-{d}" for d in range(17, 24)]))
SIX_DAYS = SignalSources(sessions=_rows([f"2026-12-{d}" for d in range(17, 23)]))


def test_a_one_day_window_is_not_labelled_since() -> None:
    """The 0.13 reading: 36 sessions on one day, printed as "since 12-16"."""
    evidence = score_metric(f"count-drop:{PER_CALLS} below 5", ONE_DAY, since="2026-12-16").evidence
    assert "1 day from 2026-12-25, 36 sessions" in evidence
    assert "since" not in evidence


def test_the_label_changes_at_seven_distinct_days() -> None:
    metric = "count-drop:bash-antipatterns-mean below 5"
    six = score_metric(metric, SIX_DAYS, since="2026-12-16").evidence
    seven = score_metric(metric, SEVEN_DAYS, since="2026-12-16").evidence
    assert "6 days from 2026-12-17, 72 sessions" in six
    assert "since" not in six
    assert "since 2026-12-16, 84 sessions" in seven


def test_a_window_too_small_to_judge_is_not_labelled_since_either() -> None:
    few = SignalSources(sessions=_rows(["2026-12-25"], 4))
    evidence = score_metric("absence:bash-antipatterns", few, since="2026-12-16").evidence
    assert "only 4 sessions (1 day from 2026-12-25)" in evidence
    assert "since" not in evidence


def test_the_start_day_is_still_left_out() -> None:
    assert not SignalSources(sessions=_rows(["2026-12-16"])).since("2026-12-16").sessions


def test_a_per_100_signal_never_reads_as_a_percent() -> None:
    for name in signals.registered_names():
        unit = signals.unit_of(name)
        if "per-100" in name:
            assert unit.startswith("per 100 "), name
            for metric in (
                f"ratio:{name} below 200",
                f"ratio:{name} below 0%",
                f"ratio:{name} above 90",
            ):
                evidence = score_metric(metric, SEVEN_DAYS, since="2026-12-16").evidence
                assert "%" not in evidence, evidence
                assert unit in evidence, evidence


def test_a_share_still_reads_as_a_percent() -> None:
    assert signals.unit_of("execution-sessions-with-skills") == "%"
    assert signals.unit_of("bash-antipatterns-mean") == ""


def test_every_share_states_its_unit() -> None:
    """A definition that multiplies by 100 has a unit, so none is labelled by guess."""
    for sig in signals.all_signals():
        if sig.definition and sig.definition.calculation.startswith("100 ×"):
            assert sig.definition.unit, sig.name


LEDGER = f"""\
| Date | Change | Area | Metric | Status |
|---|---|---|---|---|
| 2026-12-16 | read before guessing | rules | `ratio:{PER_SESSIONS} below 40` | hypothesis |
"""


def test_the_dashboard_relabels_a_stored_per_100_percent(tmp_path: Path) -> None:
    """Rows stored before the fix hold "=96.6%"; the page must not repeat it."""
    ledger = tmp_path / "ledger.md"
    ledger.write_text(LEDGER)
    experiments = parse_ledger(ledger)
    assert experiments
    store = tmp_path / "s.db"
    append_verdicts(
        [
            {
                "experiment": experiments[0].name,
                "date": "2026-12-16",
                "metric": experiments[0].metric,
                "verdict": "failed",
                "evidence": f"{PER_SESSIONS}=96.6%, 56.6pt from below 40.0% threshold",
                "versions": f"{PER_SESSIONS}=1",
            }
        ],
        store,
        run_at="2026-12-20T00:00:00Z",
    )
    page = render_experiments_region(experiments, store)
    assert "96.6 per 100 sessions" in page
    assert not re.search(r"96\.6%", page)


def test_relabel_leaves_a_true_percent_alone() -> None:
    text = "execution-sessions-with-skills=70.0%, within 10.0pt of above 80.0% threshold"
    assert relabel_units(text) == text


def test_the_evidence_table_labels_a_short_window_and_its_unit() -> None:
    row = LedgerRow(
        line="",
        date="2026-12-16",
        change="read before guessing",
        area="rules",
        metric=f"ratio:{PER_SESSIONS} below 40%",
        status="hypothesis",
    )
    entry = loop_evidence.collect(row, "verified", ONE_DAY, date(2026, 12, 26))
    page = loop_evidence.render_table([entry], set(), today=date(2026, 12, 26))
    line = next(x for x in page.splitlines() if x.startswith("| 2026-12-16"))
    assert "100 per 100 sessions (36 sessions, 1 day from 2026-12-25)" in line
    assert "100%" not in line

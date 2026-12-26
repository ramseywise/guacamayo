"""The evidence recorded beside a graduated row: before, after, comparison, rechecks (#194)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from telemetry import graduation, loop_evidence
from telemetry.signal_types import SignalSources

START = date(2026, 12, 10)
TODAY = date(2026, 12, 20)
METRIC = "count-drop:bash-antipatterns-mean below 20"
HEADER = "| Date | Change | Area | Metric | Status |\n|---|---|---|---|---|\n"


def _row(status: str = "hypothesis; scope: kiez", metric: str = METRIC) -> graduation.LedgerRow:
    line = f"| {START.isoformat()} | Shell rule in kiez | friction | `{metric}` | {status} |"
    (row,) = graduation.active_rows(HEADER + line + "\n")
    return row


def _session(day: date, value: float, project: str = "kiez") -> dict[str, Any]:
    return {"date": day.isoformat(), "project": project, "bash_antipatterns": value}


def _sources(others_after: float = 30) -> SignalSources:
    """kiez drops from 40 to 10 at the change; guacamayo stays at 30; one unknown session."""
    sessions = []
    for offset in range(-29, 11):
        day = START + timedelta(days=offset)
        sessions.append(_session(day, 10 if day > START else 40, "/Users/x/workspace/kiez"))
        sessions.append(_session(day, others_after if day > START else 30, "guacamayo"))
    sessions.append(_session(TODAY, 500, "unknown"))
    return SignalSources(sessions=sessions)


def test_scope_is_read_from_the_status_cell() -> None:
    assert loop_evidence.scope_of(_row("hypothesis; scope: kiez, Atlas; due 2027-01-01")) == [
        "kiez",
        "atlas",
    ]
    assert loop_evidence.scope_of(_row("hypothesis; due 2027-01-01")) == []


def test_before_and_after_cover_windows_of_the_same_length() -> None:
    entry = loop_evidence.collect(_row(), "verified", _sources(), TODAY)
    (sig,) = entry["signals"]

    assert (sig["after"]["from"], sig["after"]["to"]) == ("2026-12-10", "2026-12-20")
    assert (sig["before"]["from"], sig["before"]["to"]) == ("2026-11-30", "2026-12-10")
    # 10 days of kiez at 10 and guacamayo at 30, and the unknown session at 500.
    assert sig["after"]["sessions"] == 21
    assert sig["before"]["value"] == 35.0
    assert sig["before"]["sessions"] == 20
    assert (sig["version"], sig["rebuildable"], sig["is_percent"]) == (2, True, False)
    assert entry["verdict"] == "verified"
    assert entry["graduated_on"] == "2026-12-20"


def test_the_trend_is_three_windows_before_the_change_oldest_first() -> None:
    (sig,) = loop_evidence.collect(_row(), "verified", _sources(), TODAY)["signals"]

    assert [r["to"] for r in sig["trend"]] == ["2026-11-20", "2026-11-30", "2026-12-10"]
    assert sig["trend"][-1] == sig["before"]
    assert [r["value"] for r in sig["trend"]] == [35.0, 35.0, 35.0]


def test_the_comparison_group_is_the_repos_the_change_did_not_reach() -> None:
    (sig,) = loop_evidence.collect(_row(), "verified", _sources(), TODAY)["signals"]

    # guacamayo only: kiez is in scope, and the unknown-repo session is in neither group.
    assert sig["comparison"]["value"] == 30.0
    assert sig["comparison"]["sessions"] == 10
    assert "reason" not in sig["comparison"]


def test_a_row_with_no_scope_states_why_it_has_no_comparison() -> None:
    (sig,) = loop_evidence.collect(_row("hypothesis"), "verified", _sources(), TODAY)["signals"]

    assert sig["comparison"]["value"] is None
    assert sig["comparison"]["reason"] == loop_evidence.NO_GROUP_NO_SCOPE


def test_a_scoped_row_with_no_other_repo_says_the_group_is_empty() -> None:
    only_kiez = SignalSources(sessions=[_session(TODAY, 10)])
    (sig,) = loop_evidence.collect(_row(), "verified", only_kiez, TODAY)["signals"]

    assert sig["comparison"]["value"] is None
    assert "no data" in sig["comparison"]["reason"]


def test_a_log_signal_has_no_comparison_even_with_a_scope() -> None:
    row = _row(metric="count-drop:non-event-action-rows-per-day below 3")
    (sig,) = loop_evidence.collect(row, "verified", _sources(), TODAY)["signals"]

    assert sig["comparison"]["reason"] == loop_evidence.NO_GROUP_LOG


def test_the_net_change_is_the_scoped_change_minus_the_change_elsewhere() -> None:
    (sig,) = loop_evidence.collect(_row(), "verified", _sources(), TODAY)["signals"]
    diff = sig["difference"]

    # kiez alone: 40 before, 10 after. guacamayo alone: 30 and 30. (10 - 40) - (30 - 30).
    assert (diff["scope"]["before"]["value"], diff["scope"]["after"]["value"]) == (40.0, 10.0)
    assert (diff["others"]["before"]["value"], diff["others"]["after"]["value"]) == (30.0, 30.0)
    assert [diff[g][w]["sessions"] for g in ("scope", "others") for w in ("before", "after")] == [
        10,
        10,
        10,
        10,
    ]
    assert diff["value"] == -30.0
    assert diff["scope"]["before"]["to"] == diff["scope"]["after"]["from"] == "2026-12-10"


def test_a_fall_shared_by_the_other_repos_is_taken_out_of_the_net_change() -> None:
    # guacamayo also falls, 30 to 18, with no change applied: (10 - 40) - (18 - 30) = -18.
    (sig,) = loop_evidence.collect(_row(), "verified", _sources(18), TODAY)["signals"]

    assert sig["difference"]["value"] == -18.0
    # The all-repo readings the verdict scored are untouched by the split.
    assert sig["before"]["value"] == 35.0


def test_a_row_with_no_comparison_group_has_no_net_change() -> None:
    (sig,) = loop_evidence.collect(_row("hypothesis"), "verified", _sources(), TODAY)["signals"]

    assert sig["difference"] == {"value": None, "reason": loop_evidence.NO_GROUP_NO_SCOPE}


def test_a_group_with_no_data_before_the_change_has_no_net_change() -> None:
    sessions = [
        s for s in _sources().sessions if s["project"] != "guacamayo" or s["date"] > "2026-12-10"
    ]
    (sig,) = loop_evidence.collect(_row(), "verified", SignalSources(sessions=sessions), TODAY)[
        "signals"
    ]

    assert sig["comparison"]["value"] == 30.0
    assert sig["difference"]["value"] is None
    assert sig["difference"]["reason"] == loop_evidence.NO_DIFFERENCE_DATA
    assert sig["difference"]["others"]["before"]["sessions"] == 0


def test_a_count_signal_has_no_net_change() -> None:
    # A count over two repos and a count over five differ by size before any change does.
    row = _row(metric="count-drop:file-not-found-errors below 5")
    (sig,) = loop_evidence.collect(row, "verified", _sources(), TODAY)["signals"]

    assert "reason" not in sig["comparison"] or "no data" in sig["comparison"]["reason"]
    assert sig["difference"] == {"value": None, "reason": loop_evidence.NO_DIFFERENCE_COUNT}


def test_an_unregistered_signal_leaves_no_reading() -> None:
    entry = loop_evidence.collect(
        _row(metric="absence:no-such-signal"), "failed", _sources(), TODAY
    )
    assert entry["signals"] == []


def test_record_replaces_an_earlier_record_of_the_same_row(tmp_path: Path) -> None:
    path = tmp_path / "telemetry" / loop_evidence.EVIDENCE_FILE
    entry = loop_evidence.collect(_row(), "verified", _sources(), TODAY)
    loop_evidence.record(path, entry)
    loop_evidence.record(path, {**entry, "verdict": "failed"})

    (stored,) = loop_evidence.load(path)
    assert stored["verdict"] == "failed"
    assert loop_evidence.load(tmp_path / "absent.json") == []


# --- Rechecks ----------------------------------------------------------------------------


def _recorded(tmp_path: Path) -> Path:
    path = tmp_path / loop_evidence.EVIDENCE_FILE
    loop_evidence.record(path, loop_evidence.collect(_row(), "verified", _sources(), TODAY))
    return path


def _later(weeks: int, value: float) -> tuple[SignalSources, date]:
    day = TODAY + timedelta(weeks=weeks)
    sources = _sources()
    sources.sessions.append(_session(day, value))
    return sources, day


def test_no_recheck_is_due_before_four_weeks(tmp_path: Path) -> None:
    path = _recorded(tmp_path)
    sources, day = _later(3, 10)

    assert loop_evidence.run_rechecks(path, sources, day) == []
    assert loop_evidence.load(path)[0]["rechecks"] == {}


def test_a_recheck_is_stored_beside_the_original_verdict(tmp_path: Path) -> None:
    path = _recorded(tmp_path)
    sources, day = _later(4, 90)

    ((entry, weeks),) = loop_evidence.run_rechecks(path, sources, day)
    (stored,) = loop_evidence.load(path)

    assert weeks == 4
    assert entry["verdict"] == stored["verdict"] == "verified"
    check = stored["rechecks"]["4"]
    assert check["on"] == day.isoformat()
    assert check["verdict"] in ("confirmed", "trending", "failed", "inconclusive")
    assert check["versions"] == "bash-antipatterns-mean=2"
    # The reading beside it covers only the time since graduation: the one session at 90.
    (reading,) = check["readings"]
    assert (reading["value"], reading["sessions"]) == (90.0, 1)
    # A stored recheck is not run again.
    assert loop_evidence.run_rechecks(path, sources, day) == []


def test_the_eight_week_recheck_is_added_to_the_four_week_one(tmp_path: Path) -> None:
    path = _recorded(tmp_path)
    loop_evidence.run_rechecks(path, *_later(4, 10))
    ((_, weeks),) = loop_evidence.run_rechecks(path, *_later(8, 10))

    assert weeks == 8
    assert sorted(loop_evidence.load(path)[0]["rechecks"]) == ["4", "8"]


def test_a_recheck_that_was_not_run_in_time_is_stored_as_missed(tmp_path: Path) -> None:
    path = _recorded(tmp_path)
    loop_evidence.run_rechecks(path, *_later(9, 10))

    rechecks = loop_evidence.load(path)[0]["rechecks"]
    assert rechecks["4"]["missed"] is True
    assert "verdict" not in rechecks["4"]
    assert "verdict" in rechecks["8"]


# --- The published table -----------------------------------------------------------------


def test_the_page_with_no_rows_says_the_claim_is_untested() -> None:
    page = loop_evidence.render_table([], set(), today=TODAY)

    assert "No row has graduated yet" in page
    assert "## Graduated rows" not in page
    assert "## What this table cannot show" in page
    assert "One developer" in page


def test_the_table_shows_every_reading_with_its_session_count(tmp_path: Path) -> None:
    path = _recorded(tmp_path)
    loop_evidence.run_rechecks(path, *_later(4, 90))
    page = loop_evidence.render_table(loop_evidence.load(path), set(), today=TODAY)
    (line,) = [ln for ln in page.splitlines() if ln.startswith("| 2026-12-10")]

    assert "Shell rule in kiez" in line
    assert "verified on 2026-12-20" in line
    assert "35 (20 sessions)" in line  # before
    assert "(21 sessions)" in line  # after
    assert "30 (10 sessions) in other repos" in line
    assert (
        "**-30**: scoped repos -30 (10 then 10 sessions), other repos +0 (10 then 10 sessions)"
        in line
    )
    assert line.count("|") == page.splitlines()[page.splitlines().index(line) - 1].count("|")
    assert "35 → 35 → 35 (20, 20, 20 sessions)" in line
    assert "90 (1 sessions, 1 day from 2027-01-17) after graduation" in line
    assert "due 2027-02-14" in line  # the 8-week recheck
    assert "1 graduated rows: 1 verified" in page
    assert "Fewer than 5 rows" in page


def test_the_net_change_cell_states_why_it_is_empty_and_marks_percentage_points() -> None:
    assert "recorded before this column existed" in loop_evidence._net_change({}, "")
    none = {"difference": {"value": None, "reason": loop_evidence.NO_DIFFERENCE_COUNT}}
    assert loop_evidence._net_change(none, "").startswith("None: the signal is a count")

    def reading(value: float, sessions: int) -> dict[str, Any]:
        return {"value": value, "sessions": sessions}

    sig = {
        "difference": {
            "value": -7.5,
            "scope": {"before": reading(20, 12), "after": reading(10, 9)},
            "others": {"before": reading(20, 40), "after": reading(17.5, 44)},
        }
    }
    assert loop_evidence._net_change(sig, "%") == (
        "**-7.5 points**: scoped repos -10 points (12 then 9 sessions), "
        "other repos -2.5 points (40 then 44 sessions)"
    )


def test_a_trend_already_moving_toward_the_target_is_flagged() -> None:
    sig = {
        "comparator": "below",
        "trend": [{"value": v, "sessions": 5} for v in (60, 50, 40)],
    }
    assert "Already moving toward the target" in loop_evidence._trend(sig, False)
    sig["trend"].reverse()
    assert "Already moving" not in loop_evidence._trend(sig, False)


def test_a_row_naming_a_private_repo_is_withheld() -> None:
    entry = loop_evidence.collect(_row(), "verified", _sources(), TODAY)
    page = loop_evidence.render_table([entry], {"kiez"}, today=TODAY)

    assert "kiez" not in page.split("## What this table cannot show")[0]
    assert "withheld" in page


def test_a_recheck_on_a_changed_calculation_says_it_is_not_comparable(tmp_path: Path) -> None:
    path = _recorded(tmp_path)
    loop_evidence.run_rechecks(path, *_later(4, 10))
    (entry,) = loop_evidence.load(path)
    entry["signals"][0]["version"] = 7

    page = loop_evidence.render_table([entry], set(), today=TODAY)
    assert "Calculation changed since graduation" in page


def test_rows_graduated_without_evidence_are_counted() -> None:
    entry = loop_evidence.collect(_row(), "verified", _sources(), TODAY)
    actions = [
        {
            "action": graduation.ACTION,
            "outcome": "acted",
            "target": {"date": "2026-12-10", "metric": METRIC},
        },
        {
            "action": graduation.ACTION,
            "outcome": "acted",
            "target": {"date": "2026-11-01", "metric": "m"},
        },
        {"action": "spawn_retro", "outcome": "acted", "target": {}},
    ]
    assert loop_evidence.graduated_without_evidence([entry], actions) == 1
    page = loop_evidence.render_table([entry], set(), today=TODAY, unrecorded=1)
    assert "1 rows graduated before this record existed" in page


def test_the_preview_does_not_call_active_rows_graduated() -> None:
    entry = loop_evidence.collect(_row(), "active, not graduated", _sources(), TODAY)
    page = loop_evidence.render_table([entry], set(), today=TODAY, preview=True)

    assert "Preview: 1 active rows, none graduated" in page
    assert "## Graduated rows" not in page


# --- The commands ------------------------------------------------------------------------


def _cli(monkeypatch: Any, *argv: str) -> None:
    from telemetry import __main__ as cli

    monkeypatch.setattr("sys.argv", ["telemetry", *argv])
    cli.main()


def test_graduate_records_evidence_and_the_page_is_written_from_it(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    from datetime import datetime

    from telemetry.factstore import FACT_COLUMNS, append_verdicts, upsert

    today = datetime.now().astimezone().date()
    start = today - timedelta(days=6)
    ledger = tmp_path / "tooling-ledger.md"
    ledger.write_text(
        HEADER + f"| {start.isoformat()} | Shell rule | friction | `{METRIC}` | hypothesis |\n"
    )
    store = tmp_path / "facts.db"
    # Twelve sessions after the streak's first run, for its second window.
    blank = {name: typ() for name, typ in FACT_COLUMNS.items()}
    upsert(
        [
            blank | _session(today, 12) | {"session_id": str(i), "cost_units": 1.0}
            for i in range(12)
        ],
        store,
    )
    for back in (4, 2, 0):
        append_verdicts(
            [
                {
                    "experiment": "Shell rule",
                    "date": start.isoformat(),
                    "metric": METRIC,
                    "verdict": "confirmed",
                    "evidence": "bash-antipatterns-mean=12.0, below 20",
                    "versions": "bash-antipatterns-mean=1",
                }
            ],
            store,
            run_at=f"{(today - timedelta(days=back)).isoformat()}T08:00:00+00:00",
        )
    paths = [
        "--ledger-log", str(tmp_path / "tooling-ledger-log.md"),
        "--actions-log", str(tmp_path / "telemetry" / "actions.jsonl"),
        "--store", str(store),
        "--workspace", str(tmp_path),
        "--evidence", str(tmp_path / "telemetry" / "evidence.json"),
    ]  # fmt: skip

    _cli(monkeypatch, "--graduate", "--ledger", str(ledger), *paths)

    assert "evidence recorded for 1 rows" in capsys.readouterr().out
    (entry,) = loop_evidence.load(tmp_path / "telemetry" / "evidence.json")
    assert (entry["verdict"], entry["metric"]) == ("verified", METRIC)
    assert entry["signals"][0]["signal"] == "bash-antipatterns-mean"

    out = tmp_path / "loop-evidence.md"
    _cli(
        monkeypatch,
        "--loop-evidence",
        "--evidence", str(tmp_path / "telemetry" / "evidence.json"),
        "--actions-log", str(tmp_path / "telemetry" / "actions.jsonl"),
        "--out", str(out),
    )  # fmt: skip
    page = out.read_text()
    assert "1 graduated rows: 1 verified" in page
    assert "graduated before this record existed" not in page

    _cli(
        monkeypatch,
        "--recheck", "--record",
        "--evidence", str(tmp_path / "telemetry" / "evidence.json"),
        "--store", str(store),
    )  # fmt: skip
    assert "Recheck: none due (1 graduated rows with evidence)" in capsys.readouterr().out

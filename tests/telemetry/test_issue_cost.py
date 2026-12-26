"""Sessions, PRs and issues joined into cost per closed issue (#207).

The store does not hold `branch`, `closes` or the timestamps yet, so every case here is a
fixture. `test_a_store_without_the_new_columns_reads_no_data` is today's store.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from telemetry import factstore, gitstore, signals
from telemetry import issue_cost as ic
from telemetry.loop_evidence import _reading
from telemetry.signal_types import SignalSources
from telemetry.verdicts import score_metric

SIGNALS = [
    "cost-per-closed-issue",
    "issue-open-to-close-hours-p50",
    "closed-issues-with-follow-up-pr-14d-pct",
    "human-merged-prs-with-closing-link-pct",
]


def _session(branch: str | None, cost: float, day: str = "2026-11-02", **kw: Any) -> dict[str, Any]:
    return {
        "session_id": f"s-{branch}-{cost}-{day}",
        "project": "/Users/x/workspace/atlas",
        "date": day,
        "branch": branch,
        "cost_units": cost,
        **kw,
    }


def _pr(number: int, head: str, closes: list[str] | None, **kw: Any) -> dict[str, Any]:
    return {
        "repo": "atlas",
        "number": number,
        "state": "MERGED",
        "merged": 1,
        "is_bot": 0,
        "created_date": "2026-11-01",
        "closed_date": "2026-11-03",
        "head_ref": head,
        "title": "",
        "body": "",
        "closes": None if closes is None else json.dumps(closes),
        **kw,
    }


def _issue(number: int, **kw: Any) -> dict[str, Any]:
    return {
        "repo": "atlas",
        "number": number,
        "state": "CLOSED",
        "created_date": "2026-11-01",
        "closed_date": "2026-11-03",
        "created_at": "2026-11-01T08:00:00Z",
        "closed_at": "2026-11-03T08:00:00Z",
        **kw,
    }


def _one(src: SignalSources) -> ic.IssueCost:
    (row,) = ic.build(src)
    return row


# --- the join ---------------------------------------------------------------


def test_sessions_on_the_branch_add_up() -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 100), _session("feat/a", 50), _session("other", 999)],
        prs=[_pr(7, "feat/a", ["atlas#1"])],
        issues=[_issue(1)],
    )
    row = _one(src)
    assert (row.cost_units, row.sessions, row.prs, row.unjoined) == (150, 2, (7,), None)
    assert row.hours_open == 48


def test_a_pr_that_closes_two_issues_splits_its_cost() -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 100)],
        prs=[_pr(7, "feat/a", ["atlas#1", "atlas#2"])],
        issues=[_issue(1), _issue(2)],
    )
    assert [i.cost_units for i in ic.build(src)] == [50, 50]


def test_the_same_branch_name_in_another_repo_is_not_joined() -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 100, project="/Users/x/workspace/galactus")],
        prs=[_pr(7, "feat/a", ["atlas#1"]), _pr(8, "feat/a", [], repo="galactus")],
        issues=[_issue(1)],
    )
    assert _one(src).cost_units is None


def test_a_reused_branch_goes_to_the_pr_open_that_day() -> None:
    second = _pr(9, "fix", ["atlas#2"], created_date="2026-11-08", closed_date="2026-11-10")
    src = SignalSources(
        sessions=[_session("fix", 10), _session("fix", 70, "2026-11-09")],
        prs=[second, _pr(7, "fix", ["atlas#1"])],
        issues=[_issue(1), _issue(2)],
    )
    assert [i.cost_units for i in ic.build(src)] == [10, 70]


def test_work_after_the_last_pr_closed_belongs_to_no_issue() -> None:
    src = SignalSources(
        sessions=[_session("fix", 10, "2026-12-20")],
        prs=[_pr(7, "fix", ["atlas#1"])],
        issues=[_issue(1)],
    )
    assert _one(src).unjoined == ic.NO_SESSION


def test_a_session_with_no_folder_uses_the_repo_it_touched_most() -> None:
    session = _session("feat/a", 5, project="", session_repos='{"galactus": 1, "atlas": 9}')
    src = SignalSources([session], prs=[_pr(7, "feat/a", ["atlas#1"])], issues=[_issue(1)])
    assert _one(src).cost_units == 5


# --- unjoined is never zero -------------------------------------------------


@pytest.mark.parametrize(
    ("sessions", "prs", "reason"),
    [
        ([_session("feat/a", 5)], [_pr(7, "feat/a", None)], ic.NOT_CAPTURED),
        ([_session("feat/a", 5)], [_pr(7, "feat/a", [])], ic.NO_PR),
        ([_session(None, 5)], [_pr(7, "feat/a", ["atlas#1"])], ic.NO_BRANCH),
        ([_session("main", 5)], [_pr(7, "feat/a", ["atlas#1"])], ic.NO_SESSION),
        (
            [_session("feat/a", 5)],
            [{**_pr(7, "feat/a", None), "closes": "not json"}],
            ic.NOT_CAPTURED,
        ),
    ],
)
def test_an_unjoined_issue_says_why(sessions: list[Any], prs: list[Any], reason: str) -> None:
    src = SignalSources(sessions=sessions, prs=prs, issues=[_issue(1)])
    row = _one(src)
    assert (row.cost_units, row.unjoined) == (None, reason)
    assert signals.resolve("cost-per-closed-issue", src) is None


def test_an_unjoined_issue_does_not_lower_the_average() -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 100)],
        prs=[_pr(7, "feat/a", ["atlas#1"])],
        issues=[_issue(1), _issue(2), _issue(3, state="OPEN")],
    )
    assert signals.resolve("cost-per-closed-issue", src) == 100
    assert ic.issue_coverage(src).startswith("covers 1 of 2 closed issues, 1 could not be joined")


def test_day_only_dates_give_no_hours() -> None:
    src = SignalSources(issues=[_issue(1, created_at=None, closed_at=None)])
    assert signals.resolve("issue-open-to-close-hours-p50", src) is None
    assert "covers 0 of 1 closed issues" in ic.hours_coverage(src)


# --- follow-up PRs ----------------------------------------------------------


def _followed(later: dict[str, Any], latest: str = "2026-12-01") -> bool | None:
    return _one(
        SignalSources(
            sessions=[_session("x", 1, latest)],
            prs=[_pr(7, "feat/a", ["atlas#1"]), later],
            issues=[_issue(1)],
        )
    ).followed_up


@pytest.mark.parametrize(
    ("later", "expected"),
    [
        ({"closes": '["atlas#1"]'}, True),
        ({"body": "Follow-up to #1"}, True),
        ({"body": "Reverts someone/atlas#7"}, True),
        ({"title": "Fix regression from #7"}, True),
        ({"body": "Part of #1"}, False),
        ({"body": "Reverts #12"}, False),
        ({"body": "Follow-up to #1", "is_bot": 1}, False),
        ({"body": "Follow-up to #1", "repo": "galactus"}, False),
        ({"body": "Follow-up to #1", "created_date": "2026-11-03"}, False),
        ({"body": "Follow-up to #1", "created_date": "2026-11-17"}, True),
        ({"body": "Follow-up to #1", "created_date": "2026-11-18"}, False),
    ],
)
def test_what_counts_as_a_follow_up(later: dict[str, Any], expected: bool) -> None:
    fields = {"created_date": "2026-11-05", "closed_date": "2026-11-20", **later}
    assert _followed({**_pr(9, "fix/a", []), **fields}) is expected


def test_an_issue_closed_under_14_days_ago_is_not_judged() -> None:
    later = _pr(9, "fix/a", [], created_date="2026-11-05", closed_date="2026-11-06")
    assert _followed(later, latest="2026-11-16") is None
    assert _followed(later, latest="2026-11-17") is False


def test_a_window_that_ends_early_does_not_judge() -> None:
    """The follow-up PR is outside the window, so the issue is unknown, not clean."""
    src = SignalSources(
        sessions=[_session("x", 1, "2026-12-01")],
        prs=[
            _pr(7, "feat/a", ["atlas#1"], closed_date="2026-11-30"),
            _pr(9, "fix/a", [], created_date="2026-12-01", body="Follow-up to #1"),
        ],
        issues=[_issue(1, closed_date="2026-11-30")],
    )
    assert _one(src.since("2026-10-01", "2026-11-05")).followed_up is None


# --- closing links ----------------------------------------------------------


def test_closing_link_rate_leaves_out_bots_and_uncaptured_prs() -> None:
    src = SignalSources(
        prs=[
            _pr(1, "a", ["atlas#1"]),
            _pr(2, "b", []),
            _pr(3, "c", None),
            _pr(4, "d", [], is_bot=1),
            _pr(5, "e", ["atlas#1"], merged=0),
        ]
    )
    assert signals.resolve("human-merged-prs-with-closing-link-pct", src) == 50
    assert ic.closing_link_coverage(src).startswith("covers 2 of 3 human-merged PRs, 1 with no")


def test_new_store_columns_reach_the_view(tmp_path: Path) -> None:
    """The readers select every column, so capture needs no change here."""
    store = tmp_path / "store.db"
    rows = {
        "sessions": _session("feat/a", 100),
        "pull_requests": _pr(7, "feat/a", ["atlas#1"]),
        "issues": _issue(1),
    }
    factstore._connect(store).close()
    gitstore._connect(store).close()
    with closing(sqlite3.connect(store)) as conn:
        for table, row in rows.items():
            have = {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}
            for column in row.keys() - have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
            marks = ", ".join("?" * len(row))
            conn.execute(
                f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})", list(row.values())
            )
        conn.commit()
    src = SignalSources(
        sessions=factstore.read_all(store),
        prs=gitstore.read_prs(store),
        issues=gitstore.read_issues(store),
    )
    row = _one(src)
    assert (row.cost_units, row.hours_open) == (100, 48)


# --- readings ---------------------------------------------------------------


@pytest.mark.parametrize("name", SIGNALS)
def test_a_store_without_the_new_columns_reads_no_data(name: str) -> None:
    session, pr, issue = _session("a", 1), _pr(7, "a", None), _issue(1)
    del session["branch"], pr["closes"], issue["created_at"], issue["closed_at"]
    src = SignalSources(sessions=[session], prs=[pr], issues=[issue])
    assert signals.resolve(name, src) is None
    assert signals.resolve(name, SignalSources()) is None
    assert "covers 0 of 1" in signals.coverage_of(name, src)


@pytest.mark.parametrize("name", SIGNALS)
def test_every_verdict_states_its_coverage(name: str) -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 100, "2026-11-02", session_id=str(n)) for n in range(12)],
        prs=[_pr(7, "feat/a", ["atlas#1"], created_date="2026-11-02")],
        issues=[_issue(1, created_date="2026-11-02")],
    )
    for since in (None, "2026-11-01"):
        evidence = score_metric(f"ratio:{name} below 10", src, since=since).evidence
        assert "covers " in evidence, evidence
    assert "covers " in _reading(name, src, "2026-11-01", "2026-12-01")["coverage"]


# --- findings per PR --------------------------------------------------------


def _finding(source: str, **kw: Any) -> dict[str, Any]:
    return {"repo": "atlas", "source": source, "session_id": "", "issue": "", **kw}


def test_findings_join_by_session_or_issue() -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 1, session_id="s1")],
        prs=[_pr(7, "feat/a", ["atlas#1"]), _pr(8, "feat/b", ["atlas#2"])],
        findings=[
            _finding("safety", issue="ATL-2"),
            _finding("safety", session_id="s1"),
            _finding("intent", issue="ATL-1"),
            _finding("intent"),
            _finding("intent", issue="fleet"),
            _finding("intent", issue="ATL-99"),
            _finding("safety", session_id="s1", repo="galactus"),
        ],
    )
    found = ic.findings_per_pr(src)
    assert found.findings == {("atlas", "safety"): 2, ("atlas", "intent"): 1}
    assert found.prs == {"atlas": 2}
    assert found.unjoined == {"atlas": 3, "galactus": 1}


def test_a_finding_whose_issue_two_prs_close_is_not_guessed() -> None:
    src = SignalSources(
        prs=[_pr(7, "a", ["atlas#1"]), _pr(8, "b", ["atlas#1"])],
        findings=[_finding("safety", issue="ATL-1")],
    )
    assert ic.findings_per_pr(src).unjoined == {"atlas": 1}


# --- the report -------------------------------------------------------------


def test_a_private_or_unlisted_repo_is_counted_and_not_named() -> None:
    src = SignalSources(
        sessions=[_session("feat/a", 100, project="/w/secretrepo", session_id="s1")],
        prs=[_pr(7, "feat/a", ["secretrepo#1"], repo="secretrepo")],
        issues=[_issue(1, repo="secretrepo"), _issue(2, repo="oldthing"), _issue(3)],
        findings=[_finding("safety", repo="secretrepo", session_id="s1")],
    )
    page = ic.render(src, {"secretrepo": "private repo", "atlas": "atlas"})
    assert "secretrepo" not in page and "oldthing" not in page
    assert "| private repo | 1 | 1 | 100.0 | 48.0 | none |" in page
    assert "| private repo | safety | 1 | 1 | 1.00 |" in page
    assert f"| {ic.UNLISTED} | 1 | 0 | no data |" in page
    assert "covers 1 of 3 closed issues, 2 could not be joined" in page

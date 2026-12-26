"""The columns the cost-per-issue join reads, from collection to the store (#207)."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from telemetry import factstore, gitstore, issue_cost, loop, readiness
from telemetry.ingest import from_jsonl
from telemetry.signal_types import SignalSources
from tests.telemetry.jsonl_helpers import _assistant, _user, _write_jsonl

URL = "https://github.com/someone/{}/issues/{}"


def _gh_prints(monkeypatch: pytest.MonkeyPatch, payload: Any, code: int = 0) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(args: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, code, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def _transcript(projects: Path, name: str, branches: list[str | None]) -> None:
    records: list[dict[str, Any]] = [{**_user("2026-12-20T10:00:00Z"), "gitBranch": "main"}]
    for i, branch in enumerate(branches):
        turn = _assistant(f"2026-12-20T10:0{i + 1}:00Z")
        records.append(turn if branch is None else {**turn, "gitBranch": branch})
    _write_jsonl(projects / "atlas" / f"{name}.jsonl", records)


# --- sessions.branch --------------------------------------------------------


@pytest.mark.parametrize(
    ("branches", "expected"),
    [
        (["feat/a", "feat/a"], "feat/a"),
        (["main", "feat/a", "feat/a"], "feat/a"),
        (["main", "main", "feat/a"], "main"),
        ([None, ""], None),
    ],
)
def test_a_session_is_stored_on_the_branch_with_the_most_turns(
    tmp_path: Path, branches: list[str | None], expected: str | None
) -> None:
    _transcript(tmp_path / "projects", "s1", branches)
    store = tmp_path / "store.db"
    factstore.upsert(from_jsonl(tmp_path / "projects"), store)
    (row,) = factstore.read_all(store)
    assert row["branch"] == expected


def test_a_second_write_keeps_a_column_another_writer_owns(tmp_path: Path) -> None:
    _transcript(tmp_path / "projects", "s1", ["feat/a"])
    store = tmp_path / "store.db"
    rows = from_jsonl(tmp_path / "projects")
    factstore.upsert(rows, store)
    with closing(sqlite3.connect(store)) as conn:
        conn.execute("ALTER TABLE sessions ADD COLUMN theirs TEXT")
        conn.execute("UPDATE sessions SET theirs = 'kept'")
        conn.commit()
    factstore.upsert([{**rows[0], "output_tokens": 999}], store)
    (row,) = factstore.read_all(store)
    assert (row["theirs"], row["output_tokens"], row["branch"]) == ("kept", 999, "feat/a")


# --- pull_requests.closes ---------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "stored", "read"),
    [
        (
            {
                "closingIssuesReferences": [
                    {"number": 1, "url": URL.format("atlas", 1)},
                    {"number": 9, "url": URL.format("other.repo", 9)},
                ]
            },
            '["atlas#1", "other.repo#9"]',
            [("atlas", 1), ("other.repo", 9)],
        ),
        ({"closingIssuesReferences": []}, "[]", []),
        ({}, None, None),
    ],
)
def test_closing_references_are_stored_as_the_join_reads_them(
    monkeypatch: pytest.MonkeyPatch,
    fields: dict[str, Any],
    stored: str | None,
    read: list[tuple[str, int]] | None,
) -> None:
    calls = _gh_prints(monkeypatch, [{"number": 7, "state": "MERGED", **fields}])
    (row,) = gitstore.collect_prs("atlas", owner="someone")
    assert row["closes"] == stored
    assert issue_cost.closes(row) == read
    assert "closingIssuesReferences" in calls[0][-1]


# --- issues -----------------------------------------------------------------


def test_an_issue_is_stored_with_its_body_times_and_parent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    child = {
        "number": 2,
        "state": "CLOSED",
        "createdAt": "2026-12-20T10:00:00Z",
        "closedAt": "2026-12-20T13:00:00Z",
        "body": "### Files\n\nsrc/a.py",
        "parent": {"number": 1, "url": URL.format("atlas", 1)},
    }
    calls = _gh_prints(
        monkeypatch, [child, {"number": 1, "state": "OPEN", "body": "", "parent": None}]
    )
    store = tmp_path / "store.db"
    gitstore.upsert_issues(loop.collect_issues("atlas", owner="someone"), store)
    by_number = {i["number"]: i for i in gitstore.read_issues(store)}
    assert by_number[2]["body"] == child["body"]
    assert (by_number[2]["created_at"], by_number[2]["closed_at"]) == (
        child["createdAt"],
        child["closedAt"],
    )
    assert by_number[2]["parent"] == "atlas#1"
    assert by_number[1]["parent"] == "", "no parent is not the same as not captured"
    assert by_number[1]["closed_at"] is None
    assert {"body", "parent"} <= set(calls[0][-1].split(","))


def test_a_failed_call_leaves_the_rows_already_stored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = tmp_path / "store.db"
    gitstore.upsert_issues([{"repo": "atlas", "number": 1, "body": "text"}], store)
    _gh_prints(monkeypatch, [], code=1)
    assert loop.collect_issues("atlas", owner="someone") == []
    assert gitstore.collect_prs("atlas", owner="someone") == []
    gitstore.upsert_issues([], store)
    assert gitstore.read_issues(store)[0]["body"] == "text"


def test_an_older_store_gains_the_columns_and_keeps_its_rows(tmp_path: Path) -> None:
    store = tmp_path / "old.db"
    with closing(sqlite3.connect(store)) as conn:
        conn.execute("CREATE TABLE issues (repo TEXT, number INTEGER, PRIMARY KEY (repo, number))")
        conn.execute(
            "CREATE TABLE pull_requests (repo TEXT, number INTEGER, PRIMARY KEY (repo, number))"
        )
        conn.execute("INSERT INTO issues VALUES ('atlas', 1)")
        conn.execute("INSERT INTO pull_requests VALUES ('atlas', 7)")
        conn.commit()
    (issue,), (pr,) = gitstore.read_issues(store), gitstore.read_prs(store)
    assert set(issue) == set(gitstore.ISSUE_COLUMNS)
    assert set(pr) == set(gitstore.PR_COLUMNS)
    assert issue["body"] is None
    assert issue_cost.closes(pr) is None


# --- the whole path ---------------------------------------------------------


def test_collected_rows_join_a_session_to_the_issue_it_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = tmp_path / "store.db"
    projects = tmp_path / "projects"
    _transcript(projects, "s1", ["main", "feat/a", "feat/a"])
    rows = [{**r, "project": "/Users/x/workspace/atlas"} for r in from_jsonl(projects)]
    factstore.upsert(rows, store)

    times = {"createdAt": "2026-12-20T09:00:00Z", "closedAt": "2026-12-21T09:00:00Z"}
    pr = {"number": 7, "state": "MERGED", "headRefName": "feat/a", **times}
    pr["closingIssuesReferences"] = [{"number": 1, "url": URL.format("atlas", 1)}]
    _gh_prints(monkeypatch, [pr])
    gitstore.upsert_prs(gitstore.collect_prs("atlas", owner="someone"), store)
    _gh_prints(monkeypatch, [{"number": 1, "state": "CLOSED", "parent": None, **times}])
    gitstore.upsert_issues(loop.collect_issues("atlas", owner="someone"), store)

    (issue,) = issue_cost.build(
        SignalSources(
            sessions=factstore.read_all(store),
            prs=gitstore.read_prs(store),
            issues=gitstore.read_issues(store),
        )
    )
    assert (issue.unjoined, issue.prs, issue.sessions) == (None, (7,), 1)
    assert issue.cost_units == rows[0]["cost_units"]
    assert issue.hours_open == 24


# --- readiness falls back to the stored body --------------------------------


def test_readiness_reads_the_stored_body_only_when_github_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store.db"
    gitstore.upsert_issues([{"repo": "atlas", "number": 1, "body": ""}], store)
    monkeypatch.setattr(readiness, "load_owner", lambda: "someone")

    def unavailable(number: int, repo: str) -> str:
        raise RuntimeError("offline")

    monkeypatch.setattr(readiness, "fetch_body", unavailable)
    args = ["--store", str(store), "--repo"]
    assert readiness.main(["1", *args, "atlas"]) == 1
    captured = capsys.readouterr()
    assert "Files is empty" in captured.out
    assert "read from the store's last copy: offline" in captured.err
    # Not stored, another owner's repo, and no store: still "could not be read".
    assert readiness.main(["2", *args, "atlas"]) == 2
    assert readiness.main(["1", *args, "else/atlas"]) == 2
    assert readiness.main(["1", "--store", str(tmp_path / "none.db"), "--repo", "atlas"]) == 2
    assert not (tmp_path / "none.db").exists()

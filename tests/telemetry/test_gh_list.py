"""The one `gh ... list` helper behind the board and consistency fetchers."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from telemetry import board_cli as cli


def _gh_returns(
    monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int = 0
) -> list[list[str]]:
    """Stand in for `gh`; returns the list that collects each command line run."""
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr("subprocess.run", fake_run)
    return calls


def test_issue_rows_are_shaped_and_the_command_names_repo_state_and_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = [
        {"number": 7, "title": "T", "state": "open", "labels": [{"name": "b"}, {"name": "a"}]}
    ]
    calls = _gh_returns(monkeypatch, json.dumps(payload))

    rows = cli._fetch_issues_with_bodies("demo", owner="someone")

    assert rows == [
        {"repo": "demo", "number": 7, "title": "T", "state": "OPEN", "labels": "a,b", "body": ""}
    ]
    assert calls == [
        [
            "gh", "issue", "list", "-R", "someone/demo", "--state", "open",
            "--limit", "100", "--json", "number,title,state,labels,body",
        ]
    ]  # fmt: skip


def test_open_pr_and_board_pr_fetchers_ask_for_different_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = [{"number": 3, "title": "P", "state": "merged", "headRefName": "x", "mergedAt": "t"}]
    calls = _gh_returns(monkeypatch, json.dumps(payload))

    open_rows = cli._fetch_open_prs("demo")
    board_rows = cli._fetch_prs_for_board("demo")

    assert open_rows == [{"repo": "demo", "number": 3, "title": "P", "state": "MERGED", "body": ""}]
    assert board_rows == [
        {
            "repo": "demo",
            "number": 3,
            "title": "P",
            "state": "MERGED",
            "head_ref": "x",
            "body": "",
            "merged_at": "t",
        }
    ]
    assert [c[1] for c in calls] == ["pr", "pr"]
    assert [c[c.index("--state") + 1] for c in calls] == ["open", "all"]
    assert calls[1][-1] == "number,title,state,headRefName,body,mergedAt"


@pytest.mark.parametrize(
    ("stdout", "returncode"),
    [("", 0), ("[]", 1), ("not json", 0)],
    ids=["empty-output", "non-zero-exit", "not-json"],
)
def test_a_failed_call_gives_no_rows(
    monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int
) -> None:
    _gh_returns(monkeypatch, stdout, returncode)
    assert cli._gh_list("issue", "demo", "o", "open", "number") == []


def test_missing_gh_gives_no_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    assert cli._gh_list("issue", "demo", "o", "open", "number") == []


def test_a_result_at_the_limit_warns_and_a_shorter_one_does_not(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh_returns(monkeypatch, json.dumps([{"number": n} for n in range(3)]))

    assert len(cli._gh_list("pr", "demo", "o", "all", "number", limit=3)) == 3
    warned = capsys.readouterr()
    assert "gh pr list for o/demo returned 3 rows" in warned.err
    assert warned.out == ""

    assert len(cli._gh_list("pr", "demo", "o", "all", "number", limit=4)) == 3
    assert capsys.readouterr().err == ""


def test_a_failed_fetch_is_recorded_and_named_in_the_consistency_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """`gh` failing for one repo used to look like that repo having nothing open."""

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "someone/broken" in cmd or "ramseywise/broken" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 502")
        rows = [{"number": 1, "title": "T", "state": "open", "labels": [], "body": ""}]
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(rows), stderr="")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr("subprocess.run", fake_run)
    out = tmp_path / "consistency.json"
    monkeypatch.setattr(
        "sys.argv",
        ["telemetry", "--workspace", str(tmp_path), "--out", str(out), "--repos", "ok,broken"],
    )

    cli._run_consistency()

    report = json.loads(out.read_text())
    assert {row["repo"] for row in report["skipped_repos"]} == {"broken"}
    assert all("exit 1" in row["reason"] for row in report["skipped_repos"])


def test_a_clean_fetch_reports_no_skipped_repos(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    rows = [{"number": 1, "title": "T", "state": "open", "labels": [], "body": ""}]
    _gh_returns(monkeypatch, json.dumps(rows))
    out = tmp_path / "consistency.json"
    monkeypatch.setattr(
        "sys.argv", ["telemetry", "--workspace", str(tmp_path), "--out", str(out), "--repos", "ok"]
    )

    cli._run_consistency()

    assert json.loads(out.read_text())["skipped_repos"] == []

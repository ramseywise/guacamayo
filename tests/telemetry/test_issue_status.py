"""`telemetry --issue-status`: one status move writes the label and the board together."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from telemetry import issue_status

STATUS_FIELD = {
    "id": "FIELD",
    "options": [
        {"id": "opt-backlog", "name": "Backlog"},
        {"id": "opt-ready", "name": "Ready"},
        {"id": "opt-progress", "name": "In Progress"},
        {"id": "opt-review", "name": "In Review"},
        {"id": "opt-done", "name": "Done"},
    ],
}
PROJECT = {"id": "PROJ", "title": "demo", "closed": False, "field": STATUS_FIELD}


def _issue(
    labels: list[str], *, state: str = "OPEN", on_board: bool = True, projects: Any = None
) -> dict[str, Any]:
    items = [{"id": "ITEM", "project": PROJECT}] if on_board else []
    return {
        "data": {
            "repository": {
                "issue": {
                    "id": "ISSUE",
                    "state": state,
                    "labels": {"nodes": [{"name": name} for name in labels]},
                    "projectItems": {"nodes": items},
                }
            },
            "repositoryOwner": {
                "projectsV2": {"nodes": [PROJECT] if projects is None else projects}
            },
        }
    }


class FakeGh:
    """Answers the read with *payload*, records every command, and can fail one kind."""

    def __init__(self, payload: dict[str, Any], fail: str = "") -> None:
        self.payload = payload
        self.fail = fail
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        text = " ".join(cmd)
        if self.fail and self.fail in text:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        if "addProjectV2ItemById" in text:
            out = {"data": {"addProjectV2ItemById": {"item": {"id": "NEW"}}}}
        elif "updateProjectV2ItemFieldValue" in text:
            out = {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "ITEM"}}}}
        elif "graphql" in cmd:
            out = self.payload
        else:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(out), stderr="")

    def writes(self) -> list[str]:
        """The commands that change something, as text (the first call is the read)."""
        return [" ".join(cmd) for cmd in self.calls[1:]]


def _move(gh: FakeGh, status: str, **kwargs: Any) -> issue_status.Result:
    return issue_status.move("demo", 7, status, owner="someone", run=gh, **kwargs)


def test_a_move_swaps_the_label_and_sets_the_board_column() -> None:
    gh = FakeGh(_issue(["ready", "enhancement"]))

    result = _move(gh, "in-progress")

    assert result.ok
    edit = next(w for w in gh.writes() if "issue edit" in w)
    assert "--add-label in-progress" in edit
    assert "--remove-label ready" in edit
    assert "enhancement" not in edit  # only workflow labels are touched
    status = next(w for w in gh.writes() if "updateProjectV2ItemFieldValue" in w)
    assert "option=opt-progress" in status
    assert "item=ITEM" in status


def test_an_issue_on_no_board_is_added_to_the_project_named_as_the_repo() -> None:
    gh = FakeGh(_issue(["backlog"], on_board=False))

    result = _move(gh, "ready")

    assert result.ok
    assert any("addProjectV2ItemById" in w for w in gh.writes())
    status = next(w for w in gh.writes() if "updateProjectV2ItemFieldValue" in w)
    assert "item=NEW" in status


def test_no_project_for_the_repo_is_a_problem_but_the_label_still_moves() -> None:
    gh = FakeGh(_issue(["backlog"], on_board=False, projects=[]))

    result = _move(gh, "ready")

    assert not result.ok
    assert any("no open project" in p for p in result.problems)
    assert any("issue edit" in w for w in gh.writes())


def test_done_is_refused_for_an_open_issue_and_writes_nothing() -> None:
    gh = FakeGh(_issue(["in-review"]))

    result = _move(gh, "done")

    assert not result.ok
    assert "Part of #N" in result.problems[0]
    assert gh.writes() == []


def test_done_on_a_closed_issue_drops_the_workflow_label() -> None:
    gh = FakeGh(_issue(["in-review"], state="CLOSED"))

    result = _move(gh, "done")

    assert result.ok
    edit = next(w for w in gh.writes() if "issue edit" in w)
    assert "--remove-label in-review" in edit
    assert "--add-label" not in edit


def test_an_issue_already_there_writes_no_label_and_dry_run_writes_nothing() -> None:
    gh = FakeGh(_issue(["in-review"]))
    assert not any("issue edit" in w for w in (_move(gh, "in-review"), gh.writes())[1])

    dry = FakeGh(_issue(["ready"]))
    result = _move(dry, "in-progress", dry_run=True)

    assert result.ok
    assert dry.writes() == []
    assert any("In Progress" in line for line in result.done)


def test_a_failed_board_write_is_a_problem_not_a_silent_pass() -> None:
    gh = FakeGh(_issue(["ready"]), fail="updateProjectV2ItemFieldValue")

    result = _move(gh, "in-progress")

    assert not result.ok
    assert result.problems == ["board: boom"]


def test_a_status_the_board_has_no_column_for_is_reported() -> None:
    gh = FakeGh(_issue(["backlog"]))

    result = _move(gh, "blocked")  # the fake board has no Blocked option

    assert any("no Status option 'Blocked'" in p for p in result.problems)


def test_an_unknown_status_raises() -> None:
    with pytest.raises(ValueError, match="unknown status"):
        issue_status.move("demo", 7, "shipped", owner="someone", run=FakeGh(_issue([])))


def test_the_cli_refuses_a_repo_outside_the_registry_and_a_malformed_target(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    log = ["--actions-log", str(tmp_path / "actions.jsonl")]
    assert issue_status.main(["not-a-governed-repo#1", "ready", *log]) == 2
    assert issue_status.main(["guacamayo-12", "ready", *log]) == 2
    assert "repos.toml" in capsys.readouterr().err
    assert not (tmp_path / "actions.jsonl").exists()


def test_every_status_label_is_one_the_board_evaluator_knows() -> None:
    from telemetry.evaluator import _WORKFLOW_LABELS

    assert issue_status.WORKFLOW_LABELS <= _WORKFLOW_LABELS


class SyncGh:
    """Answers the project list, then pages of project items; records the writes."""

    def __init__(self, pages: list[list[dict[str, Any]]], fail: str = "") -> None:
        self.pages = pages
        self.fail = fail
        self.writes: list[str] = []
        self._page = 0

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        text = " ".join(cmd)
        if self.fail and self.fail in text:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        if "updateProjectV2ItemFieldValue" in text:
            self.writes.append(text)
            out: dict[str, Any] = {"data": {}}
        elif "items(first" in text:
            nodes = self.pages[self._page]
            self._page += 1
            more = self._page < len(self.pages)
            out = {
                "data": {
                    "node": {
                        "items": {
                            "pageInfo": {"hasNextPage": more, "endCursor": "CUR"},
                            "nodes": nodes,
                        }
                    }
                }
            }
        else:
            other = {"id": "OTHER", "title": "not-governed", "closed": False, "field": STATUS_FIELD}
            out = {"data": {"repositoryOwner": {"projectsV2": {"nodes": [PROJECT, other]}}}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(out), stderr="")


def _card(number: int, state: str, status: str | None) -> dict[str, Any]:
    return {
        "id": f"ITEM-{number}",
        "fieldValueByName": {"name": status} if status else None,
        "content": {"number": number, "state": state, "repository": {"name": "demo"}},
    }


def test_sync_moves_only_closed_issues_that_are_not_done_across_pages() -> None:
    gh = SyncGh(
        [
            [_card(1, "CLOSED", "In Review"), _card(2, "OPEN", "In Review")],
            [_card(3, "CLOSED", "Done"), _card(4, "CLOSED", None), {"id": "DRAFT", "content": {}}],
        ]
    )
    result = issue_status.sync_closed({"demo"}, owner="someone", run=gh)
    assert result.moved == ["demo#1", "demo#4"]
    assert not result.problems
    assert len(gh.writes) == 2
    assert all("opt-done" in write for write in gh.writes)
    assert not any("OTHER" in write for write in gh.writes)


def test_sync_dry_run_lists_the_cards_and_writes_nothing() -> None:
    gh = SyncGh([[_card(1, "CLOSED", "In Progress")]])
    result = issue_status.sync_closed({"demo"}, owner="someone", run=gh, dry_run=True)
    assert result.moved == ["demo#1"]
    assert gh.writes == []


def test_sync_reports_a_failed_write_as_a_problem() -> None:
    gh = SyncGh([[_card(1, "CLOSED", "In Review")]], fail="updateProjectV2ItemFieldValue")
    result = issue_status.sync_closed({"demo"}, owner="someone", run=gh)
    assert result.moved == []
    assert result.problems and "demo" in result.problems[0]


def test_the_cli_refuses_sync_with_a_target_and_a_call_with_neither(tmp_path: Path) -> None:
    log = ["--actions-log", str(tmp_path / "actions.jsonl")]
    assert issue_status.main(["--sync-closed", "guacamayo#1", "ready", *log]) == 2
    assert issue_status.main([*log]) == 2

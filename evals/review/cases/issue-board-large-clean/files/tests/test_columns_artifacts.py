from pathlib import Path

from board.artifacts import count_artifacts
from board.client import Issue, PullRequest
from board.columns import COLUMNS, RepoBoard, derive_column, make_card
from board.registry import Repo


def issue(state="open", labels=()):
    return Issue(number=7, title="t", state=state, labels=tuple(labels))


def pr(state, merged_at=None):
    return PullRequest(number=70, state=state, merged_at=merged_at, closes=(7,))


def test_merged_pull_request_wins_even_when_issue_is_open():
    assert derive_column(issue(), [pr("closed", "2026-01-01T00:00:00Z")]) == "merged"


def test_unmerged_closed_pull_request_does_not_make_the_issue_merged():
    assert derive_column(issue(), [pr("closed")]) == "backlog"
    assert derive_column(issue("closed"), [pr("closed")]) == "closed"


def test_open_pull_request_means_in_review():
    assert derive_column(issue(labels=["in-progress"]), [pr("open")]) == "in_review"


def test_label_means_in_progress():
    assert derive_column(issue(labels=["in-progress"]), []) == "in_progress"
    assert derive_column(issue(labels=["bug"]), []) == "backlog"


def make_repo(tmp_path: Path) -> Repo:
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    for name in ("7-plan.md", "7-review.md", "70-plan.md", "8-plan.md"):
        (plans / name).write_text("x")
    (plans / "7-notes").mkdir()
    return Repo("acme/api", tmp_path, "public")


def test_count_artifacts_counts_only_matching_files(tmp_path):
    repo = make_repo(tmp_path)
    assert count_artifacts(repo, 7) == 2
    assert count_artifacts(repo, 9) == 0


def test_counts_cover_every_column(tmp_path):
    repo = make_repo(tmp_path)
    board = RepoBoard(repo, [make_card(repo, issue(), []), make_card(repo, issue("closed"), [])])
    counts = board.counts()
    assert list(counts) == list(COLUMNS)
    assert counts["backlog"] == 1 and counts["closed"] == 1


def test_missing_artifacts_directory_is_unknown_not_zero(tmp_path):
    repo = Repo("acme/api", tmp_path / "not-cloned", "public")
    assert count_artifacts(repo, 7) is None

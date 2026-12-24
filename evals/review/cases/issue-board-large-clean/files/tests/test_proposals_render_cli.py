import json
from datetime import date

from board.cli import main
from board.client import Issue, PullRequest
from board.columns import RepoBoard, make_card
from board.proposals import CLOSE_ISSUE, propose
from board.registry import Repo
from board.render import render_page

MERGED = PullRequest(number=70, state="closed", merged_at="2026-01-01T00:00:00Z", closes=(7,))


def board_for(tmp_path, issue, prs, visibility="public", name="acme/api"):
    repo = Repo(name, tmp_path, visibility)
    return RepoBoard(repo, [make_card(repo, issue, prs)])


def test_merged_pull_request_proposes_closing_an_open_issue(tmp_path):
    board = board_for(tmp_path, Issue(7, "Fix login", "open"), [MERGED])
    [proposal] = propose([board])
    assert (proposal.repo, proposal.issue, proposal.action) == ("acme/api", 7, CLOSE_ISSUE)


def test_no_proposal_without_a_pull_request_or_for_a_closed_issue(tmp_path):
    assert propose([board_for(tmp_path, Issue(7, "Fix login", "open"), [])]) == []
    assert propose([board_for(tmp_path, Issue(7, "Fix login", "closed"), [MERGED])]) == []


def test_page_escapes_titles_and_shows_public_repo(tmp_path):
    board = board_for(tmp_path, Issue(7, "<b>Fix</b> login", "open"), [])
    page = render_page([board], "2026-12-24")
    assert "&lt;b&gt;Fix&lt;/b&gt; login" in page
    assert "<h2>acme/api</h2>" in page
    assert "Backlog (1)" in page


class FakeRunner:
    def __init__(self, issues, prs):
        self.issues, self.prs, self.calls = issues, prs, []

    def __call__(self, args):
        self.calls.append(args)
        return json.dumps(self.issues if args[1] == "issue" else self.prs)


def write_registry(tmp_path):
    clone = tmp_path / "api"
    (clone / "docs" / "plans").mkdir(parents=True)
    (clone / "docs" / "plans" / "7-plan.md").write_text("x")
    registry = tmp_path / "repos.toml"
    registry.write_text(
        '[[repos]]\nname = "acme/api"\npath = "api"\nvisibility = "public"\n'
    )
    return registry


def runner():
    issues = [{"number": 7, "title": "Fix login", "state": "OPEN", "labels": []}]
    prs = [{"number": 70, "state": "MERGED", "mergedAt": "2026-01-01T00:00:00Z",
            "closingIssuesReferences": [{"number": 7}]}]
    return FakeRunner(issues, prs)


def test_cli_propose_prints_close_issue(tmp_path, capsys):
    registry = write_registry(tmp_path)
    assert main(["--registry", str(registry), "propose"], runner=runner()) == 0
    assert "close_issue acme/api#7" in capsys.readouterr().out


def test_cli_render_writes_page(tmp_path):
    registry = write_registry(tmp_path)
    out = tmp_path / "board.html"
    code = main(
        ["--registry", str(registry), "render", "--out", str(out)],
        runner=runner(),
        today=date(2026, 12, 24),
    )
    page = out.read_text()
    assert code == 0
    assert "Generated 2026-12-24" in page
    assert "Merged (1)" in page
    assert "1 artifact)" in page


def test_cli_reports_a_failing_client(tmp_path, capsys):
    registry = write_registry(tmp_path)
    assert main(["--registry", str(registry), "propose"], runner=lambda args: "oops") == 1
    assert "board:" in capsys.readouterr().err


def test_closed_unmerged_pull_request_does_not_propose_closing(tmp_path):
    unmerged = PullRequest(number=71, state="closed", merged_at=None, closes=(7,))
    assert propose([board_for(tmp_path, Issue(7, "Fix login", "open"), [unmerged])]) == []


def test_missing_artifacts_directory_renders_unknown(tmp_path):
    board = board_for(tmp_path / "not-cloned", Issue(7, "Fix login", "open"), [])
    page = render_page([board], "2026-12-24")
    assert "(unknown)" in page
    assert "not started" not in page


def test_private_repo_shows_label_and_counts_only(tmp_path):
    board = board_for(tmp_path, Issue(7, "Secret roadmap", "open"), [], "private", "acme/vault")
    page = render_page([board], "2026-12-24")
    assert "<h2>private repo</h2>" in page
    assert "Backlog (1)" in page
    assert "acme/vault" not in page
    assert "Secret roadmap" not in page

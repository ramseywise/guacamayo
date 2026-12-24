import subprocess

from findings.cleanup import delete_review_branch
from findings.dedupe import dedupe
from findings.models import Finding, ReviewRun, Severity
from findings.pipeline import run_pipeline

SHA = "a" * 40


def finding(**overrides):
    base = {
        "id": "CR-001",
        "file": "src/app.py",
        "start_line": 10,
        "end_line": 10,
        "title": "Off by one",
        "category": "logic",
        "severity": Severity.IMPORTANT,
    }
    return Finding(**{**base, **overrides})


class FakeGit:
    """Answers the few git calls cleanup makes, from a dict of branch heads."""

    def __init__(self, heads):
        self.heads = dict(heads)
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[0] == "rev-parse":
            branch = args[-1].removeprefix("refs/heads/")
            if branch in self.heads:
                return subprocess.CompletedProcess(args, 0, self.heads[branch] + "\n", "")
            return subprocess.CompletedProcess(args, 1, "", "")
        if args[0] == "branch" and args[1] in {"-d", "-D"}:
            branch = args[-1]
            if branch in self.heads:
                del self.heads[branch]
                return subprocess.CompletedProcess(args, 0, "", "")
            return subprocess.CompletedProcess(args, 1, "", "no such branch")
        raise AssertionError(f"unexpected git call {args}")


def test_identical_findings_merge_into_one():
    assert len(dedupe([finding(id="CR-001"), finding(id="CR-002")])) == 1


def test_findings_in_different_files_are_kept():
    assert len(dedupe([finding(), finding(id="CR-002", file="src/other.py")])) == 2


def test_findings_far_apart_in_one_file_are_kept():
    assert len(dedupe([finding(), finding(id="CR-002", start_line=200, end_line=200)])) == 2


def test_cleanup_deletes_a_branch_still_at_the_reviewed_commit():
    git = FakeGit({"review/tmp-1": SHA})
    result = delete_review_branch(ReviewRun("review/tmp-1", SHA), git)
    assert result.deleted
    assert "review/tmp-1" not in git.heads


def test_cleanup_reports_a_missing_branch():
    result = delete_review_branch(ReviewRun("review/gone", SHA), FakeGit({}))
    assert not result.deleted
    assert result.reason


def test_pipeline_writes_a_ranked_report_and_cleans_up(tmp_path):
    git = FakeGit({"review/tmp-2": SHA})
    raws = [
        {"id": "CR-001", "file": "a.py", "start_line": 3, "title": "Bad loop",
         "category": "logic", "severity": "nit"},
        {"id": "TE-001", "file": "a.py", "start_line": 9, "title": "No test",
         "category": "coverage", "severity": "blocker"},
        {"id": "broken", "file": "a.py", "start_line": 9, "title": "x",
         "category": "y", "severity": "nit"},
    ]
    result = run_pipeline(raws, ReviewRun("review/tmp-2", SHA), tmp_path, runner=git)

    assert [f.id for f in result.findings] == ["TE-001", "CR-001"]
    assert result.cleanup.deleted
    text = result.report_path.read_text()
    assert text.index("TE-001") < text.index("CR-001")

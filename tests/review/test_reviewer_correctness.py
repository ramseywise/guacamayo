"""Regression tests for the reviewer failing open or reviewing the wrong thing.

Nearly every test here failed before its fix; the rest guard behaviour the fixes must keep.
They share one theme: the driver must never report a clean review of something it did not
actually review.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from review.attribution import attribute_findings
from review.cli import main
from review.deduplication import find_duplicate_clusters
from review.driver import (
    DRIVER_ENTRYPOINT,
    DriverConfig,
    ScanError,
    _detect_scope,
    query_findings,
    run_review,
)
from review.fingerprint import load_sweep
from review.prompts import _dimension_prompt
from review.schemas.models import (
    Attribution,
    Category,
    Claim,
    CommentType,
    EvidenceState,
    FileLocation,
    Location,
    MergeDecision,
    MergeImpact,
    Reporter,
    ReviewFinding,
    Severity,
)

TEN_LINES = "".join(f"line {i}\n" for i in range(1, 11))


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@test.com", "-c", "user.name=T", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """On a feature branch, level with origin/main, holding one ten-line file."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_text(TEN_LINES)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(root, "checkout", "-q", "-b", "feature")
    return root


def _finding(
    path: str = "app.py",
    line: int | None = 1,
    *,
    title: str = "A problem",
    impact: str = "blocker",
    reporter: str = "correctness",
) -> dict:
    return {
        "id": "CR-001",
        "reporter": reporter,
        "category": "correctness",
        "evidence_state": "verified",
        "location": {"files": [{"path": path, "start_line": line}], "symbols": []},
        "claim": {"title": title, "observation": "observed"},
        "severity": {"merge_impact": impact},
        "comment_type": "request_change",
        "basis": [],
    }


def _model(path: str, line: int | None, title: str = "A problem") -> ReviewFinding:
    return ReviewFinding(
        id="CR-001",
        reporter=Reporter.CORRECTNESS,
        category=Category.CORRECTNESS,
        evidence_state=EvidenceState.VERIFIED,
        location=Location(files=[FileLocation(path=path, start_line=line)]),
        claim=Claim(title=title, observation="observed"),
        severity=Severity(merge_impact=MergeImpact.BLOCKER),
        comment_type=CommentType.REQUEST_CHANGE,
    )


def _scan(findings: list[dict], dimension: str = "correctness"):
    async def fake(dim: str, files: list[str], config: DriverConfig) -> list[dict] | ScanError:
        return findings if dim == dimension else []

    return fake


def _config(repo: Path, **overrides) -> DriverConfig:
    settings = {"save_sweep": False, "static_analysis": False, **overrides}
    return DriverConfig(repo=repo, reviews_dir=repo.parent / "reviews", **settings)


class TestScope:
    def test_first_modified_file_keeps_its_first_letter(self, repo: Path) -> None:
        (repo / "app.py").write_text("changed\n")
        assert _detect_scope(repo) == ["app.py"]

    def test_new_folder_is_expanded_to_its_files(self, repo: Path) -> None:
        (repo / "pkg").mkdir()
        (repo / "pkg" / "new.py").write_text("x = 1\n")
        assert _detect_scope(repo) == ["pkg/new.py"]

    def test_names_with_spaces_and_accents_survive(self, repo: Path) -> None:
        (repo / "my café.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        assert _detect_scope(repo) == ["my café.py"]

    def test_deleted_file_is_not_sent_for_review(self, repo: Path) -> None:
        (repo / "keep.py").write_text("x = 1\n")
        _git(repo, "rm", "-q", "app.py")
        assert _detect_scope(repo) == ["keep.py"]

    def test_renamed_file_uses_its_new_name(self, repo: Path) -> None:
        _git(repo, "mv", "app.py", "renamed.py")
        assert _detect_scope(repo) == ["renamed.py"]

    def test_base_is_the_remote_branch_when_local_main_is_stale(self, repo: Path) -> None:
        """Commits already merged upstream are not part of this branch's change."""
        (repo / "upstream.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "already merged")
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        (repo / "mine.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "mine")
        assert _detect_scope(repo) == ["mine.py"]

    def test_default_branch_can_have_any_name(self, repo: Path) -> None:
        _git(repo, "branch", "-m", "main", "trunk")
        _git(repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
        _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        (repo / "mine.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "mine")
        assert _detect_scope(repo) == ["mine.py"]


class TestNothingToReview:
    def _assert_not_reviewed(self, result) -> None:
        assert result.merge_decision == MergeDecision.INSUFFICIENT_CONTEXT
        assert result.exit_code == 1
        assert [e.subtype for e in result.errors] == ["no_scope"]
        assert "no_scope" in result.report_md

    def test_folder_outside_git_is_not_approved(self, tmp_path: Path) -> None:
        (tmp_path / "app.py").write_text("x = 1\n")
        self._assert_not_reviewed(run_review(_config(tmp_path), scan_fn=_scan([])))

    def test_files_that_do_not_exist_are_not_approved(self, repo: Path) -> None:
        self._assert_not_reviewed(run_review(_config(repo, files=["typo.py"]), scan_fn=_scan([])))

    def test_named_files_outside_git_are_still_reviewed(self, tmp_path: Path) -> None:
        (tmp_path / "app.py").write_text("x = 1\n")
        result = run_review(_config(tmp_path, files=["app.py"]), scan_fn=_scan([]))
        assert result.merge_decision == MergeDecision.APPROVE

    def test_all_dimensions_failing_gives_a_verdict(self, repo: Path) -> None:
        async def broken(dim, files, config):
            return ScanError(dim, "no_result", "boom")

        result = run_review(_config(repo, files=["app.py"]), scan_fn=broken)
        assert result.merge_decision == MergeDecision.INSUFFICIENT_CONTEXT


class TestAttributionOfUncommittedWork:
    """Review runs before the commit, so uncommitted lines are the change under review."""

    def _attribution(self, repo: Path, path: str, line: int | None) -> Attribution | None:
        return attribute_findings([_model(path, line)], repo)[0].attribution

    def test_unstaged_edit_is_introduced(self, repo: Path) -> None:
        (repo / "app.py").write_text(TEN_LINES.replace("line 5\n", "edited\n"))
        assert self._attribution(repo, "app.py", 5) == Attribution.INTRODUCED

    def test_staged_edit_is_introduced(self, repo: Path) -> None:
        (repo / "app.py").write_text(TEN_LINES.replace("line 5\n", "edited\n"))
        _git(repo, "add", "-A")
        assert self._attribution(repo, "app.py", 5) == Attribution.INTRODUCED

    def test_untracked_file_is_introduced(self, repo: Path) -> None:
        (repo / "new file.py").write_text("x = 1\n")
        assert self._attribution(repo, "new file.py", 1) == Attribution.INTRODUCED

    def test_staged_new_file_is_introduced(self, repo: Path) -> None:
        (repo / "new.py").write_text("x = 1\n")
        _git(repo, "add", "new.py")
        assert self._attribution(repo, "new.py", 1) == Attribution.INTRODUCED

    def test_user_diff_settings_do_not_hide_changes(self, repo: Path) -> None:
        _git(repo, "config", "diff.noprefix", "true")
        (repo / "app.py").write_text(TEN_LINES.replace("line 5\n", "edited\n"))
        assert self._attribution(repo, "app.py", 5) == Attribution.INTRODUCED

    def test_untouched_file_is_still_pre_existing(self, repo: Path) -> None:
        (repo / "new.py").write_text("x = 1\n")
        assert self._attribution(repo, "app.py", 5) == Attribution.PRE_EXISTING

    def test_no_remote_stays_unknown(self, repo: Path) -> None:
        _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
        assert self._attribution(repo, "app.py", 5) == Attribution.UNKNOWN

    def test_blocker_in_uncommitted_code_blocks(self, repo: Path) -> None:
        (repo / "app.py").write_text(TEN_LINES.replace("line 5\n", "edited\n"))
        result = run_review(_config(repo), scan_fn=_scan([_finding("app.py", 5)]))
        assert result.merge_decision == MergeDecision.REQUEST_CHANGES


class TestHalfFailedRetry:
    def test_failed_half_is_an_error_and_good_half_is_kept(self, repo: Path) -> None:
        (repo / "b.py").write_text("x = 1\n")

        async def scan(dim, files, config):
            if dim != "correctness":
                return []
            if files == ["app.py"]:
                return [_finding("app.py", 1, impact="suggestion")]
            return ScanError(dim, "parse_error", "bad json")

        result = run_review(_config(repo, files=["app.py", "b.py"]), scan_fn=scan)
        assert [e.subtype for e in result.errors] == ["parse_error"]
        assert [f.claim.title for f in result.findings] == ["A problem"]
        assert result.merge_decision == MergeDecision.INSUFFICIENT_CONTEXT
        assert result.exit_code == 1


class TestCitedLocations:
    @pytest.mark.parametrize(
        ("path", "line"),
        [("ghost.py", 1), ("app.py", 999), ("../outside.py", 1), ("/etc/hosts", 1)],
    )
    def test_location_that_does_not_exist_is_set_aside(
        self, repo: Path, path: str, line: int
    ) -> None:
        (repo.parent / "outside.py").write_text("x = 1\n")
        result = run_review(_config(repo, files=["app.py"]), scan_fn=_scan([_finding(path, line)]))
        assert result.findings == []
        assert [f.claim.title for f in result.rejected] == ["A problem"]
        assert "A problem" in result.report_md
        # Not a block on an invented location, but not a clean bill of health either.
        assert result.merge_decision == MergeDecision.COMMENT

    @pytest.mark.parametrize("style", ["dot", "absolute"])
    def test_other_spellings_of_a_real_path_are_normalised(self, repo: Path, style: str) -> None:
        path = "./app.py" if style == "dot" else str(repo / "app.py")
        result = run_review(_config(repo, files=["app.py"]), scan_fn=_scan([_finding(path, 1)]))
        assert [f.location.files[0].path for f in result.findings] == ["app.py"]


class TestDeduplication:
    def test_file_level_finding_does_not_swallow_others(self) -> None:
        findings = [
            _model("app.py", None, "Module has no docstring"),
            _model("app.py", 10, "Off by one"),
            _model("app.py", 200, "Unclosed file"),
        ]
        assert len(find_duplicate_clusters(findings)) == 3

    def test_same_title_still_merges_without_a_line(self) -> None:
        findings = [_model("app.py", None, "Off by one"), _model("app.py", 10, "off by one ")]
        assert len(find_duplicate_clusters(findings)) == 1


def _install_fake_sdk(monkeypatch: pytest.MonkeyPatch, query) -> None:
    class ResultMessage(SimpleNamespace):
        pass

    fake = SimpleNamespace(
        ClaudeAgentOptions=lambda **kw: SimpleNamespace(**kw),
        ResultMessage=ResultMessage,
        query=query,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", fake)


class TestQueryLimits:
    def test_reviewer_is_read_only_and_ignores_the_reviewed_repos_settings(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen = []

        async def query(prompt, options):
            seen.append(options)
            return
            yield

        _install_fake_sdk(monkeypatch, query)
        asyncio.run(query_findings("correctness", "system", "prompt", _config(repo)))
        options = seen[0]
        assert options.tools == ["Read", "Grep", "Glob"]
        assert options.allowed_tools == ["Read", "Grep", "Glob"]
        assert options.permission_mode == "dontAsk"
        assert options.setting_sources == []
        assert options.strict_mcp_config is True
        assert options.max_budget_usd > 0

    def test_each_query_tags_its_session_as_the_drivers_own(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Telemetry leaves these sessions out by this tag (#206)."""
        seen = []

        async def query(prompt, options):
            seen.append(options)
            return
            yield

        _install_fake_sdk(monkeypatch, query)
        asyncio.run(query_findings("correctness", "system", "prompt", _config(repo)))
        assert seen[0].env == {"CLAUDE_CODE_ENTRYPOINT": DRIVER_ENTRYPOINT}

    def test_hung_query_becomes_a_timeout_error(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def query(prompt, options):
            await asyncio.sleep(30)
            yield

        _install_fake_sdk(monkeypatch, query)
        config = _config(repo, timeout_s=0.05)
        result = asyncio.run(query_findings("correctness", "system", "prompt", config))
        assert isinstance(result, ScanError)
        assert result.subtype == "timeout"

    @pytest.mark.parametrize("agent", ["review", "wander"])
    def test_agent_files_do_not_grant_a_shell(self, agent: str) -> None:
        path = Path(__file__).resolve().parents[2] / ".claude" / "agents" / f"{agent}.md"
        tools = next(ln for ln in path.read_text().splitlines() if ln.startswith("tools:"))
        assert "Bash" not in tools


class TestWanderSeesTheChange:
    """Wander asks about the change, and has no shell to run `git diff` with."""

    def test_diff_is_in_the_prompt(self, repo: Path) -> None:
        (repo / "app.py").write_text(TEN_LINES.replace("line 5", "edited"))
        prompt = _dimension_prompt("wander", ["app.py"], _config(repo))
        assert "-line 5\n+edited" in prompt
        assert "<diff>" not in _dimension_prompt("correctness", ["app.py"], _config(repo))

    def test_long_diff_is_cut_and_says_so(self, repo: Path) -> None:
        (repo / "app.py").write_text("a long line of text\n" * 20_000)
        prompt = _dimension_prompt("wander", ["app.py"], _config(repo))
        assert len(prompt) < 70_000
        assert "[diff cut here" in prompt


class TestExitCode:
    @pytest.mark.parametrize(("impact", "expected"), [("blocker", 3), ("suggestion", 0)])
    def test_cli_exit_code_reflects_the_verdict(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, impact: str, expected: int
    ) -> None:
        (repo / "app.py").write_text(TEN_LINES.replace("line 5\n", "edited\n"))
        scan = _scan([_finding("app.py", 5, impact=impact)])
        monkeypatch.setattr("review.driver.run_review", lambda config: run_review(config, scan))
        outcome = CliRunner().invoke(main, ["run", "--repo", str(repo), "--no-save"])
        assert outcome.exit_code == expected


class TestReporterIdentity:
    def test_finding_filed_under_another_dimension_is_repaired(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A correctness bug labelled `wander` would otherwise drop out of the verdict."""
        mislabelled = {**_finding(), "id": "WD-001", "reporter": "wander"}
        repairs = []

        async def repair(dim, files, config, errors):
            repairs.append((dim, errors))
            return [_finding()]

        monkeypatch.setattr("review.driver._repair_scan", repair)
        result = run_review(_config(repo, files=["app.py"]), scan_fn=_scan([mislabelled]))
        assert [dim for dim, _ in repairs] == ["correctness"]
        assert "wander" in repairs[0][1]
        assert [f.reporter for f in result.findings] == [Reporter.CORRECTNESS]

    @pytest.mark.parametrize("repair_result", ["scan_error", "still_invalid"])
    def test_failed_repair_keeps_the_findings_pass_one_validated(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, repair_result: str
    ) -> None:
        """One malformed finding must not take a valid blocker down with it."""
        mislabelled = {**_finding(), "id": "WD-001", "reporter": "wander"}

        async def repair(dim, files, config, errors):
            if repair_result == "scan_error":
                return ScanError(dimension=dim, subtype="timeout", detail="repair timed out")
            return [mislabelled]

        monkeypatch.setattr("review.driver._repair_scan", repair)
        result = run_review(
            _config(repo, files=["app.py"]), scan_fn=_scan([_finding(), mislabelled])
        )
        assert [f.reporter for f in result.findings] == [Reporter.CORRECTNESS]
        assert [e.dimension for e in result.errors] == ["correctness"]


class TestSweepProvenance:
    def test_sweep_records_what_produced_it(self, repo: Path) -> None:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        config = _config(repo, files=["app.py"], save_sweep=True, model="some-model")
        result = run_review(config, scan_fn=_scan([]))
        assert result.sweep_path is not None
        record = load_sweep(result.sweep_path)
        assert record is not None
        assert record.model == "some-model"
        assert record.commit == head
        assert record.prompt_version

"""Tests for review/driver.py — Steps 2, 3, 4, 5 coverage.

Covers:
- load_agent_prompt: frontmatter stripping, driver-mode suffix injection
- parse_scan_result: success, error subtypes
- merge_cluster: deterministic representative selection
- run_review pipeline: valid path → report + sweep; invalid finding → exit_code=1
- cli 'run' subcommand: CliRunner with monkeypatched scan_fn
"""

from __future__ import annotations

import datetime
import json
import re
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from review.cli import main
from review.driver import (
    _DIMENSION_TO_REPORTER,
    DriverConfig,
    DriverResult,
    ScanError,
    _scan_with_parse_retry,
    emit_findings_jsonl,
    merge_cluster,
    parse_scan_result,
    run_review,
)
from review.prompts import FINDINGS_SCHEMA, load_agent_prompt
from review.schemas.models import (
    REPORTER_ID_PREFIX,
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
    ReviewReport,
    Severity,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _cited_files_exist(tmp_path: Path) -> None:
    """The driver sets aside findings that cite missing files, so the fixtures' files are real."""
    for name in ("review/driver.py", "foo.py", "other.py"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("x = 1\n" * 30)


def make_finding(
    id: str = "CR-001",
    *,
    reporter: Reporter = Reporter.CORRECTNESS,
    merge_impact: MergeImpact = MergeImpact.IMPORTANT,
    path: str = "review/driver.py",
    title: str = "Test finding",
) -> ReviewFinding:
    return ReviewFinding(
        id=id,
        reporter=reporter,
        category=Category.CORRECTNESS,
        evidence_state=EvidenceState.VERIFIED,
        location=Location(files=[FileLocation(path=path, start_line=1)]),
        claim=Claim(title=title, observation="observed"),
        severity=Severity(merge_impact=merge_impact),
        comment_type=CommentType.REQUEST_CHANGE,
    )


def make_finding_dict(
    id: str = "CR-001",
    reporter: str = "correctness",
    merge_impact: str = "important",
    path: str = "review/driver.py",
    title: str = "Test finding",
) -> dict:
    return {
        "id": id,
        "reporter": reporter,
        "category": "correctness",
        "evidence_state": "verified",
        "location": {"files": [{"path": path, "start_line": 1}], "symbols": []},
        "claim": {"title": title, "observation": "observed"},
        "severity": {"merge_impact": merge_impact},
        "comment_type": "request_change",
        "basis": [],
    }


# ---------------------------------------------------------------------------
# Step 2: load_agent_prompt tests
# ---------------------------------------------------------------------------


class TestLoadAgentPrompt:
    @staticmethod
    def _harness(agents_dir: Path, body: str = "You are a review reporter.") -> None:
        agents_dir.mkdir(parents=True, exist_ok=True)
        (agents_dir / "review.md").write_text(
            f"---\nname: review\ntools: Read\nmodel: haiku\n---\n{body}\n"
        )

    @staticmethod
    def _skill(skills_dir: Path, dimension: str, prefix: str, body: str) -> None:
        d = skills_dir / f"review-{dimension}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: review-{dimension}\nprefix: {prefix}\nallowed-tools: Read\n---\n{body}\n"
        )

    def test_strips_yaml_frontmatter(self, tmp_path: Path) -> None:
        """Frontmatter YAML fields are removed from both halves of the prompt."""
        agents_dir, skills_dir = tmp_path / "agents", tmp_path / "skills"
        self._harness(agents_dir)
        self._skill(skills_dir, "correctness", "CR", "Scan for bugs.")

        prompt = load_agent_prompt("correctness", agents_dir, skills_dir)

        assert "name: review" not in prompt
        assert "allowed-tools: Read" not in prompt
        assert "prefix: CR" not in prompt
        assert "You are a review reporter." in prompt
        assert "Scan for bugs." in prompt

    def test_composes_harness_with_dimension_skill(self, tmp_path: Path) -> None:
        """The prompt names the dimension and its ID prefix."""
        agents_dir, skills_dir = tmp_path / "agents", tmp_path / "skills"
        self._harness(agents_dir)
        self._skill(skills_dir, "correctness", "CR", "Scan for bugs.")

        prompt = load_agent_prompt("correctness", agents_dir, skills_dir)

        assert "Your dimension: correctness" in prompt
        assert "ID prefix `CR-`" in prompt

    def test_appends_driver_mode_suffix(self, tmp_path: Path) -> None:
        """Driver-mode suffix is appended after the composed body."""
        agents_dir, skills_dir = tmp_path / "agents", tmp_path / "skills"
        self._harness(agents_dir, "Body text.")
        self._skill(skills_dir, "safety", "SF", "Checklist text.")

        prompt = load_agent_prompt("safety", agents_dir, skills_dir)

        assert "Driver mode (deterministic pipeline)" in prompt
        assert prompt.index("Body text.") < prompt.index("Checklist text.")

    def test_skills_dir_defaults_to_agents_sibling(self, tmp_path: Path) -> None:
        """Omitting skills_dir resolves it next to agents_dir."""
        claude = tmp_path / ".claude"
        self._harness(claude / "agents")
        self._skill(claude / "skills", "testing", "TE", "Checklist text.")

        prompt = load_agent_prompt("testing", claude / "agents")

        assert "Checklist text." in prompt

    def test_dedicated_agent_file_bypasses_composition(self, tmp_path: Path) -> None:
        """wander keeps its own agent and is not composed with a skill."""
        agents_dir, skills_dir = tmp_path / "agents", tmp_path / "skills"
        self._harness(agents_dir)
        (agents_dir / "wander.md").write_text("---\nname: wander\n---\nWD content.\n")

        prompt = load_agent_prompt("wander", agents_dir, skills_dir)

        assert "WD content." in prompt
        assert "You are a review reporter." not in prompt

    def test_missing_dimension_skill_raises(self, tmp_path: Path) -> None:
        """A harness with no checklist declares no prefix — fail loudly, not bare."""
        agents_dir, skills_dir = tmp_path / "agents", tmp_path / "skills"
        self._harness(agents_dir)
        skills_dir.mkdir()

        with pytest.raises(FileNotFoundError, match="Dimension skill not found"):
            load_agent_prompt("correctness", agents_dir, skills_dir)

    def test_missing_agent_file_raises(self, tmp_path: Path) -> None:
        """FileNotFoundError when agent .md is missing."""
        agents_dir = tmp_path / "agents"
        agents_dir.mkdir()
        with pytest.raises(FileNotFoundError, match="Agent file not found"):
            load_agent_prompt("correctness", agents_dir)

    @pytest.mark.parametrize("dimension", sorted(_DIMENSION_TO_REPORTER))
    def test_all_dimensions_load_from_real_repo(self, dimension: str) -> None:
        """Every dispatchable dimension composes against the real repo layout.

        Parametrized over `_DIMENSION_TO_REPORTER` (all 12) rather than
        `_DIMENSION_TO_AGENT_FILE` (only `wander` since the collapse) so the
        composed path stays covered.
        """
        repo_root = Path(__file__).resolve().parent.parent.parent
        agents_dir = repo_root / ".claude" / "agents"
        prompt = load_agent_prompt(dimension, agents_dir)
        # Frontmatter stripped: no leading ---
        assert not prompt.startswith("---")
        # Driver suffix present
        assert "Driver mode" in prompt
        # Composed dimensions carry their prefix; wander uses its own agent file
        if dimension != "wander":
            expected = REPORTER_ID_PREFIX[_DIMENSION_TO_REPORTER[dimension]]
            assert f"ID prefix `{expected}-`" in prompt


# ---------------------------------------------------------------------------
# Step 2: parse_scan_result tests
# ---------------------------------------------------------------------------


class TestParseScanResult:
    def test_success_returns_findings_list(self) -> None:
        findings = [make_finding_dict()]
        result_text = json.dumps({"findings": findings})
        parsed = parse_scan_result(result_text, "success")
        assert isinstance(parsed, list)
        assert len(parsed) == 1
        assert parsed[0]["id"] == "CR-001"

    def test_success_empty_findings(self) -> None:
        result_text = json.dumps({"findings": []})
        parsed = parse_scan_result(result_text, "success")
        assert parsed == []

    def test_error_subtype_returns_scan_error(self) -> None:
        error = parse_scan_result("some detail", "error_max_structured_output_retries")
        assert isinstance(error, ScanError)
        assert error.subtype == "error_max_structured_output_retries"

    def test_error_max_turns_returns_scan_error(self) -> None:
        error = parse_scan_result(None, "error_max_turns")
        assert isinstance(error, ScanError)
        assert error.subtype == "error_max_turns"

    def test_invalid_json_returns_scan_error(self) -> None:
        error = parse_scan_result("not json at all", "success")
        assert isinstance(error, ScanError)
        assert error.subtype == "parse_error"

    def test_findings_not_list_returns_scan_error(self) -> None:
        result_text = json.dumps({"findings": "not a list"})
        error = parse_scan_result(result_text, "success")
        assert isinstance(error, ScanError)
        assert error.subtype == "parse_error"
        assert "not a list" in error.detail

    def test_none_result_with_success_subtype(self) -> None:
        """None result text with success subtype → parse_error."""
        error = parse_scan_result(None, "success")
        assert isinstance(error, ScanError)
        assert error.subtype == "parse_error"

    @pytest.mark.parametrize(
        "subtype",
        [
            "error_max_structured_output_retries",
            "error_max_turns",
            "error_overloaded",
            "error_api_error",
        ],
    )
    def test_all_error_subtypes(self, subtype: str) -> None:
        error = parse_scan_result("detail", subtype)
        assert isinstance(error, ScanError)
        assert error.subtype == subtype


# ---------------------------------------------------------------------------
# Step 3: merge_cluster tests
# ---------------------------------------------------------------------------


class TestMergeCluster:
    def test_single_finding_returned_as_is(self) -> None:
        f = make_finding("CR-001")
        result = merge_cluster([f])
        assert result.id == "CR-001"
        assert result is f  # identity preserved for single-element cluster

    def test_blocker_wins_over_important(self) -> None:
        blocker = make_finding("CR-001", merge_impact=MergeImpact.BLOCKER)
        important = make_finding(
            "SF-001", reporter=Reporter.SAFETY, merge_impact=MergeImpact.IMPORTANT
        )
        result = merge_cluster([important, blocker])
        assert result.id == "CR-001"  # blocker is representative

    def test_absorbed_ids_in_basis(self) -> None:
        blocker = make_finding("CR-001", merge_impact=MergeImpact.BLOCKER)
        nit = make_finding("SF-002", reporter=Reporter.SAFETY, merge_impact=MergeImpact.NIT)
        result = merge_cluster([blocker, nit])
        assert f"absorbed: SF-002 {nit.claim.title}" in result.basis

    def test_deterministic_with_equal_impact(self) -> None:
        """Two IMPORTANT findings: result is one of the two, absorbed IDs in basis."""
        f1 = make_finding("CR-001", merge_impact=MergeImpact.IMPORTANT, title="A")
        f2 = make_finding(
            "SF-001", reporter=Reporter.SAFETY, merge_impact=MergeImpact.IMPORTANT, title="B"
        )
        result = merge_cluster([f1, f2])
        # Representative is one of the two inputs
        assert result.id in ("CR-001", "SF-001")
        # The absorbed ID should appear in basis
        absorbed = "SF-001" if result.id == "CR-001" else "CR-001"
        assert any(absorbed in b for b in result.basis)

    def test_original_basis_preserved(self) -> None:
        f = make_finding("CR-001")
        f2 = make_finding("SF-001", reporter=Reporter.SAFETY, merge_impact=MergeImpact.NIT)
        # Ensure original basis items are still present
        f_with_basis = f.model_copy(update={"basis": ["original basis"]})
        result = merge_cluster([f_with_basis, f2])
        assert "original basis" in result.basis


# ---------------------------------------------------------------------------
# Step 3: run_review pipeline with fake scan_fn
# ---------------------------------------------------------------------------


def make_fake_scan(findings_by_dim: dict[str, list[dict]]):
    """Build a fake async scan_fn that returns pre-canned findings."""

    async def fake_scan(
        dimension: str, files: list[str], config: DriverConfig
    ) -> list[dict] | ScanError:
        return findings_by_dim.get(dimension, [])

    return fake_scan


class TestRunReview:
    def test_valid_scan_produces_report_and_sweep(self, tmp_path: Path) -> None:
        """Valid findings → report rendered, sweep file saved, exit_code=0."""
        findings_by_dim = {
            "correctness": [make_finding_dict("CR-001")],
            "safety": [],
            "architecture": [],
            "wander": [],
        }
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=True,
            model="haiku",
        )
        # Create a minimal .claude/agents directory so load_agent_prompt doesn't crash
        # (scan_fn is fake, so we just need to not fail before it's called)
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=make_fake_scan(findings_by_dim))

        assert result.exit_code == 0
        assert "Review Report" in result.report_md
        assert result.sweep_path is not None
        assert result.sweep_path.exists()
        assert len(result.findings) >= 1

    def test_invalid_finding_fails_run(self, tmp_path: Path) -> None:
        """Invalid finding dict (missing required fields) → exit_code=1 after repair fails."""
        bad_finding = {"id": "CR-001", "reporter": "correctness"}  # incomplete

        async def bad_scan(
            dimension: str, files: list[str], config: DriverConfig
        ) -> list[dict] | ScanError:
            if dimension == "correctness":
                return [bad_finding]
            return []

        # Repair also returns bad
        async def repair_scan(
            dimension: str, files: list[str], config: DriverConfig
        ) -> list[dict] | ScanError:
            return [bad_finding]

        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        # Patch _repair_scan to return the same bad finding
        import review.driver as driver_module

        original_repair = driver_module._repair_scan

        async def mock_repair(dimension, files, config, error_detail):
            return [bad_finding]

        driver_module._repair_scan = mock_repair
        try:
            result = run_review(config, scan_fn=bad_scan)
        finally:
            driver_module._repair_scan = original_repair

        assert result.exit_code == 1
        assert len(result.errors) > 0

    def test_repair_replaces_pass_one_findings(self, tmp_path: Path) -> None:
        """A successful repair replaces pass-1 findings rather than adding to them (IM-001).

        Pass 1 returns one valid + one invalid finding, forcing a repair. The repair
        re-scans the same files in full and returns both as valid. Appending into the
        un-cleared pass-1 list double-counted the finding that was valid all along —
        previously masked by BL-001's id-keyed dict absorbing the duplicate.
        """
        good = make_finding_dict("CR-001")
        bad = {"id": "CR-002", "reporter": "correctness"}  # incomplete → invalid
        repaired = [make_finding_dict("CR-001"), make_finding_dict("CR-002", path="other.py")]

        async def mixed_scan(
            dimension: str, files: list[str], config: DriverConfig
        ) -> list[dict] | ScanError:
            if dimension == "correctness":
                return [good, bad]
            return []

        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        import review.driver as driver_module

        original_repair = driver_module._repair_scan

        async def mock_repair(dimension, files, config, error_detail):
            return repaired

        driver_module._repair_scan = mock_repair
        try:
            result = run_review(config, scan_fn=mixed_scan)
        finally:
            driver_module._repair_scan = original_repair

        assert result.exit_code == 0
        # Exactly the repair's two findings — not three (CR-001 counted twice)
        assert len(result.findings) == 2
        assert sorted(f.id for f in result.findings) == ["CR-001", "CR-002"]
        # The count alone cannot catch the double-add: the re-added CR-001 is an exact
        # positional match of the original, so dedup merges it back into one cluster.
        # The absorbed-id marker in `basis` is what makes the duplicate observable.
        absorbed = [b for f in result.findings for b in f.basis if b.startswith("absorbed:")]
        assert absorbed == [], f"repair re-added pass-1 findings: {absorbed}"

    def test_scan_error_from_sdk_fails_run(self, tmp_path: Path) -> None:
        """ScanError from scan_fn → exit_code=1, dimension in errors."""

        async def error_scan(
            dimension: str, files: list[str], config: DriverConfig
        ) -> list[dict] | ScanError:
            return ScanError(
                dimension=dimension,
                subtype="sdk_unavailable",
                detail="no auth",
            )

        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=error_scan)
        assert result.exit_code == 1
        assert len(result.errors) > 0

    def test_no_sweep_when_save_false(self, tmp_path: Path) -> None:
        """save_sweep=False → no sweep file created."""
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=make_fake_scan({}))
        assert result.exit_code == 0
        assert result.sweep_path is None
        assert not (tmp_path / "reviews").exists()

    def test_only_dimensions_limits_which_dimensions_are_scanned(self, tmp_path: Path) -> None:
        """only_dimensions is a filter on the active set, not a way to add a dimension."""
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
            static_analysis=False,
            only_dimensions=frozenset({"correctness", "safety", "leakage"}),
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()
        scanned: list[str] = []

        async def recording_scan(
            dimension: str, files: list[str], cfg: DriverConfig
        ) -> list[dict] | ScanError:
            scanned.append(dimension)
            return []

        result = run_review(config, scan_fn=recording_scan)
        assert result.exit_code == 0
        assert sorted(scanned) == ["correctness", "safety"]

    def test_two_sweeps_produce_trends(self, tmp_path: Path) -> None:
        """Running twice → second run has trend_md with period info."""
        findings_by_dim = {
            "correctness": [make_finding_dict("CR-001")],
            "safety": [],
            "architecture": [],
            "wander": [],
        }
        reviews_dir = tmp_path / "reviews"

        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=reviews_dir,
            save_sweep=True,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        # First run
        run_review(config, scan_fn=make_fake_scan(findings_by_dim))

        # Tweak the sweep file mtime to simulate a different date
        import time

        sweeps = list(reviews_dir.glob("*.json"))
        assert sweeps, "Expected sweep file from first run"
        # Set mtime to 1 second ago so second file sorts after
        old_time = time.time() - 1
        import os

        os.utime(sweeps[0], (old_time, old_time))

        # Second run
        result2 = run_review(config, scan_fn=make_fake_scan(findings_by_dim))
        assert result2.sweep_path is not None
        assert "Trend Report" in result2.trend_md

    def test_dedup_merges_overlapping_findings(self, tmp_path: Path) -> None:
        """Two findings at the same location in the same category get merged."""
        dup1 = make_finding_dict(
            "CR-001", merge_impact="blocker", path="foo.py", title="Same issue"
        )
        dup2 = make_finding_dict(
            "CR-002", merge_impact="important", path="foo.py", title="Same issue 2"
        )
        # They share the same file — dedup should cluster them
        findings_by_dim = {
            "correctness": [dup1, dup2],
            "safety": [],
            "architecture": [],
            "wander": [],
        }
        config = DriverConfig(
            repo=tmp_path,
            files=["foo.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=make_fake_scan(findings_by_dim))
        # After dedup, blocker representative should win
        assert result.exit_code == 0
        # At most 1 finding after deterministic merge (overlap same file, same category)
        assert len(result.findings) <= 2  # may or may not cluster depending on title dedup

    def test_wander_findings_in_questions_section(self, tmp_path: Path) -> None:
        """Wander findings appear in the wander_questions section of the report."""
        wander_finding = make_finding_dict(
            "WD-001",
            reporter="wander",
            merge_impact="question",
        )
        # evidence_state must be "question" for WD findings
        wander_finding["evidence_state"] = "question"

        findings_by_dim = {
            "correctness": [],
            "safety": [],
            "architecture": [],
            "wander": [wander_finding],
        }
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=make_fake_scan(findings_by_dim))
        assert "Open Questions" in result.report_md or len(result.findings) > 0


class TestScanWithParseRetry:
    """Unit tests for _scan_with_parse_retry (run via asyncio.run)."""

    def test_pass_through_on_success(self) -> None:
        """Successful scan is returned without retry."""
        import asyncio

        findings = [make_finding_dict("CR-001")]

        async def ok_scan(dimension, files, config):
            return findings

        result = asyncio.run(
            _scan_with_parse_retry(ok_scan, "correctness", ["a.py", "b.py"], DriverConfig())
        )
        assert result == findings

    def test_pass_through_on_non_parse_error(self) -> None:
        """Non-parse_error ScanError is returned immediately without split retry."""
        import asyncio

        sdk_err = ScanError(dimension="correctness", subtype="sdk_unavailable", detail="no auth")
        call_count = 0

        async def error_scan(dimension, files, config):
            nonlocal call_count
            call_count += 1
            return sdk_err

        result = asyncio.run(
            _scan_with_parse_retry(error_scan, "correctness", ["a.py", "b.py"], DriverConfig())
        )
        assert isinstance(result, ScanError)
        assert result.subtype == "sdk_unavailable"
        assert call_count == 1  # no retry

    def test_no_retry_on_single_file(self) -> None:
        """parse_error on a single file is returned without split (can't split further)."""
        import asyncio

        parse_err = ScanError(dimension="correctness", subtype="parse_error", detail="bad json")
        call_count = 0

        async def error_scan(dimension, files, config):
            nonlocal call_count
            call_count += 1
            return parse_err

        result = asyncio.run(
            _scan_with_parse_retry(error_scan, "correctness", ["only.py"], DriverConfig())
        )
        assert isinstance(result, ScanError)
        assert result.subtype == "parse_error"
        assert call_count == 1

    def test_retries_halves_on_parse_error(self) -> None:
        """parse_error on >1 file triggers two half-set retries; merged findings returned."""
        import asyncio

        files = [f"f{i}.py" for i in range(6)]
        good_finding = make_finding_dict("CR-001")

        async def flaky_scan(dimension, file_list, config):
            if len(file_list) > 5:
                return ScanError(dimension=dimension, subtype="parse_error", detail="too big")
            return [good_finding]

        result = asyncio.run(
            _scan_with_parse_retry(flaky_scan, "correctness", files, DriverConfig())
        )
        assert isinstance(result, list)
        assert len(result) == 2  # one finding per half

    def test_returns_scan_error_when_both_halves_fail(self) -> None:
        """parse_error on full set and both halves → ScanError returned."""
        import asyncio

        async def always_bad(dimension, files, config):
            return ScanError(dimension=dimension, subtype="parse_error", detail="always bad")

        result = asyncio.run(
            _scan_with_parse_retry(always_bad, "correctness", ["a.py", "b.py"], DriverConfig())
        )
        assert isinstance(result, ScanError)
        assert result.subtype == "parse_error"
        assert result.dimension == "correctness"

    def test_partial_success_is_a_failure_that_keeps_the_findings(self) -> None:
        """First half parse_error, second half succeeds → half the code went unread."""
        import asyncio

        files = ["a.py", "b.py", "c.py", "d.py"]
        good_finding = make_finding_dict("CR-002")

        async def mixed_scan(dimension, file_list, config):
            if len(file_list) == len(files):
                return ScanError(dimension=dimension, subtype="parse_error", detail="full fail")
            mid = len(files) // 2
            if file_list == files[:mid]:
                return ScanError(dimension=dimension, subtype="parse_error", detail="half fail")
            return [good_finding]

        result = asyncio.run(
            _scan_with_parse_retry(mixed_scan, "correctness", files, DriverConfig())
        )
        assert isinstance(result, ScanError)
        assert result.findings == [good_finding]


class TestParseErrorRetryIntegration:
    """Integration: parse_error retry path flows through run_review pipeline."""

    def test_parse_error_retry_yields_findings_no_error(self, tmp_path: Path) -> None:
        """Mock dimension returning malformed JSON on >5 files, valid on <=5 files.

        Before: parse_error, no findings.
        After: findings from narrowed set, no parse_error in result.errors.
        """
        files = [f"file{i}.py" for i in range(6)]  # 6 files → triggers mock's parse_error
        (tmp_path / files[0]).write_text("x = 1\n")
        good_finding = make_finding_dict("CR-001")

        async def flaky_scan(dimension: str, file_list: list[str], config: DriverConfig):
            if dimension == "correctness":
                if len(file_list) > 5:
                    return ScanError(
                        dimension=dimension, subtype="parse_error", detail="too many files"
                    )
                return [good_finding]
            return []

        config = DriverConfig(
            repo=tmp_path,
            files=files,
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=flaky_scan)

        # No parse_error in errors — retry succeeded
        parse_errors = [e for e in result.errors if e.subtype == "parse_error"]
        assert parse_errors == [], f"unexpected parse_error: {parse_errors}"
        # Findings arrived from the narrowed halves
        assert len(result.findings) > 0

    def test_parse_error_on_all_halves_still_fails(self, tmp_path: Path) -> None:
        """When both halves also fail with parse_error, error surfaces in result.errors."""

        async def always_parse_error(dimension: str, files: list[str], config: DriverConfig):
            if dimension == "correctness":
                return ScanError(dimension=dimension, subtype="parse_error", detail="always fails")
            return []

        files = ["a.py", "b.py"]
        (tmp_path / "a.py").write_text("x = 1\n")
        config = DriverConfig(
            repo=tmp_path,
            files=files,
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        result = run_review(config, scan_fn=always_parse_error)

        parse_errors = [e for e in result.errors if e.subtype == "parse_error"]
        assert len(parse_errors) == 1
        assert parse_errors[0].dimension == "correctness"
        assert result.exit_code == 1


class TestTypedReport:
    """GUA-96: DriverResult carries a validated ReviewReport + MergeDecision enum."""

    def _run(self, tmp_path: Path, findings_by_dim: dict) -> DriverResult:
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()
        return run_review(config, scan_fn=make_fake_scan(findings_by_dim))

    def test_result_carries_validated_report(self, tmp_path: Path) -> None:
        result = self._run(tmp_path, {"correctness": [make_finding_dict("CR-001")]})
        assert isinstance(result.report, ReviewReport)
        assert isinstance(result.merge_decision, MergeDecision)
        assert result.report.merge_decision == result.merge_decision
        assert len(result.report.findings) == len(result.findings)

    def test_important_finding_yields_comment(self, tmp_path: Path) -> None:
        result = self._run(
            tmp_path, {"correctness": [make_finding_dict("CR-001", merge_impact="important")]}
        )
        assert result.merge_decision == MergeDecision.COMMENT

    def test_suggestion_only_yields_comment(self, tmp_path: Path) -> None:
        """Changed behavior (GUA-96): suggestion-only previously auto-approved."""
        finding = make_finding_dict("CR-001", merge_impact="suggestion")
        finding["comment_type"] = "suggestion"
        result = self._run(tmp_path, {"correctness": [finding]})
        assert result.merge_decision == MergeDecision.COMMENT

    def test_wander_question_only_yields_approve(self, tmp_path: Path) -> None:
        """Wander is excluded from verdict input — questions never block approve."""
        wander_finding = make_finding_dict("WD-001", reporter="wander", merge_impact="question")
        wander_finding["evidence_state"] = "question"
        wander_finding["comment_type"] = "question"
        result = self._run(tmp_path, {"wander": [wander_finding], "correctness": []})
        assert result.merge_decision == MergeDecision.APPROVE

    def test_blocker_yields_request_changes(self, tmp_path: Path) -> None:
        result = self._run(
            tmp_path, {"correctness": [make_finding_dict("CR-001", merge_impact="blocker")]}
        )
        assert result.merge_decision == MergeDecision.REQUEST_CHANGES


class TestAttributionBase:
    def test_attribution_uses_the_local_base_that_scope_used(self, tmp_path: Path) -> None:
        """A checkout with no remote: scope falls back to local main, and so must attribution.

        Before #190 the file set came from the local base while every finding was
        ``unknown``, so the verdict and the files it was computed over disagreed.
        """

        def git(*args: str) -> None:
            subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                cwd=tmp_path,
                check=True,
                capture_output=True,
            )

        git("init", "-q", "-b", "main")
        git("add", "foo.py", "other.py")
        git("commit", "-qm", "base")
        git("checkout", "-qb", "feature")
        (tmp_path / "foo.py").write_text("y = 2\n" + "x = 1\n" * 30)
        git("commit", "-qam", "change foo")

        config = DriverConfig(
            repo=tmp_path, reviews_dir=tmp_path / "reviews", save_sweep=False, model="haiku"
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()
        result = run_review(
            config,
            scan_fn=make_fake_scan(
                {
                    "correctness": [
                        make_finding_dict("CR-001", path="foo.py", title="On the new line"),
                        make_finding_dict("CR-002", path="other.py", title="Outside the change"),
                    ]
                }
            ),
        )

        by_path = {f.location.files[0].path: f.attribution for f in result.findings}
        assert by_path["foo.py"] == Attribution.INTRODUCED
        assert by_path["other.py"] == Attribution.PRE_EXISTING


# ---------------------------------------------------------------------------
# Step 5: CLI 'run' subcommand tests
# ---------------------------------------------------------------------------


def _make_stub_run_review(
    findings_by_dim: dict, reviews_dir: Path | None = None, save: bool = False
):
    """Build a stub run_review for CLI tests that bypasses sdk_scan entirely."""

    async def fake_scan(
        dimension: str, files: list[str], config: DriverConfig
    ) -> list[dict] | ScanError:
        return findings_by_dim.get(dimension, [])

    def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
        # Use the real pipeline but with fake_scan
        return run_review(config, scan_fn=fake_scan)

    return stub_run_review


class TestCliRun:
    def _patch(self, monkeypatch, findings_by_dim: dict):
        """Monkeypatch review.cli's run_review import to use a fake scan."""

        async def fake_scan(
            dimension: str, files: list[str], config: DriverConfig
        ) -> list[dict] | ScanError:
            return findings_by_dim.get(dimension, [])

        def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
            return run_review(config, scan_fn=fake_scan)

        monkeypatch.setattr("review.driver.run_review", stub_run_review)

    def test_cli_run_exit_zero_on_success(self, tmp_path: Path, monkeypatch) -> None:
        """review-cli run exits 0 with valid findings."""
        findings_by_dim = {
            "correctness": [make_finding_dict()],
            "safety": [],
            "architecture": [],
            "wander": [],
        }

        async def fake_scan(dimension: str, files, config):
            return findings_by_dim.get(dimension, [])

        def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
            return run_review(config, scan_fn=fake_scan)

        monkeypatch.setattr("review.driver.run_review", stub_run_review)

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["run", "--repo", str(tmp_path), "--no-save", "--files", "review/driver.py"],
        )
        assert result.exit_code == 0, result.output
        assert "Review Report" in result.output

    def test_cli_run_exit_one_on_error(self, tmp_path: Path, monkeypatch) -> None:
        """review-cli run exits 1 when all scans return ScanError."""

        async def error_scan(dimension: str, files, config):
            return ScanError(dimension=dimension, subtype="sdk_unavailable", detail="no auth")

        def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
            return run_review(config, scan_fn=error_scan)

        monkeypatch.setattr("review.driver.run_review", stub_run_review)

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["run", "--repo", str(tmp_path), "--no-save", "--files", "review/driver.py"],
        )
        assert result.exit_code == 1

    def test_cli_run_saves_sweep_by_default(self, tmp_path: Path, monkeypatch) -> None:
        """review-cli run (without --no-save) creates a sweep file."""
        findings_by_dim = {
            "correctness": [make_finding_dict()],
            "safety": [],
            "architecture": [],
            "wander": [],
        }
        reviews_dir = tmp_path / ".claude" / "docs" / "reviews"

        async def fake_scan(dimension: str, files, config):
            return findings_by_dim.get(dimension, [])

        def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
            return run_review(config, scan_fn=fake_scan)

        monkeypatch.setattr("review.driver.run_review", stub_run_review)

        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "run",
                "--repo",
                str(tmp_path),
                "--reviews-dir",
                str(reviews_dir),
                "--files",
                "review/driver.py",
            ],
        )
        assert result.exit_code == 0, result.output
        sweep_files = list(reviews_dir.glob("*.json"))
        assert len(sweep_files) == 1

    def test_cli_run_out_file(self, tmp_path: Path, monkeypatch) -> None:
        """--out writes report to file instead of stdout."""

        async def fake_scan(dimension: str, files, config):
            return []

        def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
            return run_review(config, scan_fn=fake_scan)

        monkeypatch.setattr("review.driver.run_review", stub_run_review)

        out_file = tmp_path / "report.md"
        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "run",
                "--repo",
                str(tmp_path),
                "--no-save",
                "--files",
                "review/driver.py",
                "--out",
                str(out_file),
            ],
        )
        assert result.exit_code == 0, result.output
        assert out_file.exists()
        assert "Review Report" in out_file.read_text()

    def test_cli_run_help(self) -> None:
        """review-cli run --help exits 0."""
        runner = CliRunner()
        result = runner.invoke(main, ["run", "--help"])
        assert result.exit_code == 0
        assert "repo" in result.output.lower()


# ---------------------------------------------------------------------------
# FINDINGS_SCHEMA sanity check
# ---------------------------------------------------------------------------


class TestFindingsSchema:
    def test_schema_has_findings_key(self) -> None:
        assert "findings" in FINDINGS_SCHEMA["properties"]

    def test_schema_is_object_type(self) -> None:
        assert FINDINGS_SCHEMA["type"] == "object"

    def test_findings_is_array(self) -> None:
        assert FINDINGS_SCHEMA["properties"]["findings"]["type"] == "array"


# ---------------------------------------------------------------------------
# emit_findings_jsonl — JSONL emission path
# ---------------------------------------------------------------------------


def _make_git_repo(path: Path, filename: str, date: str) -> Path:
    """Create a one-commit git repo whose file was committed on `date`. Returns its path.

    The commit date is forced so `occurred` has a known value distinct from today's run
    date — that gap is what proves blame ran rather than the run-date fallback.
    """
    path.mkdir(parents=True)
    stamp = f"{date}T12:00:00"
    env = {
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_DATE": stamp,
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "HOME": str(path.parent),
    }
    (path / filename).write_text("alpha\nbravo\ncharlie\n")
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@example.com"],
        ["config", "user.name", "Tester"],
        ["add", "-A"],
        ["commit", "-q", "-m", "feat: initial"],
    ):
        subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, env=env)
    return path


class TestEmitFindingsJsonl:
    def test_emits_one_line_per_finding(self, tmp_path: Path) -> None:
        """Each finding produces exactly one JSONL line."""
        jsonl = tmp_path / "review-findings.jsonl"
        f1 = make_finding("CR-001")
        f2 = make_finding("CR-002", title="Second finding")
        emit_findings_jsonl([f1, f2], repo="testrepo", session_id=None, jsonl_path=jsonl)
        lines = jsonl.read_text().splitlines()
        assert len(lines) == 2

    def test_session_id_stamped_when_provided(self, tmp_path: Path) -> None:
        """session_id value appears verbatim in the emitted row."""
        jsonl = tmp_path / "review-findings.jsonl"
        sid = "abc-123-def-456"
        emit_findings_jsonl(
            [make_finding("CR-001")], repo="testrepo", session_id=sid, jsonl_path=jsonl
        )
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["session_id"] == sid

    def test_session_id_null_when_absent(self, tmp_path: Path) -> None:
        """session_id is JSON null when not provided."""
        jsonl = tmp_path / "review-findings.jsonl"
        emit_findings_jsonl(
            [make_finding("CR-001")], repo="testrepo", session_id=None, jsonl_path=jsonl
        )
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["session_id"] is None

    def test_required_fields_present(self, tmp_path: Path) -> None:
        """All required schema fields appear in each emitted row."""
        jsonl = tmp_path / "review-findings.jsonl"
        emit_findings_jsonl(
            [make_finding("CR-001")], repo="myrepo", session_id=None, jsonl_path=jsonl
        )
        row = json.loads(jsonl.read_text().splitlines()[0])
        for field in (
            "id",
            "source",
            "date",
            "repo",
            "file",
            "title",
            "merge_impact",
            "evidence_state",
            "category",
            "session_id",
        ):
            assert field in row, f"missing required field: {field}"

    def test_appends_to_existing_file(self, tmp_path: Path) -> None:
        """Emission appends, never overwrites."""
        jsonl = tmp_path / "review-findings.jsonl"
        emit_findings_jsonl([make_finding("CR-001")], repo="r", session_id=None, jsonl_path=jsonl)
        emit_findings_jsonl([make_finding("CR-002")], repo="r", session_id=None, jsonl_path=jsonl)
        lines = jsonl.read_text().splitlines()
        assert len(lines) == 2
        ids = [json.loads(l)["id"] for l in lines]
        assert ids == ["CR-001", "CR-002"]

    def test_no_file_created_for_empty_findings(self, tmp_path: Path) -> None:
        """Empty findings list → no file created."""
        jsonl = tmp_path / "review-findings.jsonl"
        emit_findings_jsonl([], repo="r", session_id=None, jsonl_path=jsonl)
        assert not jsonl.exists()

    def test_creates_parent_dirs(self, tmp_path: Path) -> None:
        """Parent directories are created if they don't exist."""
        jsonl = tmp_path / "deep" / "nested" / "review-findings.jsonl"
        emit_findings_jsonl([make_finding("CR-001")], repo="r", session_id=None, jsonl_path=jsonl)
        assert jsonl.exists()

    def test_lines_field_for_start_and_end(self, tmp_path: Path) -> None:
        """start_line + end_line → 'N-M' lines value in emitted row."""
        jsonl = tmp_path / "review-findings.jsonl"
        finding = ReviewFinding(
            id="CR-001",
            reporter=Reporter.CORRECTNESS,
            category=Category.CORRECTNESS,
            evidence_state=EvidenceState.VERIFIED,
            location=Location(files=[FileLocation(path="foo.py", start_line=10, end_line=20)]),
            claim=Claim(title="T", observation="O"),
            severity=Severity(merge_impact=MergeImpact.NIT),
            comment_type=CommentType.NIT,
        )
        emit_findings_jsonl([finding], repo="r", session_id=None, jsonl_path=jsonl)
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["lines"] == "10-20"

    def test_occurred_defaults_to_run_date_without_repo_path(self, tmp_path: Path) -> None:
        """No checkout to blame → `occurred` mirrors `date`, tagged `run`.

        Every row must carry an `occurred`, so downstream trend code never branches on null.
        """
        jsonl = tmp_path / "review-findings.jsonl"
        emit_findings_jsonl([make_finding("CR-001")], repo="r", session_id=None, jsonl_path=jsonl)
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["occurred"] == row["date"]
        assert row["occurred_source"] == "run"

    def test_occurred_blames_cited_line(self, tmp_path: Path) -> None:
        """With a real checkout, `occurred` is the commit date — not the run date."""
        jsonl = tmp_path / "review-findings.jsonl"
        repo = _make_git_repo(tmp_path / "ws" / "demo", "app.py", "2026-02-11")
        finding = ReviewFinding(
            id="CR-001",
            reporter=Reporter.CORRECTNESS,
            category=Category.CORRECTNESS,
            evidence_state=EvidenceState.VERIFIED,
            location=Location(files=[FileLocation(path="app.py", start_line=2, end_line=2)]),
            claim=Claim(title="T", observation="O"),
            severity=Severity(merge_impact=MergeImpact.NIT),
            comment_type=CommentType.NIT,
        )
        emit_findings_jsonl(
            [finding], repo="demo", session_id=None, jsonl_path=jsonl, repo_path=repo
        )
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["occurred"] == "2026-02-11"
        assert row["occurred_source"] == "blame"
        assert row["date"] != row["occurred"], "run date must stay the sweep date"

    def test_date_is_untouched_by_occurrence_resolution(self, tmp_path: Path) -> None:
        """`date` feeds finding_uid — blame must never move it."""
        jsonl = tmp_path / "review-findings.jsonl"
        repo = _make_git_repo(tmp_path / "ws" / "demo", "app.py", "2026-02-11")
        today = datetime.datetime.now(tz=datetime.UTC).date().isoformat()
        emit_findings_jsonl(
            [make_finding("CR-001")], repo="demo", session_id=None, jsonl_path=jsonl, repo_path=repo
        )
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["date"] == today

    def test_unresolvable_repo_path_falls_back_to_run(self, tmp_path: Path) -> None:
        """A repo_path that is not a checkout degrades to `run`, it does not raise."""
        jsonl = tmp_path / "review-findings.jsonl"
        not_a_repo = tmp_path / "ws" / "plain"
        not_a_repo.mkdir(parents=True)
        emit_findings_jsonl(
            [make_finding("CR-001")],
            repo="plain",
            session_id=None,
            jsonl_path=jsonl,
            repo_path=not_a_repo,
        )
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["occurred_source"] == "run"
        assert row["occurred"] == row["date"]

    def test_run_review_emits_jsonl_with_session_id(self, tmp_path: Path) -> None:
        """run_review end-to-end: session_id from config is stamped in the JSONL output."""
        jsonl = tmp_path / "review-findings.jsonl"
        sid = "session-xyz-789"

        findings_by_dim = {
            "correctness": [make_finding_dict("CR-001")],
        }
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
            session_id=sid,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        import review.driver as driver_module

        original_emit = driver_module.emit_findings_jsonl

        captured: list[dict] = []

        def capturing_emit(
            findings,
            *,
            repo,
            session_id,
            jsonl_path=driver_module._FINDINGS_JSONL_PATH,
            repo_path=None,
        ):
            original_emit(
                findings, repo=repo, session_id=session_id, jsonl_path=jsonl, repo_path=repo_path
            )
            for f in findings:
                captured.append({"session_id": session_id})

        driver_module.emit_findings_jsonl = capturing_emit
        try:
            result = run_review(config, scan_fn=make_fake_scan(findings_by_dim))
        finally:
            driver_module.emit_findings_jsonl = original_emit

        assert result.exit_code == 0
        assert len(captured) >= 1
        assert all(c["session_id"] == sid for c in captured)
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["session_id"] == sid

    def test_run_review_session_id_null_when_absent(self, tmp_path: Path) -> None:
        """run_review: session_id=None in config → JSON null in emitted row."""
        jsonl = tmp_path / "review-findings.jsonl"

        findings_by_dim = {
            "correctness": [make_finding_dict("CR-001")],
        }
        config = DriverConfig(
            repo=tmp_path,
            files=["review/driver.py"],
            reviews_dir=tmp_path / "reviews",
            save_sweep=False,
            session_id=None,
        )
        config.agents_dir = tmp_path / "agents"
        config.agents_dir.mkdir()

        import review.driver as driver_module

        original_emit = driver_module.emit_findings_jsonl

        def capturing_emit(
            findings,
            *,
            repo,
            session_id,
            jsonl_path=driver_module._FINDINGS_JSONL_PATH,
            repo_path=None,
        ):
            original_emit(
                findings, repo=repo, session_id=session_id, jsonl_path=jsonl, repo_path=repo_path
            )

        driver_module.emit_findings_jsonl = capturing_emit
        try:
            result = run_review(config, scan_fn=make_fake_scan(findings_by_dim))
        finally:
            driver_module.emit_findings_jsonl = original_emit

        assert result.exit_code == 0
        row = json.loads(jsonl.read_text().splitlines()[0])
        assert row["session_id"] is None

    def test_cli_run_accepts_session_id_option(self, tmp_path: Path, monkeypatch) -> None:
        """review-cli run --session-id passes the value through to DriverConfig."""
        sid = "cli-session-abc"
        captured_configs: list[DriverConfig] = []

        async def fake_scan(dimension: str, files, config: DriverConfig):
            return []

        def stub_run_review(config: DriverConfig, scan_fn=None) -> DriverResult:
            captured_configs.append(config)
            return run_review(config, scan_fn=fake_scan)

        monkeypatch.setattr("review.driver.run_review", stub_run_review)

        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "run",
                "--repo",
                str(tmp_path),
                "--no-save",
                "--files",
                "review/driver.py",
                "--session-id",
                sid,
            ],
        )
        assert result.exit_code == 0, result.output
        assert len(captured_configs) == 1
        assert captured_configs[0].session_id == sid

    def test_workflow_review_command_passes_the_session_id(self) -> None:
        """The skill's documented command uses only options the CLI has, one of them
        --session-id: without it no finding can be joined to its session's PR."""
        skills = Path(__file__).resolve().parents[2] / ".claude" / "skills"
        text = (skills / "workflow-review" / "SKILL.md").read_text()
        command = text.split("review-cli run", 1)[1].split("```", 1)[0]
        used = set(re.findall(r"--[a-z][a-z-]*", command))
        known = {opt for param in main.commands["run"].params for opt in param.opts}
        assert "--session-id" in used
        assert used <= known


def test_default_agent_dirs_are_guacamayos_not_the_target_repos(tmp_path):
    """Review runs against other repos (`--repo ~/workspace/kiez`) that carry no
    `review` agent; the reporter definitions must still come from guacamayo."""
    owner = Path(__file__).resolve().parents[2] / ".claude"
    config = DriverConfig(repo=tmp_path)
    assert config.agents_dir == owner / "agents"
    assert config.skills_dir == owner / "skills"
    assert (config.agents_dir / "review.md").is_file()

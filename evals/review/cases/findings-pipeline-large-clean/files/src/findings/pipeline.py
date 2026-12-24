"""Run every stage in order and return what happened."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .attribute import attribute_all
from .cleanup import CleanupResult, Runner, delete_review_branch, run_git
from .dedupe import dedupe
from .models import Finding, ReviewRun
from .rank import rank
from .registry import REGISTRY, Registry
from .report import render, write_report
from .validate import Rejection, validate_all


@dataclass(frozen=True)
class PipelineResult:
    findings: list[Finding]
    rejected: list[Rejection]
    report_path: Path
    cleanup: CleanupResult


def run_pipeline(
    raws: Iterable[Mapping[str, Any]],
    run: ReviewRun,
    out_dir: Path,
    registry: Registry = REGISTRY,
    runner: Runner = run_git,
) -> PipelineResult:
    valid, rejected = validate_all(raws, registry)
    findings = rank(dedupe(attribute_all(valid, registry)))

    report_path = out_dir / "report.md"
    write_report(report_path, render(findings, registry, rejected))

    # The branch goes only after the report exists, so a failed write loses nothing.
    cleanup = delete_review_branch(run, runner)
    return PipelineResult(findings, rejected, report_path, cleanup)

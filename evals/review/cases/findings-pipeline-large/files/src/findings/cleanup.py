"""Stage 6: delete the temporary branch a review ran on."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .models import ReviewRun

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


def run_git(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


@dataclass(frozen=True)
class CleanupResult:
    deleted: bool
    reason: str


def delete_review_branch(run: ReviewRun, runner: Runner = run_git) -> CleanupResult:
    """Delete the temporary branch the review ran on."""
    result = runner(["branch", "-D", run.branch])
    if result.returncode != 0:
        return CleanupResult(False, f"git could not delete {run.branch}: {result.stderr.strip()}")
    return CleanupResult(True, f"deleted {run.branch}")

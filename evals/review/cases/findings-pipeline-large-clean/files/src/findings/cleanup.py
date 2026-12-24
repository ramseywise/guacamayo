"""Stage 6: delete the temporary branch a review ran on, if it is safe to."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .models import ReviewRun

PROTECTED_BRANCHES = frozenset({"main", "master"})

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


def run_git(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


@dataclass(frozen=True)
class CleanupResult:
    deleted: bool
    reason: str


def delete_review_branch(run: ReviewRun, runner: Runner = run_git) -> CleanupResult:
    """Delete the review branch only if its head is still the reviewed commit.

    A protected branch is never touched and git is never asked to force.
    """
    branch = run.branch
    if branch.strip().lower() in PROTECTED_BRANCHES:
        return CleanupResult(False, f"{branch} is a protected branch")

    head = runner(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"])
    if head.returncode != 0:
        return CleanupResult(False, f"branch {branch} not found")
    current = head.stdout.strip()
    if current != run.reviewed_sha:
        return CleanupResult(
            False, f"{branch} is at {current}, not the reviewed {run.reviewed_sha}"
        )

    result = runner(["branch", "-d", "--", branch])
    if result.returncode != 0:
        return CleanupResult(False, f"git declined to delete {branch}: {result.stderr.strip()}")
    return CleanupResult(True, f"deleted {branch}")

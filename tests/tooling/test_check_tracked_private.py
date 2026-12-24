"""src/tools/check_tracked_private.sh: the CI copy of the local-only pre-commit hooks."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "src" / "tools" / "check_tracked_private.sh"


def _repo(tmp_path: Path, *names: str) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n")
    # -f: these paths are git-ignored in a real checkout, and a forced add is the case.
    subprocess.run(["git", "-C", str(tmp_path), "add", "-f", *names], check=True)
    return tmp_path


def _run(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), str(repo)], capture_output=True, text=True, check=False
    )


def test_allowed_paths_pass(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path, ".sounding/queue.md", ".sounding/refs/python.md", ".env.example", "src/a.py"
    )
    out = _run(repo)
    assert out.returncode == 0, out.stderr


@pytest.mark.parametrize(
    "name",
    [
        ".sounding/sounding.md",
        ".sounding/queue.md.bak",
        ".sounding/context-dashboard.html",
        ".sounding/reviews/2026-12-24/REPORT.md",
        ".env",
        ".env.local",
        "sub/.env",
        ".claude/docs/plans/a-plan.md",
        ".claude/docs/reviews/a-review.md",
    ],
)
def test_local_only_path_fails_and_is_named(tmp_path: Path, name: str) -> None:
    out = _run(_repo(tmp_path, ".sounding/queue.md", name))
    assert out.returncode == 1
    assert name in out.stderr


def test_this_repo_is_clean() -> None:
    out = _run(SCRIPT.parents[1])
    assert out.returncode == 0, out.stderr

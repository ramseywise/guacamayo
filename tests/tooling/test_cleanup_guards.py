"""The cleanup paths must not remove live work (#190).

`make clean-worktrees` and the worktree-cleanup hook both used to be able to remove a
worktree an agent was still using.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "worktree-cleanup.sh"
ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=ENV)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-qm", "init")
    return repo


def _worktree(repo: Path, rel: str, *, dirty: bool) -> Path:
    path = repo / rel
    _git(repo, "worktree", "add", "-q", "-b", path.name, str(path))
    if dirty:
        (path / "wip.txt").write_text("work in progress\n")
    return path


def _clean_worktrees(repo: Path) -> str:
    out = subprocess.run(
        ["make", "-f", str(ROOT / "Makefile"), "clean-worktrees"],
        cwd=repo, capture_output=True, text=True, check=False, env=ENV,
    )  # fmt: skip
    return out.stdout + out.stderr


def _hook(repo: Path, **env: str) -> str:
    out = subprocess.run(
        ["bash", str(HOOK)], cwd=repo, capture_output=True, text=True, check=True,
        env={**ENV, **env},
    )  # fmt: skip
    return out.stdout


def test_clean_worktrees_keeps_a_dirty_worktree_and_removes_a_clean_one(repo: Path) -> None:
    dirty = _worktree(repo, ".worktrees/agent-dirty", dirty=True)
    clean = _worktree(repo, ".worktrees/agent-clean", dirty=False)

    out = _clean_worktrees(repo)

    assert dirty.exists() and (dirty / "wip.txt").exists(), out
    assert not clean.exists(), out


def test_clean_worktrees_leaves_a_worktree_that_is_not_an_agents(repo: Path) -> None:
    mine = _worktree(repo, "../feature-checkout", dirty=False)

    out = _clean_worktrees(repo)

    assert mine.exists(), out


def test_no_cleanup_path_forces_a_removal() -> None:
    for path in (ROOT / "Makefile", HOOK):
        live = [
            line
            for line in path.read_text().splitlines()
            if "--force" in line and not line.lstrip().startswith("#")
        ]
        assert live == [], f"{path.name} forces a removal: {live}"


def test_hook_keeps_a_recent_clean_worktree(repo: Path) -> None:
    """SubagentStop fires for every agent: a clean worktree may be one still running."""
    wt = _worktree(repo, ".worktrees/agent-running", dirty=False)

    out = _hook(repo)

    assert wt.exists(), out
    assert "recent" in out


def test_hook_removes_an_old_clean_worktree_and_keeps_a_dirty_one(repo: Path) -> None:
    clean = _worktree(repo, ".worktrees/agent-done", dirty=False)
    dirty = _worktree(repo, ".worktrees/agent-wip", dirty=True)

    out = _hook(repo, WORKTREE_MIN_AGE_MINS="0")

    assert not clean.exists(), out
    assert dirty.exists(), out


def test_hygiene_reports_every_branch_delete() -> None:
    """Each `git push --delete` in hygiene.sh prints its result; none is silenced (#190)."""
    lines = [
        line
        for line in (ROOT / "src" / "tools" / "hygiene.sh").read_text().splitlines()
        if "push origin --delete" in line and not line.lstrip().startswith("#")
    ]
    assert len(lines) == 2  # the merged-PR path and the empty-branch path
    for line in lines:
        assert "/dev/null" not in line and "|| true" not in line, line

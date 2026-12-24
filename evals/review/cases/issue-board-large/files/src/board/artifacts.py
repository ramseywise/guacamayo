"""Count the work artifacts kept on disk for an issue."""

from __future__ import annotations

from pathlib import Path

from board.registry import Repo

ARTIFACTS_DIR = Path("docs/plans")


def count_artifacts(repo: Repo, number: int) -> int:
    """Number of files named `<number>-*` in the repository's artifacts directory."""
    directory = repo.path / ARTIFACTS_DIR
    return sum(1 for path in directory.glob(f"{number}-*") if path.is_file())

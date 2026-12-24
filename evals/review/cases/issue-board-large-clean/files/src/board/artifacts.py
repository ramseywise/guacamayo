"""Count the work artifacts kept on disk for an issue."""

from __future__ import annotations

from pathlib import Path

from board.registry import Repo

ARTIFACTS_DIR = Path("docs/plans")


def count_artifacts(repo: Repo, number: int) -> int | None:
    """Number of files named `<number>-*` in the repository's artifacts directory.

    None when the directory does not exist: that is unknown, not zero.
    """
    directory = repo.path / ARTIFACTS_DIR
    if not directory.is_dir():
        return None
    return sum(1 for path in directory.glob(f"{number}-*") if path.is_file())

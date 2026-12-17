"""Check that findings point at code that exists.

A model can cite a file or line it never opened. Such a finding must neither block a merge
nor vanish: the driver sets it aside and lists it in the report.
"""

from __future__ import annotations

import os
from pathlib import Path

from review.schemas.models import FileLocation, ReviewFinding


def _resolve_location(repo: Path, location: FileLocation) -> FileLocation | None:
    """The location with a clean repo-relative path, or None if it isn't real."""
    name = location.path
    if os.path.isabs(name):
        name = os.path.relpath(os.path.realpath(name), repo)
    name = os.path.normpath(name)
    target = repo / name
    # Resolving follows `..` and symlinks, so neither can point outside the checkout.
    if not target.resolve().is_relative_to(repo) or not target.exists():
        return None
    if location.start_line is not None:
        if not target.is_file():
            return None
        line_count = len(target.read_bytes().splitlines())
        if not 1 <= location.start_line <= max(1, line_count):
            return None
    return location.model_copy(update={"path": name})


def split_by_location(
    findings: list[ReviewFinding], repo: Path
) -> tuple[list[ReviewFinding], list[ReviewFinding]]:
    """Split into (kept, rejected).

    A finding is rejected when it cites files and none of them is real. One that mixes
    real and invented files keeps the real ones; one that cites no file is kept.
    """
    repo = repo.resolve()
    kept: list[ReviewFinding] = []
    rejected: list[ReviewFinding] = []
    for finding in findings:
        cited = finding.location.files
        real = [loc for loc in (_resolve_location(repo, f) for f in cited) if loc is not None]
        if cited and not real:
            rejected.append(finding)
            continue
        location = finding.location.model_copy(update={"files": real})
        kept.append(finding.model_copy(update={"location": location}))
    return kept, rejected

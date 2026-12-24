"""Stage 3: drop findings that repeat one another."""

from __future__ import annotations

from collections.abc import Iterable

from .models import Finding

NEARBY_LINES = 3


def near(a: Finding, b: Finding, window: int = NEARBY_LINES) -> bool:
    return a.file == b.file and abs(a.start_line - b.start_line) <= window


def dedupe(findings: Iterable[Finding]) -> list[Finding]:
    """Keep one finding per spot in a file, the first one seen."""
    kept: list[Finding] = []
    for finding in findings:
        if any(near(existing, finding) for existing in kept):
            continue
        kept.append(finding)
    return kept

"""Stage 3: merge findings that make the same claim."""

from __future__ import annotations

import re
from collections.abc import Iterable

from .models import Finding

_NOT_WORD = re.compile(r"[^\w\s]")
_SPACES = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Lower-case, drop punctuation and collapse runs of whitespace."""
    return _SPACES.sub(" ", _NOT_WORD.sub("", text.lower())).strip()


def same_claim(a: Finding, b: Finding) -> bool:
    return (
        a.file == b.file
        and a.start_line <= b.end_line
        and b.start_line <= a.end_line
        and normalise(a.title) == normalise(b.title)
        and normalise(a.category) == normalise(b.category)
    )


def dedupe(findings: Iterable[Finding]) -> list[Finding]:
    """Keep one finding per claim, the one with the highest severity.

    A merged finding stays where its claim was first seen.
    """
    kept: list[Finding] = []
    for finding in findings:
        for index, existing in enumerate(kept):
            if same_claim(existing, finding):
                if finding.severity > existing.severity:
                    kept[index] = finding
                break
        else:
            kept.append(finding)
    return kept

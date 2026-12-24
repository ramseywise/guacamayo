"""Stage 4: order findings for reading."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from .models import Finding, Severity


def rank(findings: Iterable[Finding]) -> list[Finding]:
    """Highest severity first, then file, line and id, so the order is stable."""
    return sorted(findings, key=lambda f: (-f.severity, f.file, f.start_line, f.id))


def severity_counts(findings: Iterable[Finding]) -> dict[Severity, int]:
    counts = Counter(f.severity for f in findings)
    return {severity: counts[severity] for severity in sorted(Severity, reverse=True)}

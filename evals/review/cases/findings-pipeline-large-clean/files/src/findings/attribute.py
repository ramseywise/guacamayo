"""Stage 2: credit each finding to the reviewer whose prefix its id carries."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from .models import UNKNOWN, Finding
from .registry import Registry


def attribute(finding: Finding, registry: Registry) -> Finding:
    reviewer = registry.by_prefix(finding.prefix)
    return replace(finding, reporter=reviewer.name if reviewer else UNKNOWN)


def attribute_all(findings: Iterable[Finding], registry: Registry) -> list[Finding]:
    return [attribute(finding, registry) for finding in findings]

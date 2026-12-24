"""Stage 5: render and write the markdown report."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from .models import UNKNOWN, Finding
from .rank import severity_counts
from .registry import Registry
from .validate import Rejection


def render(findings: Sequence[Finding], registry: Registry, rejected: Sequence[Rejection]) -> str:
    by_reporter = Counter(f.reporter for f in findings)
    lines = ["# Review report", "", f"Findings: {len(findings)}", f"Rejected: {len(rejected)}", ""]

    lines.append("## By reviewer")
    for reviewer in registry.reviewers:
        lines.append(f"- {reviewer.name}: {by_reporter[reviewer.name]}")
    if by_reporter[UNKNOWN]:
        lines.append(f"- {UNKNOWN}: {by_reporter[UNKNOWN]}")
    lines.append("")

    lines.append("## By severity")
    for severity, count in severity_counts(findings).items():
        lines.append(f"- {severity.name.lower()}: {count}")
    lines.append("")

    lines.append("## Findings")
    for f in findings:
        span = f"{f.start_line}" if f.end_line == f.start_line else f"{f.start_line}-{f.end_line}"
        lines.append(f"- [{f.severity.name.lower()}] {f.id} {f.file}:{span} {f.title} ({f.reporter})")
    lines.append("")

    if rejected:
        lines.append("## Rejected")
        for item in rejected:
            lines.append(f"- {item.raw_id}: {item.reason}")
        lines.append("")
    return "\n".join(lines)


def write_report(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

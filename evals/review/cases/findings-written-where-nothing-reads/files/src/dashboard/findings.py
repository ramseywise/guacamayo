"""The open-findings tile: every finding in the corpus that nobody has closed."""

import json
from pathlib import Path


def load_findings(telemetry_dir: Path) -> list[dict]:
    """Every finding in the corpus. No corpus yet means no findings."""
    path = telemetry_dir / "findings.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def open_findings_tile(telemetry_dir: Path) -> dict:
    """Counts for the tile: open findings in total and by where they came from."""
    open_rows = [row for row in load_findings(telemetry_dir) if row.get("status") != "closed"]
    by_source: dict[str, int] = {}
    for row in open_rows:
        source = row.get("source", "review")
        by_source[source] = by_source.get(source, 0) + 1
    return {"open": len(open_rows), "by_source": by_source}

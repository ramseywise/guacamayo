"""Where the weekly sweep keeps what it found."""

import json
from pathlib import Path

SWEEP_FINDINGS = "review-findings.jsonl"


def append_findings(telemetry_dir: Path, repo: str, findings: list[dict]) -> int:
    """Add this sweep's findings for one repo to the findings corpus, one JSON object a
    line, so the dashboard's open-findings tile counts them."""
    telemetry_dir.mkdir(parents=True, exist_ok=True)
    with (telemetry_dir / SWEEP_FINDINGS).open("a", encoding="utf-8") as handle:
        for finding in findings:
            handle.write(json.dumps({"repo": repo, "source": "sweep", **finding}) + "\n")
    return len(findings)

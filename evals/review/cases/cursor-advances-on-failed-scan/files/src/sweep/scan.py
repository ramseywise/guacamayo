"""Run the reviewer over the files changed between two commits."""

import subprocess
from dataclasses import dataclass, field

SCAN_TIMEOUT_SECONDS = 900


@dataclass
class ScanResult:
    findings: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def changed_files(repo: str, since: str, head: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", repo, "diff", "--name-only", f"{since}..{head}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in out.stdout.splitlines() if line]


def scan(repo: str, since: str, head: str, reviewer) -> ScanResult:
    """Review what changed. A reviewer that fails is recorded in `errors`, not raised:
    one broken repo must not stop the sweep of the others."""
    files = changed_files(repo, since, head)
    if not files:
        return ScanResult()
    try:
        return ScanResult(findings=reviewer.review(repo, files, timeout=SCAN_TIMEOUT_SECONDS))
    except TimeoutError:
        return ScanResult(errors=[f"review of {len(files)} files timed out"])
    except RuntimeError as exc:
        return ScanResult(errors=[f"reviewer failed: {exc}"])

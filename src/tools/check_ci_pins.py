"""Check the age of every commit-pinned `uses:` line in the GitHub workflows.

Usage: python3 src/tools/check_ci_pins.py [--today YYYY-MM-DD] [WORKFLOWS_DIR]

A workflow or action pinned to a commit cannot change under this repo unreviewed, and
nothing moves it forward either: the pin on the shared Python CI workflow was seven weeks
old before anyone looked (#190). Each such line must end with a comment that holds the
date the pin was taken, as in

    uses: owner/repo/.github/workflows/ci.yml@<40 hex>  # main, 2026-11-05

A pin with no date fails. A pin older than WARN_DAYS prints a GitHub warning; one older
than FAIL_DAYS fails, and the fix is to look at what changed upstream, move the pin and
its date, or keep the commit and move the date once the upstream changes have been read.
A tag pin (`@v7`) moves whenever its owner moves the tag, so whoever controls the tag
controls what runs here. Tags are allowed only for GitHub's own actions (`actions/*`,
`github/*`); any other action or reusable workflow on a tag fails (#201), and the fix is
to pin it to the commit the tag names today, with the tag and date in the comment:

    uses: astral-sh/setup-uv@<40 hex>  # v7.6.0, 2026-12-26

Dependabot moves such pins and rewrites the tag in the comment, but not the date: once a
pin is past WARN_DAYS, read what changed and move the date by hand.
"""

from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
WARN_DAYS = 90
FAIL_DAYS = 180

_PIN = re.compile(r"^\s*-?\s*uses:\s*(?P<target>\S+)@(?P<sha>[0-9a-f]{40})\b(?P<rest>.*)$")
_DATE = re.compile(r"#.*?(\d{4}-\d{2}-\d{2})")
_USES = re.compile(r"^\s*-?\s*uses:\s*['\"]?(?P<target>[^@\s'\"]+)@(?P<ref>[^\s'\"#]+)")
# Owners whose tags this repo trusts: GitHub's own. Everyone else is pinned to a commit.
TAG_OWNERS = frozenset({"actions", "github"})


def _tag_pinned_third_party(line: str) -> str | None:
    """The `owner/repo@ref` of a third-party `uses:` on a tag or branch, else None."""
    uses = _USES.match(line)
    if uses is None or re.fullmatch(r"[0-9a-f]{40}", uses["ref"]):
        return None
    target = uses["target"]
    if target.startswith(("./", "docker://")) or target.split("/", 1)[0] in TAG_OWNERS:
        return None
    return f"{target}@{uses['ref']}"


def check(workflows: Path, today: datetime.date) -> tuple[list[str], list[str]]:
    """Return (failures, warnings) for every `uses:` line under `workflows`."""
    failures: list[str] = []
    warnings: list[str] = []
    for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            tagged = _tag_pinned_third_party(line)
            if tagged is not None:
                failures.append(
                    f"{path.name}:{number}: {tagged} is a third-party action on a tag;"
                    " pin it to a commit with `# <tag>, YYYY-MM-DD`"
                )
                continue
            pin = _PIN.match(line)
            if pin is None:
                continue
            where = f"{path.name}:{number}: {pin['target']}@{pin['sha'][:10]}"
            dated = _DATE.search(pin["rest"])
            if dated is None:
                failures.append(f"{where} has no `# <ref>, YYYY-MM-DD` comment")
                continue
            try:
                taken = datetime.date.fromisoformat(dated[1])
            except ValueError:
                failures.append(f"{where} has a date that is not a date: {dated[1]}")
                continue
            age = (today - taken).days
            if age > FAIL_DAYS:
                failures.append(f"{where} was pinned {age} days ago (limit {FAIL_DAYS})")
            elif age > WARN_DAYS:
                warnings.append(f"{where} was pinned {age} days ago (fails past {FAIL_DAYS})")
    return failures, warnings


def main(argv: list[str]) -> int:
    today = datetime.datetime.now(tz=datetime.UTC).date()
    if argv[:1] == ["--today"]:
        if len(argv) < 2:
            print(__doc__, file=sys.stderr)
            return 2
        today = datetime.date.fromisoformat(argv[1])
        argv = argv[2:]
    workflows = Path(argv[0]) if argv else WORKFLOWS
    if not workflows.is_dir():
        print(f"no workflows folder at {workflows}", file=sys.stderr)
        return 2
    failures, warnings = check(workflows, today)
    for line in warnings:
        print(f"::warning::{line}")
    for line in failures:
        print(f"::error::{line}")
    if not failures:
        print(f"pins: ok, no third-party tag ({len(warnings)} commit pins past {WARN_DAYS} days)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

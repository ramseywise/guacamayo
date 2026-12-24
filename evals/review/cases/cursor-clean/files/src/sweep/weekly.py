"""Weekly sweep: review each repo from where the last clean review stopped."""

import json
from pathlib import Path

from sweep.scan import scan


def load_cursors(path: Path) -> dict[str, str]:
    return json.loads(path.read_text()) if path.exists() else {}


def save_cursors(path: Path, cursors: dict[str, str]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cursors, indent=2, sort_keys=True))
    tmp.replace(path)


def sweep(repos: dict[str, str], heads: dict[str, str], cursor_path: Path, reviewer) -> dict:
    """Review every repo and return its findings and errors by repo name.

    The cursor for a repo is the last commit known to be reviewed and clean. Anything after
    it is reviewed again next week, so a finding stays in the digest until it is fixed, and a
    review that failed is tried again.
    """
    cursors = load_cursors(cursor_path)
    report: dict[str, dict] = {}
    for name, path in repos.items():
        head = heads[name]
        since = cursors.get(name, head)
        result = scan(path, since, head, reviewer)
        report[name] = {"findings": result.findings, "errors": result.errors}
        if not result.findings and not result.errors:
            cursors[name] = head
    save_cursors(cursor_path, cursors)
    return report

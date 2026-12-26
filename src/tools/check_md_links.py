"""Find Markdown links that point at files this repo does not track.

Checks every tracked `.md` file. A link is broken when its target is not a tracked file
or folder, so a link to a git-ignored file fails here even though it opens on the
author's machine: a visitor's clone will not have it.

Not checked: Markdown files under the eval fixture folders (`evals/review/cases*/`), web links, `mailto:`, same-page `#anchors`, links inside code, and targets
that are templates (`<name>`, `{name}`, `$NAME`). Anchors on other files are not
resolved; only the file part is.

    uv run python src/tools/check_md_links.py

Exit codes: 0 clean, 1 findings, 2 the tool itself failed.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
EXIT_CLEAN, EXIT_FINDINGS, EXIT_FAILED = 0, 1, 2

_FENCE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_LINK = re.compile(r"\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_SKIP = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.\-]*:|#|//)")
_TEMPLATE = re.compile(r"[<>{}$*]|\.\.\.")
# Eval fixtures are copies of other trees (a past revision, a seeded project): their links
# point into that tree, not this one.
_FIXTURES = ("evals/review/cases/", "evals/review/cases-prs/")


def tracked_files(root: Path) -> set[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"git ls-files failed: {exc}") from exc
    return {name for name in out.split("\0") if name}


def link_targets(text: str) -> list[tuple[int, str]]:
    """(line number, target) for every link outside code."""
    found, fenced = [], False
    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        found += [(number, m.group(1)) for m in _LINK.finditer(_INLINE_CODE.sub("", line))]
    return found


def _normalise(path: PurePosixPath) -> str | None:
    """Collapse `..`; None when the path leaves the repo."""
    parts: list[str] = []
    for part in path.parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)


def broken_links(root: Path, tracked: set[str]) -> list[str]:
    folders = {parent.as_posix() for name in tracked for parent in PurePosixPath(name).parents}
    broken = []
    for name in sorted(n for n in tracked if n.endswith(".md") and not n.startswith(_FIXTURES)):
        text = (root / name).read_text(encoding="utf-8", errors="replace")
        for line, target in link_targets(text):
            if _SKIP.match(target) or _TEMPLATE.search(target):
                continue
            file_part = target.split("#", 1)[0].split("?", 1)[0]
            if not file_part:
                continue
            base = PurePosixPath() if file_part.startswith("/") else PurePosixPath(name).parent
            resolved = _normalise(base / file_part.lstrip("/"))
            if resolved is None or (resolved not in tracked and resolved not in folders):
                broken.append(f"{name}:{line}: {target}")
    return broken


def main() -> int:
    try:
        broken = broken_links(ROOT, tracked_files(ROOT))
    except (RuntimeError, OSError) as exc:
        print(f"md-links: failed: {exc}", file=sys.stderr)
        return EXIT_FAILED
    for row in broken:
        print(f"md-links: broken: {row}")
    if broken:
        print(f"md-links: {len(broken)} broken links")
        return EXIT_FINDINGS
    print("md-links: clean")
    return EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())

"""Is an issue ready to start? Decided from its body, with no model call (#208).

The four forms in `.github/ISSUE_TEMPLATE/` ask for **Files**, **Verify** and **Size**
beside the field that says when the work is done. GitHub writes each answer under a
`### <label>` heading, so the check reads those headings. A body written by hand passes
too when it uses the same headings.

The check reads the form, not the work: it cannot tell a good acceptance criterion from a
poor one, or whether the Verify command tests the right thing.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from telemetry.repos import load_owner

# The heading that says when the work is done, one per form. `test_readiness.py` fails when a
# form stops asking for the one listed here.
DONE_HEADINGS: dict[str, str] = {
    "feature": "Acceptance criteria",
    "chore": "Done when",
    "bug": "What should happen instead",
    "refactor": "How we know nothing broke",
}
STARTABLE_SIZES = frozenset({"S", "M"})

_HEADING_RE = re.compile(r"^#{2,4}\s+(.+?)\s*#*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
# What people and GitHub write when there is no answer.
_NO_ANSWER = frozenset(
    {"_no response_", "no response", "tbd", "todo", "n/a", "na", "none", "unknown", "?", "-"}
)
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_]\w*=")
_PROGRAMS = frozenset(
    [
        "bash",
        "cargo",
        "curl",
        "diff",
        "docker",
        "gh",
        "git",
        "go",
        "grep",
        "jq",
        "make",
        "mypy",
        "node",
        "npm",
        "npx",
        "pnpm",
        "pytest",
        "python",
        "python3",
        "rg",
        "ruff",
        "sh",
        "shellcheck",
        "sqlite3",
        "terraform",
        "test",
        "tox",
        "uv",
        "uvx",
        "yarn",
        "zsh",
    ]
)
# `make sure the tests pass` starts with a program name and is not a command.
_PROSE = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "be",
        "is",
        "it",
        "passes",
        "should",
        "shows",
        "succeeds",
        "sure",
        "that",
        "the",
        "then",
        "when",
        "with",
        "works",
    ]
)


def sections(body: str) -> dict[str, str]:
    """Heading (lower case) -> the text under it. A `#` line inside a code fence is text."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    fenced = False
    for line in body.splitlines():
        if _FENCE_RE.match(line):
            fenced = not fenced
        heading = None if fenced else _HEADING_RE.match(line)
        if heading:
            current = found.setdefault(heading.group(1).strip(" *:").lower(), [])
        elif current is not None:
            current.append(line)
    return {name: "\n".join(lines).strip() for name, lines in found.items()}


def _answer(text: str | None) -> str:
    """The text, or "" when it only says that there is no answer."""
    lines = [
        line
        for line in (text or "").splitlines()
        if re.sub(r"^\s*[-*]?\s*(\[[ xX]\])?\s*", "", line).strip()
    ]
    answer = "\n".join(lines).strip()
    return "" if answer.lower().rstrip(".") in _NO_ANSWER else answer


def _command_problem(text: str) -> str | None:
    """Why `text` is not one command, or None when it is."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not _FENCE_RE.match(ln)]
    if len(lines) != 1:
        return f"Verify has {len(lines)} lines; give one command"
    command = lines[0].strip("`").removeprefix("$ ").strip()
    try:
        words = shlex.split(command)
    except ValueError:
        return "Verify is not a command: a quote is not closed"
    while words and (_ASSIGNMENT_RE.match(words[0]) or words[0] == "!"):
        words = words[1:]
    if words and words[0] == "cd":  # `cd web && npm test`
        words = words[words.index("&&") + 1 :] if "&&" in words else []
    if not words:
        return "Verify is not a command"
    program = words[0]
    is_program = program in _PROGRAMS or re.fullmatch(r"[\w.~-]*/[\w./-]+", program)
    # A quoted argument is one word with spaces, so `-k "the thing"` is not read as prose.
    prose = [w for w in words[1:] if w.lower().rstrip(".,") in _PROSE]
    if not is_program or prose:
        return f"Verify is not a command: {command[:80]!r}"
    return None


def readiness(body: str) -> list[str]:
    """The reasons an issue is not ready. An empty list means it is ready."""
    found = sections(body or "")
    reasons: list[str] = []

    if not any(_answer(found.get(name.lower())) for name in DONE_HEADINGS.values()):
        names = ", ".join(DONE_HEADINGS.values())
        reasons.append(f"nothing says when it is done (one of: {names})")

    if not _answer(found.get("files")):
        reasons.append("Files is empty")

    verify = _answer(found.get("verify"))
    problem = _command_problem(verify) if verify else "Verify is empty"
    if problem:
        reasons.append(problem)

    size = _answer(found.get("size")).upper()
    if not size:
        reasons.append("Size is empty")
    elif size == "L":
        reasons.append("Size is L: split it")
    elif size not in STARTABLE_SIZES:
        reasons.append(f"Size is {size[:20]!r}, not S or M")
    return reasons


def fetch_body(number: int, repo: str) -> str:
    """The issue body from GitHub, which is asked first: the store's copy is up to a day old,
    so an issue corrected a minute ago would still read as not ready there.

    Raises:
        RuntimeError: `gh` is missing or failed, or did not print JSON. An issue that could
            not be read is not an issue that is not ready.
    """
    try:
        out = subprocess.run(
            ["gh", "issue", "view", str(number), "-R", repo, "--json", "body"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise RuntimeError(f"gh did not run: {type(exc).__name__}") from exc
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"gh exited {out.returncode}")
    try:
        return json.loads(out.stdout).get("body") or ""
    except json.JSONDecodeError as exc:
        raise RuntimeError("gh did not print JSON") from exc


def stored_body(number: int, repo: str, store: Path) -> str | None:
    """The body as last collected into the store, or None when it holds none.

    Opened read-only. The store names a repo without its owner, so another owner's repo of
    the same name is not looked up.
    """
    owner, _, name = repo.partition("/")
    if owner != load_owner() or not store.exists():
        return None
    try:
        with closing(sqlite3.connect(f"{store.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            row = conn.execute(
                "SELECT body FROM issues WHERE repo = ? AND number = ?", (name, number)
            ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


_CHECKBOX_RE = re.compile(r"^\s*[-*]\s+\[(?P<mark>[ xX])\]\s+(?P<text>.+)$")
_ITEM_RE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(?P<text>.+)$")


def criteria(body: str) -> dict[str, list[str] | str]:
    """What a review has to check before the issue may be called complete.

    `done` is the section that says when the work is done, one entry per list item (the
    whole answer as one entry when it is prose). `verify` is the Verify command. `unticked`
    is every `- [ ]` line anywhere in the body: a checklist outside the done section is
    still work somebody wrote down. The check reads the form, as `readiness` does: it lists
    what to judge and judges nothing.
    """
    found = sections(body or "")
    done: list[str] = []
    for name in DONE_HEADINGS.values():
        answer = _answer(found.get(name.lower()))
        if not answer:
            continue
        items = [m["text"].strip() for line in answer.splitlines() if (m := _ITEM_RE.match(line))]
        done += items or [" ".join(answer.split())]
    unticked = [
        m["text"].strip()
        for line in (body or "").splitlines()
        if (m := _CHECKBOX_RE.match(line)) and m["mark"] == " "
    ]
    return {"done": done, "verify": _answer(found.get("verify")), "unticked": unticked}


def _print_criteria(name: str, body: str) -> int:
    found = criteria(body)
    print(f"{name}: completion criteria")
    print("  Done when:")
    for item in found["done"] or ["(the issue has no such section)"]:
        print(f"    - {item}")
    print(f"  Verify: {found['verify'] or '(none given)'}")
    if found["unticked"]:
        print("  Unticked boxes in the body:")
        for item in found["unticked"]:
            print(f"    - [ ] {item}")
    if not found["done"] and not found["unticked"]:
        print("  Nothing in the body says when this is done: ask before calling it complete.")
        return 1
    return 0


def _read_body(number: int, repo: str, store: Path) -> str:
    """The body from GitHub, else the stored copy, saying so on stderr."""
    try:
        return fetch_body(number, repo)
    except RuntimeError as exc:
        body = stored_body(number, repo, store)
        if body is None:
            raise
        print(f"{repo}#{number}: read from the store's last copy: {exc}", file=sys.stderr)
        return body


def main(argv: Sequence[str]) -> int:
    """`telemetry --issue-ready`: exit 0 ready, 1 not ready, 2 the issue could not be read."""
    p = argparse.ArgumentParser(
        prog="telemetry --issue-ready", description="Check whether an issue is ready to start"
    )
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("number", nargs="?", type=int, help="issue number")
    source.add_argument("--body-file", type=Path, help="read the body from a file instead")
    p.add_argument("--repo", default="guacamayo", help="repo name, or owner/name")
    p.add_argument("--store", type=Path, default=Path("~/workspace/librarian/data/sessions.db"))
    p.add_argument(
        "--criteria",
        action="store_true",
        help="List what a review must check before the issue is complete; exit 1 when it names nothing",
    )
    args = p.parse_args(argv)

    repo = args.repo if "/" in args.repo else f"{load_owner()}/{args.repo}"
    name = str(args.body_file) if args.body_file else f"{repo}#{args.number}"
    try:
        body = (
            args.body_file.read_text()
            if args.body_file
            else _read_body(args.number, repo, args.store.expanduser())
        )
    except (RuntimeError, OSError) as exc:
        print(f"{name}: could not be read: {exc}", file=sys.stderr)
        return 2

    if args.criteria:
        return _print_criteria(name, body)
    reasons = readiness(body)
    print(f"{name}: {'not ready' if reasons else 'ready'}")
    for reason in reasons:
        print(f"  - {reason}")
    return 1 if reasons else 0

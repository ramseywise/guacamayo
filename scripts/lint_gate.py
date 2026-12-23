"""Complexity gate: old hits are allowed, new ones are not, and the list can only shrink.

Runs four ruff rule groups that are too noisy to switch on outright:

    C901     function too complex
    PLR0915  too many statements
    ARG      unused argument
    ERA      commented-out code

Each hit is keyed by file and enclosing function, never by line number, so editing a
file does not move its entries. `lint-baseline.json` records the hits that existed when
the gate was added.

    uv run python scripts/lint_gate.py            check
    uv run python scripts/lint_gate.py --prune    drop baseline entries that no longer match
    uv run python scripts/lint_gate.py --init     write the first baseline (refuses to overwrite)

The check fails on:
    new      a hit that is not in the baseline
    stale    a baseline entry with fewer hits than recorded (run --prune and commit)
    reason   a `# noqa` or `# type: ignore` with no rule code or no reason after it

Nothing here adds an entry to an existing baseline. To accept a new hit, edit the file
by hand so the change shows up in review.

Exit codes: 0 clean, 1 findings, 2 the tool itself failed.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "lint-baseline.json"
RULES = ("C901", "PLR0915", "ARG", "ERA")
# Tests are left out of the complexity rules: pytest fixtures are unused arguments by design.
RULE_PATHS = ("src",)
SUPPRESSION_PATHS = ("src", "tests", "scripts")
MODULE_SCOPE = "<module>"

EXIT_CLEAN, EXIT_FINDINGS, EXIT_FAILED = 0, 1, 2

Hits = Counter[tuple[str, str, str]]  # (file, function, rule) -> count


class GateError(Exception):
    """The gate could not run; nothing can be said about the code."""


def ruff_hits(root: Path, paths: tuple[str, ...] = RULE_PATHS) -> list[dict]:
    """Every hit of RULES under `paths`, as ruff reports them."""
    cmd = ["ruff", "check", "--isolated", "--select", ",".join(RULES), "--output-format", "json"]
    try:
        proc = subprocess.run([*cmd, *paths], cwd=root, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GateError("ruff is not installed; run `uv sync --group dev`") from exc
    # ruff exits 1 when it finds something and 2 when it could not run.
    if proc.returncode not in (0, 1):
        raise GateError(f"ruff failed ({proc.returncode}): {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise GateError(f"ruff output was not JSON: {exc}") from exc


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def enclosing_function(tree: ast.Module, line: int) -> str:
    """Dotted name of the innermost function or class holding `line`."""
    found: list[str] = []

    def visit(node: ast.AST, stack: list[str]) -> None:
        nonlocal found
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, _SCOPES):
                visit(child, stack)  # an if/try/with block may hold a def
                continue
            first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
            if first <= line <= (child.end_lineno or child.lineno):
                found = [*stack, child.name]
                visit(child, found)

    visit(tree, [])
    return ".".join(found) or MODULE_SCOPE


def keyed(hits: list[dict], root: Path) -> Hits:
    """Count hits per (file, function, rule)."""
    counts: Hits = Counter()
    trees: dict[Path, ast.Module] = {}
    for hit in hits:
        path = Path(hit["filename"])
        if path not in trees:
            trees[path] = ast.parse(path.read_text(encoding="utf-8"))
        function = enclosing_function(trees[path], hit["location"]["row"])
        counts[(path.resolve().relative_to(root).as_posix(), function, hit["code"])] += 1
    return counts


def load_baseline(path: Path) -> Hits:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
        return Counter(
            {
                (*key.split("::"), rule): int(count)
                for key, rules in entries.items()
                for rule, count in rules.items()
            }
        )
    except FileNotFoundError as exc:
        raise GateError(f"{path.name} is missing; run with --init") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise GateError(f"{path.name} is not a valid baseline: {exc}") from exc


def write_baseline(path: Path, hits: Hits) -> None:
    entries: dict[str, dict[str, int]] = {}
    for (file, function, rule), count in sorted(hits.items()):
        if count > 0:
            entries.setdefault(f"{file}::{function}", {})[rule] = count
    body = {
        "note": "Hits that existed when the gate was added. Shrinks only; see scripts/lint_gate.py.",
        "rules": list(RULES),
        "entries": entries,
    }
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def compare(current: Hits, baseline: Hits) -> tuple[list[str], list[str]]:
    """Return (new, stale) messages."""
    new = [
        f"{file}: {function}: {rule} x{count - baseline[(file, function, rule)]} not in the baseline"
        for (file, function, rule), count in sorted(current.items())
        if count > baseline[(file, function, rule)]
    ]
    stale = [
        f"{file}: {function}: {rule} baseline says {count}, found {current[(file, function, rule)]}"
        for (file, function, rule), count in sorted(baseline.items())
        if count > current[(file, function, rule)]
    ]
    return new, stale


_NOQA = re.compile(r"#\s*noqa\b(?P<rest>.*)", re.IGNORECASE)
_TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore\b(?P<rest>.*)")
_NOQA_CODES = re.compile(r"^:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*")
_IGNORE_CODES = re.compile(r"^\[[\w\-, ]+\]")


def _has_reason(rest: str, codes: re.Pattern[str]) -> bool:
    match = codes.match(rest)
    if match is None:
        return False
    return len(re.findall(r"\w", rest[match.end() :])) >= 3


def unexplained_suppressions(source: str) -> list[int]:
    """Lines whose `# noqa` or `# type: ignore` lacks a rule code or a reason."""
    lines = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError) as exc:
        raise GateError(f"could not tokenize: {exc}") from exc
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        noqa, ignore = _NOQA.search(token.string), _TYPE_IGNORE.search(token.string)
        if (noqa and not _has_reason(noqa["rest"], _NOQA_CODES)) or (
            ignore and not _has_reason(ignore["rest"], _IGNORE_CODES)
        ):
            lines.append(token.start[0])
    return lines


def suppression_findings(root: Path, paths: tuple[str, ...] = SUPPRESSION_PATHS) -> list[str]:
    found = []
    for base in paths:
        for path in sorted((root / base).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if "evals/review/cases" in rel:
                continue
            found += [
                f"{rel}:{line}: suppression needs a rule code and a reason"
                for line in unexplained_suppressions(path.read_text(encoding="utf-8"))
            ]
    return found


def run(args: argparse.Namespace) -> int:
    root, baseline_path = Path(args.root).resolve(), Path(args.baseline)
    current = keyed(ruff_hits(root), root)

    if args.init:
        if baseline_path.exists():
            raise GateError(f"{baseline_path.name} exists; --init never overwrites it")
        write_baseline(baseline_path, current)
        print(f"lint-gate: wrote {baseline_path.name} with {sum(current.values())} hits")
        return EXIT_CLEAN

    baseline = load_baseline(baseline_path)
    if args.prune:
        # Element-wise minimum: entries can drop or shrink, never appear or grow.
        write_baseline(baseline_path, current & baseline)
        baseline = load_baseline(baseline_path)
        print(f"lint-gate: pruned {baseline_path.name} to {sum(baseline.values())} hits")

    new, stale = compare(current, baseline)
    unexplained = suppression_findings(root)
    for title, rows in (
        ("new (fix it, or add it to the baseline by hand)", new),
        ("stale (run --prune and commit)", stale),
        ("reason", unexplained),
    ):
        for row in rows:
            print(f"lint-gate: {title.split(' ', maxsplit=1)[0]}: {row}")
        if rows:
            print(f"lint-gate: {len(rows)} {title}")
    if new or stale or unexplained:
        return EXIT_FINDINGS
    print(f"lint-gate: clean ({sum(baseline.values())} baselined hits, none new)")
    return EXIT_CLEAN


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: this repo)")
    parser.add_argument("--baseline", default=str(BASELINE), help="baseline file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prune", action="store_true", help="drop entries that no longer match")
    mode.add_argument("--init", action="store_true", help="write the first baseline")
    try:
        return run(parser.parse_args(argv))
    except GateError as exc:
        print(f"lint-gate: failed: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())

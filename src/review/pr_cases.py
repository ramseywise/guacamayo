"""Build one eval case from a real pull-request revision.

The case holds the files the revision changed, as they stood at that revision, and the diff
against its merge base in ``change.diff``. The label says what happened to the revision and
``evidence`` says how that is known; both are a person's judgement, not derived here.

    uv run python -m review.pr_cases 97 --base dcf8889 --revision b8cb9cb \\
        --label accepted --evidence "merged as its only commit"
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from review import evals

# Left out of a case: private notes, agent config that a session would pick up as its own,
# and generated files no reviewer should be scored on.
_SKIP_PREFIXES = (".claude/", ".sounding/")
_SKIP_SUFFIXES = (".lock", ".jsonl", ".html", ".svg", ".png", ".pyc")
# Tool caches some early revisions committed by mistake.
_SKIP_DIRS = ("__pycache__", ".ruff_cache", ".pytest_cache", ".mypy_cache")


def _skipped(name: str) -> bool:
    return (
        name.startswith(_SKIP_PREFIXES)
        or name.endswith(_SKIP_SUFFIXES)
        or any(part in _SKIP_DIRS for part in name.split("/"))
    )


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def build_case(
    repo: Path,
    pr: int,
    base: str,
    revision: str,
    label: str,
    evidence: str,
    closes: list[int],
    out_dir: Path = evals.PR_CASES_DIR,
) -> Path:
    """Write ``out_dir/pr-<n>`` and return it. Raises for a PR a ``real:`` case cites."""
    if label not in evals.PR_LABELS:
        raise ValueError(f"unknown label {label!r}")
    cited = evals.cited_numbers() & {pr, *closes}
    if cited:
        raise ValueError(f"#{min(cited)} is already cited by a real: case")
    base = _git(repo, "merge-base", base, revision).strip()
    changed = _git(repo, "diff", "--name-only", "--no-renames", base, revision).splitlines()
    kept = [name for name in changed if not _skipped(name)]
    if not kept:
        raise ValueError(f"#{pr}: nothing left to review in {base[:8]}..{revision[:8]}")
    case_dir = out_dir / f"pr-{pr}"
    files = case_dir / "files"
    files.mkdir(parents=True)
    present = set(_git(repo, "ls-tree", "-r", "--name-only", revision).splitlines())
    for name in kept:
        if name in present:
            (files / name).parent.mkdir(parents=True, exist_ok=True)
            (files / name).write_text(_git(repo, "show", f"{revision}:{name}"))
    diff = _git(repo, "diff", "--no-renames", base, revision, "--", *kept)
    # A blank context line is a lone space, which the pre-commit whitespace hook would rewrite.
    (files / "change.diff").write_text("\n".join(x.rstrip() for x in diff.splitlines()) + "\n")
    (case_dir / "case.toml").write_text(
        f'label = "{label}"\npr = {pr}\ncloses = {json.dumps(closes)}\n'
        f'base = "{base}"\nrevision = "{_git(repo, "rev-parse", revision).strip()}"\n'
        f"evidence = {json.dumps(evidence)}\n"
    )
    return case_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="review.pr_cases", description=__doc__.splitlines()[0])
    parser.add_argument("pr", type=int)
    parser.add_argument("--base", required=True, help="the branch point or target commit")
    parser.add_argument("--revision", required=True)
    parser.add_argument("--label", choices=evals.PR_LABELS, required=True)
    parser.add_argument("--evidence", required=True, help="what happened that gives the label")
    parser.add_argument("--closes", type=int, action="append", default=[])
    parser.add_argument("--repo", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    print(
        build_case(
            args.repo, args.pr, args.base, args.revision, args.label, args.evidence, args.closes
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

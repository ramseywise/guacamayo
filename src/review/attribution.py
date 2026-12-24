"""Branch attribution join for review findings.

Classifies every finding by whether the branch under review introduced its
cited line, is merely adjacent to a touched hunk, or the file was not touched.

Design constraints (from GUA-115):
- ONE ``git diff -U0 <merge-base>`` call for the whole sweep (not per-finding).
- The diff runs from the merge base to the WORKING TREE, not to HEAD: review runs before
  the commit, so staged, unstaged and untracked lines are the change under review.
- Multi-line findings: ``introduced`` if ANY cited line intersects a touched hunk.
- File-level findings (no line number): can only be ``adjacent`` or ``pre_existing``.
- A git failure or missing fact → ``unknown``. Never silently becomes ``pre_existing``.
  (Same tri-state pattern as BranchFact.is_ancestor in telemetry/consistency.py.)

Public API
----------
``resolve_base_ref(repo, include_local)``
    The branch this work will merge into, or None.

``load_touched_hunks(repo, base_ref)``
    One diff call → dict[filepath, list[(added_start, added_end)]].

``classify_finding(finding, touched_hunks, branch_commits, repo)``
    Returns Attribution for one finding.

``attribute_findings(findings, repo, base_ref)``
    Top-level: builds hunks + branch-commit set, returns findings with attribution set.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from review.schemas.models import Attribution, ReviewFinding

# ---------------------------------------------------------------------------
# Hunk parsing
# ---------------------------------------------------------------------------

_HUNK_HEADER_PREFIX = "@@ "

# What git blame reports for a line that has been edited but not committed.
_UNCOMMITTED_SHA = "0" * 40


def _parse_hunk_ranges(diff_output: str) -> dict[str, list[tuple[int, int]]]:
    """Parse ``git diff -U0`` output into per-file added-line ranges.

    Returns:
        Dict mapping filepath → list of (start, end) inclusive line ranges
        for lines added on the branch (the ``+`` side of each hunk header).
        Files present in the diff but whose hunks all have length 0 (pure
        deletions) still appear in the dict — they were touched.
    """
    hunks: dict[str, list[tuple[int, int]]] = {}
    current_file: str | None = None

    for line in diff_output.splitlines():
        if line.startswith("+++ b/"):
            # New file section. Strip "b/" prefix.
            # Git ends the name with a tab when it contains a space.
            current_file = line[6:].removesuffix("\t")
            if current_file not in hunks:
                hunks[current_file] = []
        elif line.startswith(_HUNK_HEADER_PREFIX) and current_file is not None:
            # @@ -a,b +c,d @@ optional context
            # The +c,d part is the added range on the new side.
            try:
                at_end = line.index(" @@", 3)
                hunk_spec = line[3:at_end]  # "-a,b +c,d"
                plus_part = hunk_spec.split(" ")[1]  # "+c,d" or "+c"
                plus_part = plus_part.lstrip("+")
                if "," in plus_part:
                    start_str, length_str = plus_part.split(",", 1)
                    start = int(start_str)
                    length = int(length_str)
                else:
                    start = int(plus_part)
                    length = 1
                if length > 0:
                    hunks[current_file].append((start, start + length - 1))
                # length == 0 means pure deletion — file is touched but no added lines
            except (ValueError, IndexError):
                pass  # malformed hunk header — skip silently

    return hunks


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def _run_git(args: list[str], cwd: str) -> str | None:
    """Run a git command, return stdout or None on failure."""
    try:
        result = subprocess.run(
            ["git"] + args,
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
        if result.returncode != 0:
            return None
        return result.stdout
    except OSError:
        return None


def resolve_base_ref(repo: Path, *, include_local: bool = False) -> str | None:
    """The branch this work will merge into, or None if there isn't one.

    The remote's own default branch wins, so a repo on ``trunk`` works and a stale local
    ``main`` is never used while a remote exists. ``include_local`` adds local main/master
    as a last resort: good enough to choose files to review, but not on its own to call
    a line pre-existing, because work done directly on main would then count as old. The
    driver passes it to ``attribute_findings`` only because it then re-marks a
    ``pre_existing`` finding on a reviewed file as ``unknown``.
    """
    cwd = str(repo)
    remote_head = _run_git(["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"], cwd)
    candidates = [remote_head.strip()] if remote_head else []
    candidates += ["refs/remotes/origin/main", "refs/remotes/origin/master"]
    if include_local:
        candidates += ["refs/heads/main", "refs/heads/master"]
    for ref in candidates:
        if _run_git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd):
            return ref
    return None


def merge_base(repo: Path, base_ref: str) -> str | None:
    """The commit where HEAD left ``base_ref``, or None."""
    output = _run_git(["merge-base", base_ref, "HEAD"], str(repo))
    return output.strip() if output else None


def list_untracked(repo: Path, *paths: str) -> list[str]:
    """New files git is not ignoring, optionally limited to ``paths``."""
    output = _run_git(["ls-files", "-z", "--others", "--exclude-standard", "--", *paths], str(repo))
    return [p for p in (output or "").split("\0") if p]


def branch_diff(repo: Path, files: list[str]) -> str:
    """The change to ``files`` as text, empty when there is no base or nothing changed."""
    base_ref = resolve_base_ref(repo, include_local=True)
    base = merge_base(repo, base_ref) if base_ref else None
    if base is None:
        return ""
    args = ["--literal-pathspecs", "diff", "--no-color", "--no-ext-diff", "--relative"]
    return _run_git([*args, base, "--", *files], str(repo)) or ""


def load_touched_hunks(
    repo: Path,
    base_ref: str = "origin/main",
) -> dict[str, list[tuple[int, int]]] | None:
    """Per-file added-line ranges, from the merge base to the working tree.

    Untracked files are not in any diff, so they are added as touched from end to end.

    Args:
        repo: Checkout root.
        base_ref: Merge-base reference (default ``origin/main``).

    Returns:
        Dict mapping filepath → [(start, end)] of added ranges, or None if
        the git call failed (signals ``unknown`` to callers — not an empty dict,
        which would read as "no touched files", i.e. whole-repo pre-existing).
    """
    cwd = str(repo)
    base = merge_base(repo, base_ref)
    if base is None:
        return None
    # The user's own diff settings can drop the a/ b/ prefixes the parser relies on.
    plain = ["-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false"]
    plain += ["-c", "core.quotePath=false"]
    flags = ["--no-color", "--no-ext-diff", "--relative", "-U0"]
    output = _run_git([*plain, "diff", *flags, base, "--"], cwd)
    if output is None:
        return None
    hunks = _parse_hunk_ranges(output)
    for path in list_untracked(repo):
        hunks[path] = [(1, sys.maxsize)]
    return hunks


def load_branch_commits(
    repo: Path,
    base_ref: str = "origin/main",
) -> frozenset[str] | None:
    """Set of commit SHAs reachable from HEAD but not from base_ref.

    Returns None on git failure.
    """
    cwd = str(repo)
    output = _run_git(["rev-list", f"{base_ref}..HEAD"], cwd)
    if output is None:
        return None
    shas = frozenset(line.strip() for line in output.splitlines() if line.strip())
    return shas


def _blame_line_commit(file_path: str, line: int, repo_cwd: str) -> str | None:
    """Return the commit SHA that last touched ``line`` in ``file_path``.

    Returns None on failure (file absent, line out of range, git error).
    """
    output = _run_git(
        ["blame", "-L", f"{line},{line}", "--porcelain", "--", file_path],
        repo_cwd,
    )
    if output is None:
        return None
    first_line = output.splitlines()[0] if output.strip() else None
    if not first_line:
        return None
    # porcelain format: first line is "<SHA> <orig-line> <result-line> <count>"
    parts = first_line.split()
    if parts:
        sha = parts[0]
        # 40-char hex SHA
        if len(sha) == 40:
            return sha
    return None


# ---------------------------------------------------------------------------
# Finding classification
# ---------------------------------------------------------------------------


def _lines_intersect_hunks(
    start_line: int | None,
    end_line: int | None,
    hunks: list[tuple[int, int]],
) -> bool:
    """True if [start_line, end_line] overlaps any hunk range."""
    if start_line is None:
        return False
    effective_end = end_line if end_line is not None else start_line
    for hunk_start, hunk_end in hunks:
        if start_line <= hunk_end and effective_end >= hunk_start:
            return True
    return False


def classify_finding(
    finding: ReviewFinding,
    touched_hunks: dict[str, list[tuple[int, int]]],
    branch_commits: frozenset[str],
    repo_cwd: str,
) -> Attribution:
    """Classify one finding into an Attribution value.

    Precedence:
    1. If the finding's file was not touched at all → ``pre_existing``.
    2. If no line number → ``adjacent`` (file touched, but no line to attribute).
    3. If the cited line does not intersect any touched hunk → ``adjacent``.
    4. If the cited line intersects a touched hunk AND blame returns a branch
       commit → ``introduced``.
    5. If blame says the line is not committed yet, or the file is untracked →
       ``introduced``.
    6. If blame fails for any other reason → ``unknown`` (not ``adjacent`` — the line
       IS in a touched hunk so something happened there).
    """
    first_file = finding.location.files[0] if finding.location.files else None
    if first_file is None:
        # No location at all — cannot classify
        return Attribution.UNKNOWN

    file_path = first_file.path
    # Normalise: strip leading "./" if present
    file_path = file_path.removeprefix("./")

    if file_path not in touched_hunks:
        return Attribution.PRE_EXISTING

    file_hunks = touched_hunks[file_path]
    start_line = first_file.start_line
    end_line = first_file.end_line

    if start_line is None:
        # File touched but no line number — cannot be ``introduced``
        return Attribution.ADJACENT

    if not _lines_intersect_hunks(start_line, end_line, file_hunks):
        return Attribution.ADJACENT

    # Cited line is in a touched hunk. Ask git blame.
    blame_sha = _blame_line_commit(file_path, start_line, repo_cwd)
    if blame_sha is None:
        # Git can't blame a file it doesn't track; that file is new work by definition.
        # Any other failure is unknown, not pre_existing.
        if list_untracked(Path(repo_cwd), file_path):
            return Attribution.INTRODUCED
        return Attribution.UNKNOWN

    if blame_sha == _UNCOMMITTED_SHA or blame_sha in branch_commits:
        return Attribution.INTRODUCED

    # Line is in a hunk but blames to a pre-branch commit. This can happen when
    # a branch touches a file but the specific line was already there (e.g. context
    # around the real change). Treat as adjacent rather than introduced.
    return Attribution.ADJACENT


def attribute_findings(
    findings: list[ReviewFinding],
    repo: Path,
    base_ref: str | None = None,
) -> list[ReviewFinding]:
    """Apply branch attribution to every finding in one pass.

    One ``git diff`` call + one ``git rev-list`` call for the sweep; then per-finding
    blame only for findings whose cited line lands inside a touched hunk.

    If there is no remote base branch, or either setup git call fails, all findings are classified
    ``unknown`` — never silently ``pre_existing``.

    Args:
        findings: Merged, deduplicated findings from the driver.
        repo: Checkout root (Path).
        base_ref: Merge-base ref (default: the remote's default branch).

    Returns:
        New list of ReviewFinding objects with ``attribution`` field set.
    """
    if not findings:
        return findings

    repo_cwd = str(repo)
    base_ref = base_ref or resolve_base_ref(repo)
    touched_hunks = load_touched_hunks(repo, base_ref) if base_ref else None
    branch_commits = load_branch_commits(repo, base_ref) if base_ref else None

    if touched_hunks is None or branch_commits is None:
        # Setup git call failed — mark all unknown
        return [f.model_copy(update={"attribution": Attribution.UNKNOWN}) for f in findings]

    result: list[ReviewFinding] = []
    for finding in findings:
        attr = classify_finding(finding, touched_hunks, branch_commits, repo_cwd)
        result.append(finding.model_copy(update={"attribution": attr}))
    return result

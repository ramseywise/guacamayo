"""Portfolio review inputs: the parity matrix and the review units.

The deterministic half of `/portfolio-review`. Two questions that need no model:

- **Parity** (`telemetry --parity`): which engineering and agent-harness controls does each
  governed repo have? Every cell is `yes`, `no` or `n/a` with the path that decided it. A
  check that one repo passes and another fails is a parity gap. A `yes` says the control
  exists, not that it is good: the judgement pass reads the evidence.
- **Units** (`telemetry --review-units`): each repo's tracked files split into folder-shaped
  units small enough for one reviewer to read, so "folder by folder" is the same split on
  every run and no folder is skipped without being named.

Both read `git ls-files`, so untracked and ignored files are never reviewed or counted.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from telemetry.repos import Repo, load_repos

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

YES, NO, NA, UNKNOWN = "yes", "no", "n/a", "?"

# One reviewer reads about this much source in a pass and still has room to reason.
DEFAULT_UNIT_KB = 400

_SKIP_NAMES = frozenset(
    {"uv.lock", "poetry.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "Cargo.lock"}
)
_SKIP_SUFFIXES = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz",
        ".parquet", ".pkl", ".db", ".sqlite", ".woff", ".woff2", ".ttf", ".mp3", ".mp4",
        ".ipynb", ".svg", ".lock", ".duckdb", ".wav", ".csv", ".jsonl",
    }
)  # fmt: skip
_LOCKFILES = _SKIP_NAMES | {"bun.lockb"}
_TEST_FILE = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.[cm]?[jt]sx?)$")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---", re.DOTALL)


@dataclass(frozen=True)
class Cell:
    """One repo's answer to one check."""

    state: str
    evidence: str


@dataclass(frozen=True)
class Check:
    """One row of the matrix."""

    key: str
    group: str
    question: str
    run: Callable[[RepoFiles], Cell]


@dataclass(frozen=True)
class Unit:
    """One reviewer's share of a repo."""

    name: str
    files: tuple[str, ...]
    kb: int


class RepoFiles:
    """A repo's tracked files, with cached reads. Never reads an untracked file."""

    def __init__(self, repo: Repo, files: Sequence[str]) -> None:
        self.repo = repo
        self.files = tuple(files)
        self._set = frozenset(files)

    def has(self, path: str) -> bool:
        return path in self._set

    def matching(self, pattern: str) -> list[str]:
        rx = re.compile(pattern)
        return [f for f in self.files if rx.search(f)]

    def text(self, path: str) -> str:
        try:
            return (self.repo.path / path).read_text(errors="replace")
        except OSError:
            return ""

    def workflows(self) -> list[str]:
        return self.matching(r"^\.github/workflows/[^/]+\.ya?ml$")

    def grep(self, paths: Sequence[str], pattern: str) -> str | None:
        """`path:line` of the first match in `paths`, or None."""
        rx = re.compile(pattern)
        for path in paths:
            for n, line in enumerate(self.text(path).splitlines(), 1):
                if rx.search(line):
                    return f"{path}:{n}"
        return None


def tracked_files(repo: Repo) -> list[str]:
    """`git ls-files` for the repo.

    Raises:
        RuntimeError: git failed. An unreadable repo must not read as an empty one.
    """
    proc = subprocess.run(
        ["git", "-C", str(repo.path), "ls-files", "-z"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{repo.name}: git ls-files failed: {proc.stderr.strip()}")
    return [f for f in proc.stdout.split("\0") if f]


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------


def _found(hit: str | None, missing: str) -> Cell:
    return Cell(YES, hit) if hit else Cell(NO, missing)


def _exists(*paths: str) -> Callable[[RepoFiles], Cell]:
    def run(rf: RepoFiles) -> Cell:
        hit = next((p for p in paths if rf.has(p)), None)
        return _found(hit, f"none of {', '.join(paths)}")

    return run


_INDIRECT_RUN = r"\bmake\s+[\w-]+|\b(npm|pnpm|yarn|bun)\s+(run\s+)?[\w:-]+"


def _in_ci(pattern: str) -> Callable[[RepoFiles], Cell]:
    def run(rf: RepoFiles) -> Cell:
        flows = rf.workflows()
        if not flows:
            return Cell(NO, "no workflows")
        hit = rf.grep(flows, pattern)
        if hit:
            return Cell(YES, hit)
        # A workflow that runs `make gate` or `npm run check` runs whatever that target runs.
        if rf.grep(flows, _INDIRECT_RUN):
            via = rf.grep(rf.matching(r"(^|/)(Makefile|package\.json)$"), pattern)
            if via:
                return Cell(YES, f"via {via}")
        # A reusable workflow lives in another repo: its steps cannot be read from here.
        reusable = rf.grep(flows, r"uses:\s*[\w.-]+/[\w.-]+/\.github/workflows/")
        if reusable:
            return Cell(UNKNOWN, f"not in this repo's workflows; reusable workflow at {reusable}")
        return Cell(NO, f"no match in {len(flows)} workflows")

    return run


def _ci(rf: RepoFiles) -> Cell:
    flows = rf.workflows()
    return Cell(YES, f"{len(flows)} workflows") if flows else Cell(NO, "no .github/workflows")


def _pre_commit(rf: RepoFiles) -> Cell:
    hit = next(
        (p for p in (".pre-commit-config.yaml", "lefthook.yml") if rf.has(p)),
        None,
    ) or next(iter(rf.matching(r"(^|/)\.husky/[^/]+$")), None)
    return _found(hit, "no pre-commit, lefthook or husky config")


def _secret_scan(rf: RepoFiles) -> Cell:
    paths = [p for p in (".pre-commit-config.yaml",) if rf.has(p)] + rf.workflows()
    hit = rf.grep(paths, r"gitleaks|detect-secrets|trufflehog|secretlint")
    hit = hit or next(iter(rf.matching(r"^\.claude/hooks/[^/]*secret[^/]*$")), None)
    return _found(hit, "no secret scanner in pre-commit, CI or hooks")


def _lockfile(rf: RepoFiles) -> Cell:
    hit = next((f for f in rf.files if Path(f).name in _LOCKFILES), None)
    return _found(hit, "no lockfile tracked")


def _env_untracked(rf: RepoFiles) -> Cell:
    bad = rf.matching(r"(^|/)\.env(\.local|\.production|\.development)?$")
    return Cell(NO, f"tracked: {bad[0]}") if bad else Cell(YES, "no .env file tracked")


def _tests(rf: RepoFiles) -> Cell:
    n = len([f for f in rf.files if _TEST_FILE.search(f)])
    return Cell(YES, f"{n} test files") if n else Cell(NO, "no test files")


def _license(rf: RepoFiles) -> Cell:
    if rf.repo.visibility == "private":
        return Cell(NA, "private repo")
    return _exists("LICENSE", "LICENSE.md")(rf)


def _settings(rf: RepoFiles) -> dict[str, object] | None:
    if not rf.has(".claude/settings.json"):
        return None
    try:
        data = json.loads(rf.text(".claude/settings.json"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _settings_parse(rf: RepoFiles) -> Cell:
    if not rf.has(".claude/settings.json"):
        return Cell(NO, "no .claude/settings.json tracked")
    if _settings(rf) is None:
        return Cell(NO, ".claude/settings.json does not parse")
    return Cell(YES, ".claude/settings.json")


def _deny_list(rf: RepoFiles) -> Cell:
    settings = _settings(rf)
    if settings is None:
        return Cell(NO, "no readable settings")
    perms = settings.get("permissions")
    deny = perms.get("deny") if isinstance(perms, dict) else None
    n = len(deny) if isinstance(deny, list) else 0
    return Cell(YES, f"{n} deny rules") if n else Cell(NO, "permissions.deny is empty")


def _hooks_wired(rf: RepoFiles) -> Cell:
    settings = _settings(rf)
    hooks = settings.get("hooks") if settings else None
    if not isinstance(hooks, dict) or not hooks:
        return Cell(NO, "no hooks in settings.json")
    return Cell(YES, f"events: {', '.join(sorted(hooks))}")


def _hook_tests(rf: RepoFiles) -> Cell:
    if not rf.matching(r"^\.claude/hooks/[^/]+$"):
        return Cell(NA, "no hooks")
    hit = next(iter(rf.matching(r"^(\.claude/hooks/tests/|tests/hooks/|tests/tooling/)")), None)
    return _found(hit, "hooks tracked, no hook tests found")


def _skill_files(rf: RepoFiles) -> list[str]:
    return rf.matching(r"^\.claude/skills/[^/]+/SKILL\.md$")


def _skill_names(rf: RepoFiles) -> Cell:
    skills = _skill_files(rf)
    if not skills:
        return Cell(NA, "no skills")
    wrong = []
    for path in skills:
        front = _FRONTMATTER.search(rf.text(path))
        name = (
            re.search(r"^name:\s*[\"']?([^\"'\n]+)", front.group(1), re.MULTILINE)
            if front
            else None
        )
        if not name or name.group(1).strip() != Path(path).parent.name:
            wrong.append(Path(path).parent.name)
    if wrong:
        return Cell(NO, f"name ≠ directory: {', '.join(wrong[:5])}")
    return Cell(YES, f"{len(skills)} skills, names match")


def _agents_model(rf: RepoFiles) -> Cell:
    agents = rf.matching(r"^\.claude/agents/[^/]+\.md$")
    if not agents:
        return Cell(NA, "no agents")
    missing = []
    for path in agents:
        front = _FRONTMATTER.search(rf.text(path))
        if not front or not re.search(r"^model:\s*\S", front.group(1), re.MULTILINE):
            missing.append(Path(path).stem)
    if missing:
        return Cell(NO, f"no model: in {', '.join(missing[:5])}")
    return Cell(YES, f"{len(agents)} agents, all name a model")


def _claude_md(rf: RepoFiles) -> Cell:
    if not rf.has("CLAUDE.md"):
        return Cell(NO, "no CLAUDE.md")
    return Cell(YES, f"CLAUDE.md, {len(rf.text('CLAUDE.md').splitlines())} lines")


def _evals(rf: RepoFiles) -> Cell:
    files = rf.matching(r"(^|/)evals?/")
    if not files:
        return Cell(NO, "no evals directory")
    root = re.match(r"(.*?evals?)/", files[0])
    return Cell(YES, f"{root.group(1) if root else 'evals'}/ ({len(files)} files)")


CHECKS: tuple[Check, ...] = (
    Check("ci", "engineering", "CI workflows exist", _ci),
    Check("ci-tests", "engineering", "CI runs the tests",
          _in_ci(r"pytest|vitest|jest|playwright|(npm|pnpm|yarn|bun)( run)? test|make test")),
    Check("ci-lint", "engineering", "CI runs a linter",
          _in_ci(r"ruff|eslint|biome|(npm|pnpm|yarn|bun) run lint|make lint")),
    Check("ci-types", "engineering", "CI runs a type checker",
          _in_ci(r"mypy|pyright|\btsc\b|typecheck|type-check|ty check")),
    Check("pre-commit", "engineering", "Commit-time checks are configured", _pre_commit),
    Check("secret-scan", "engineering", "A secret scanner runs somewhere", _secret_scan),
    Check("lockfile", "engineering", "Dependencies are locked", _lockfile),
    Check("dependabot", "engineering", "Dependency updates are automated",
          _exists(".github/dependabot.yml", ".github/dependabot.yaml", "renovate.json")),
    Check("env-untracked", "engineering", "No .env file is tracked", _env_untracked),
    Check("tests", "engineering", "Test files exist", _tests),
    Check("security-md", "engineering", "SECURITY.md exists", _exists("SECURITY.md")),
    Check("license", "engineering", "A licence is stated", _license),
    Check("claude-md", "harness", "CLAUDE.md exists", _claude_md),
    Check("settings", "harness", "Shared settings.json is tracked and parses", _settings_parse),
    Check("deny-list", "harness", "Settings deny at least one action", _deny_list),
    Check("hooks-wired", "harness", "Hooks are registered in settings", _hooks_wired),
    Check("hook-tests", "harness", "Hooks have tests", _hook_tests),
    Check("skill-names", "harness", "Every skill's name matches its directory", _skill_names),
    Check("agents-model", "harness", "Every agent file names its model", _agents_model),
    Check("evals", "harness", "An evals directory exists", _evals),
    Check("ci-evals", "harness", "CI runs an eval", _in_ci(r"\bevals?\b")),
)  # fmt: skip


def audit(repo: Repo) -> dict[str, Cell]:
    """Every check's cell for one repo. A repo that is not cloned answers `n/a` to all."""
    if not repo.cloned:
        return {c.key: Cell(NA, "not cloned") for c in CHECKS}
    rf = RepoFiles(repo, tracked_files(repo))
    return {c.key: c.run(rf) for c in CHECKS}


def gaps(matrix: dict[str, dict[str, Cell]]) -> list[tuple[Check, list[str], list[str]]]:
    """Checks some repo passes and another fails: `(check, passing, failing)`."""
    out = []
    for check in CHECKS:
        passing = [r for r, cells in matrix.items() if cells[check.key].state == YES]
        failing = [r for r, cells in matrix.items() if cells[check.key].state == NO]
        if passing and failing:
            out.append((check, passing, failing))
    return out


def render_matrix(matrix: dict[str, dict[str, Cell]]) -> str:
    """The matrix as Markdown: one table, then the gaps with their evidence."""
    repos = list(matrix)
    lines = ["| Check | " + " | ".join(repos) + " |", "|---|" + "---|" * len(repos)]
    group = ""
    for check in CHECKS:
        if check.group != group:
            group = check.group
            lines.append(f"| **{group}** |" + " |" * len(repos))
        cells = " | ".join(matrix[r][check.key].state for r in repos)
        lines.append(f"| {check.question} | {cells} |")
    lines += ["", "## Parity gaps", ""]
    found = gaps(matrix)
    if not found:
        lines.append("None: no check is passed by one repo and failed by another.")
    for check, passing, failing in found:
        lines.append(f"- **{check.question}** (`{check.key}`)")
        lines += [f"  - no: {r} ({matrix[r][check.key].evidence})" for r in failing]
        lines += [f"  - yes: {r} ({matrix[r][check.key].evidence})" for r in passing]
    unknown = [
        f"- {c.question}: {r} ({cells[c.key].evidence})"
        for c in CHECKS
        for r, cells in matrix.items()
        if cells[c.key].state == UNKNOWN
    ]
    if unknown:
        lines += ["", "## Could not be read (not a pass, not a fail)", "", *unknown]
    everywhere = [
        c.question for c in CHECKS if all(cells[c.key].state == NO for cells in matrix.values())
    ]
    if everywhere:
        lines += ["", "## Failed by every repo", ""] + [f"- {q}" for q in everywhere]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# review units
# ---------------------------------------------------------------------------


def reviewable(path: str, exclude: Sequence[str] = ()) -> bool:
    """Source a reviewer should read: not a lockfile, binary, data file or excluded path."""
    p = Path(path)
    if p.name in _SKIP_NAMES or p.suffix.lower() in _SKIP_SUFFIXES:
        return False
    return not any(path == e.rstrip("/") or path.startswith(e.rstrip("/") + "/") for e in exclude)


def _unit(name: str, paths: list[str], sizes: dict[str, int]) -> Unit:
    return Unit(name, tuple(sorted(paths)), round(sum(sizes[p] for p in paths) / 1024))


def _numbered_parts(
    label: str, paths: list[str], sizes: dict[str, int], max_bytes: int
) -> list[Unit]:
    """Cut a flat folder that is too big into numbered parts, in name order."""
    parts: list[list[str]] = [[]]
    for p in paths:
        if parts[-1] and sum(sizes[q] for q in parts[-1]) + sizes[p] > max_bytes:
            parts.append([])
        parts[-1].append(p)
    return [_unit(f"{label} [{i}/{len(parts)}]", part, sizes) for i, part in enumerate(parts, 1)]


def _packed_name(prefix: str, label: str, names: list[str]) -> str:
    """One child keeps its own path; several are listed under their parent."""
    if len(names) == 1 and names[0]:
        return f"{prefix}{names[0]}"
    return f"{label}: {', '.join(n or '(files)' for n in names)}"


def _split_folder(
    prefix: str, paths: list[str], sizes: dict[str, int], max_bytes: int
) -> list[Unit]:
    label = prefix.rstrip("/") or "(root)"
    if sum(sizes[p] for p in paths) <= max_bytes:
        return [_unit(label, paths, sizes)]
    groups: dict[str, list[str]] = {}
    for p in paths:
        head, sep, _ = p[len(prefix) :].partition("/")
        groups.setdefault(head if sep else "", []).append(p)
    if set(groups) == {""}:
        return _numbered_parts(label, sorted(paths), sizes, max_bytes)
    units: list[Unit] = []
    names: list[str] = []
    held: list[str] = []

    def flush() -> None:
        if held:
            units.append(_unit(_packed_name(prefix, label, names), list(held), sizes))
            names.clear()
            held.clear()

    for key in sorted(groups):
        group = groups[key]
        size = sum(sizes[p] for p in group)
        if key and size > max_bytes:
            flush()
            units.extend(_split_folder(f"{prefix}{key}/", group, sizes, max_bytes))
            continue
        if held and sum(sizes[p] for p in held) + size > max_bytes:
            flush()
        names.append(key)
        held.extend(group)
    flush()
    return units


def split_units(sizes: dict[str, int], max_bytes: int) -> list[Unit]:
    """Split `path -> bytes` into folder-shaped units of at most `max_bytes`.

    A folder that fits is one unit. One that does not is split into its children, and
    neighbouring children are packed together, in name order, while they fit. A flat
    folder that is too big is cut into numbered parts. Every path lands in exactly one unit.
    """
    return _split_folder("", sorted(sizes), sizes, max_bytes) if sizes else []


def review_units(
    repo: Repo, exclude: Sequence[str] = (), unit_kb: int = DEFAULT_UNIT_KB
) -> tuple[list[Unit], list[str]]:
    """The repo's units, and the tracked paths left out of every unit."""
    sizes: dict[str, int] = {}
    skipped: list[str] = []
    for f in tracked_files(repo):
        path = repo.path / f
        if not reviewable(f, exclude) or not path.is_file():
            skipped.append(f)
            continue
        sizes[f] = path.stat().st_size
    return split_units(sizes, unit_kb * 1024), skipped


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _selected(names: str | None) -> list[Repo]:
    repos = list(load_repos())
    if not names:
        return [r for r in repos if r.review]
    wanted = [n.strip() for n in names.split(",") if n.strip()]
    known = {r.name: r for r in repos}
    unknown = [n for n in wanted if n not in known]
    if unknown:
        raise SystemExit(f"not in repos.toml: {', '.join(unknown)}")
    return [known[n] for n in wanted]


def parity_main() -> None:
    """`telemetry --parity [--repos a,b] [--json]`."""
    import argparse

    p = argparse.ArgumentParser(prog="telemetry --parity")
    p.add_argument("--repos", help="Comma-separated names from repos.toml (default: all reviewed)")
    p.add_argument("--json", action="store_true", help="Cells with evidence, as JSON")
    args = p.parse_args()
    matrix = {r.name: audit(r) for r in _selected(args.repos)}
    if args.json:
        json.dump(
            {r: {k: asdict(c) for k, c in cells.items()} for r, cells in matrix.items()},
            sys.stdout,
            indent=2,
        )
        return
    sys.stdout.write(render_matrix(matrix))


def write_units(out_dir: Path, plan: dict[str, dict[str, object]]) -> None:
    """Write `units.json` and one numbered file list per unit under `out_dir/<repo>/units/`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "units.json").write_text(json.dumps(plan, indent=2) + "\n")
    for name, entry in plan.items():
        units = entry["units"]
        assert isinstance(units, list)
        unit_dir = out_dir / name / "units"
        unit_dir.mkdir(parents=True, exist_ok=True)
        for n, u in enumerate(units, 1):
            header = f"# {u['name']} ({len(u['files'])} files, {u['kb']} KB)"
            (unit_dir / f"{n:02d}.txt").write_text("\n".join([header, *u["files"]]) + "\n")


def units_main() -> None:
    """`telemetry --review-units [--repos a,b] [--exclude repo:path,...] [--unit-kb N] [--json]`."""
    import argparse

    p = argparse.ArgumentParser(prog="telemetry --review-units")
    p.add_argument("--repos", help="Comma-separated names from repos.toml (default: all reviewed)")
    p.add_argument(
        "--exclude",
        default="",
        help="Comma-separated repo:path prefixes to leave out, e.g. librarian:data/",
    )
    p.add_argument("--unit-kb", type=int, default=DEFAULT_UNIT_KB)
    p.add_argument("--json", action="store_true")
    p.add_argument("--out", help="Directory to write units.json and <repo>/units/NN.txt into")
    args = p.parse_args()
    exclude: dict[str, list[str]] = {}
    for item in filter(None, (s.strip() for s in args.exclude.split(","))):
        name, sep, path = item.partition(":")
        if not sep or not path:
            raise SystemExit(f"--exclude wants repo:path, got {item!r}")
        exclude.setdefault(name, []).append(path)
    out: dict[str, dict[str, object]] = {}
    for repo in _selected(args.repos):
        if not repo.cloned:
            out[repo.name] = {"error": "not cloned", "units": [], "skipped": 0}
            continue
        units, skipped = review_units(repo, exclude.get(repo.name, ()), args.unit_kb)
        out[repo.name] = {
            "path": str(repo.path),
            "units": [asdict(u) for u in units],
            "skipped": len(skipped),
            "excluded": exclude.get(repo.name, []),
        }
    if args.out:
        write_units(Path(args.out), out)
    if args.json:
        json.dump(out, sys.stdout, indent=2)
        return
    for name, entry in out.items():
        listed = entry["units"]
        assert isinstance(listed, list)
        print(f"## {name}: {len(listed)} units, {entry['skipped']} paths not reviewed")
        if entry.get("error"):
            print(f"- {entry['error']}")
        for u in listed:
            print(f"- {u['name']} ({len(u['files'])} files, {u['kb']} KB)")

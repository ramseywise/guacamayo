"""Which repo a session, a skill or an agent belongs to, read from `repos.toml` and the repos.

The dashboard used to keep its own tables of skill and agent names. They named skills that
no longer exist and missed most of the ones that do. Here the names come from what is on
disk: `.claude/skills/*/SKILL.md` and `.claude/agents/*.md` in every registered repo that is
cloned. A symlinked skill belongs to the repo its real path sits in.

A name that no registered repo defines is "unrecognised": a built-in command, something
from an unregistered repo, or a skill since renamed or deleted. The page counts those and
never prints them, because an unregistered repo may be private. `python -m
telemetry.catalogue` prints them locally.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from telemetry.repos import Repo, load_repos

OTHER = "Other"
IDLE_DAYS = 60
SKILL = "skill"
AGENT = "agent"


@dataclass(frozen=True)
class Entry:
    """One skill or agent defined in a registered repo."""

    name: str
    kind: str
    repo: str
    private: bool
    stage: str = ""
    family: str = ""


# Pipeline stage by name, used when a file's frontmatter has no `stage:`. First match wins.
# The workflow-* skills declare theirs (#184 Phase 4); proto-* is owned by galactus and still
# goes by name.
STAGES = ("Scope", "Plan", "Build", "Review")
NO_STAGE = "No stage"
_STAGE_BY_NAME: tuple[tuple[str, str], ...] = (
    (r"^proto-design$", "Plan"),
    (r"^proto-harden$", "Build"),
    (r"-(scope|research)$", "Scope"),
    (r"-(plan|refine)$", "Plan"),
    (r"-(build|execute)$", "Build"),
    (r"-review$", "Review"),
)
_FRONTMATTER_KEY = re.compile(r"^(stage|family):[ \t]*(.+?)[ \t]*$", re.MULTILINE)


def stage_of(name: str) -> str:
    """The pipeline stage a skill or agent name implies, or `NO_STAGE`."""
    for pattern, stage in _STAGE_BY_NAME:
        if re.search(pattern, name):
            return stage
    return NO_STAGE


def family_of(name: str) -> str:
    """The name's prefix (`workflow-plan` -> `workflow`); a one-word name is its own family."""
    return name.split("-", 1)[0]


def _declared(path: Path) -> dict[str, str]:
    """`stage:` and `family:` from a file's frontmatter, when it declares them."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    head = text[3:].split("\n---", 1)[0]
    return {key: value.strip("\"'") for key, value in _FRONTMATTER_KEY.findall(head)}


# Skills that count as a guardrail in an execution session (the compliance metric).
# Identity and meta skills are left out: counting them once inflated the figure from
# 4.9% to 36% (feedback-log 2026-08-20, C5). The proto-* family and workflow-build joined
# on 2026-12-24 (#184): galactus work runs through them, and was scored as no guardrail.
# The metric reads `skill_runs` (below), so a skill the model started counts too.
GUARDRAIL_SKILLS = frozenset(
    {
        "workflow-execute",
        "workflow-build",
        "workflow-review",
        "code-review",
        "code-debug",
        "code-refactor",
    }
)
GUARDRAIL_CHANGED = "2026-12-24"


def is_guardrail_skill(name: str) -> bool:
    return name in GUARDRAIL_SKILLS or name.startswith("proto-")


@dataclass(frozen=True)
class Usage:
    """Runs of one name in the store. `cost` is 0.0 when no run had cost attributed to it."""

    runs: int
    cost: float
    last: str


def _owner(path: Path, repos: Iterable[Repo]) -> Repo | None:
    """The registered repo whose clone contains *path*."""
    for repo in repos:
        try:
            path.relative_to(repo.path.resolve())
        except ValueError:
            continue
        return repo
    return None


def discover(repos: Iterable[Repo]) -> tuple[Entry, ...]:
    """Every skill and agent the cloned repos define, sorted by repo then name.

    A repo that is not cloned contributes nothing; `missing_clones` names it so the page
    can say so.
    """
    repos = tuple(repos)
    found: set[Entry] = set()
    for repo in repos:
        claude = repo.path / ".claude"
        defined = [(p.parent.name, SKILL, p.parent, p) for p in claude.glob("skills/*/SKILL.md")]
        defined += [(p.stem, AGENT, p, p) for p in claude.glob("agents/*.md")]
        for name, kind, path, source in defined:
            owner = _owner(path.resolve(), repos) or repo
            declared = _declared(source)
            found.add(
                Entry(
                    name,
                    kind,
                    owner.name,
                    owner.visibility == "private",
                    declared.get("stage", ""),
                    declared.get("family", ""),
                )
            )
    return tuple(sorted(found, key=lambda e: (e.repo, e.kind, e.name)))


def missing_clones(repos: Iterable[Repo]) -> list[str]:
    return [repo.name for repo in repos if not repo.cloned]


def owners(entries: Iterable[Entry], kind: str) -> dict[str, list[Entry]]:
    """name -> the entries that define it. More than one means the file is copied."""
    by_name: dict[str, list[Entry]] = {}
    for entry in entries:
        if entry.kind == kind:
            by_name.setdefault(entry.name, []).append(entry)
    return by_name


def primary_repo(row: dict[str, Any], names: frozenset[str] | set[str]) -> str:
    """The one registered repo a session is counted under, or `OTHER`.

    The repo with the most transcript records wins (`session_repos`); a session with no
    breakdown falls back to its launch folder. Every session gets exactly one answer, so
    per-repo totals plus `OTHER` equal the total.
    """
    try:
        touched = json.loads(row.get("session_repos") or "{}")
    except (TypeError, json.JSONDecodeError):
        touched = {}
    if isinstance(touched, dict) and touched:
        ranked = sorted(touched.items(), key=lambda kv: (-_as_int(kv[1]), str(kv[0])))
        top = str(ranked[0][0])
        return top if top in names else OTHER
    folder = Path(str(row.get("project") or "")).name
    return folder if folder in names else OTHER


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def sessions_by_repo(
    rows: Iterable[dict[str, Any]], repos: Iterable[Repo], since: str | None = None
) -> dict[str, int]:
    """Session count per registered repo, in registry order, then `OTHER`. Zeroes are kept."""
    counts = {repo.name: 0 for repo in repos}
    counts[OTHER] = 0
    names = frozenset(counts) - {OTHER}
    for row in rows:
        if since and str(row.get("date") or "") < since:
            continue
        counts[primary_repo(row, names)] += 1
    return counts


def _loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return default
    return value if isinstance(value, type(default)) else default


# Runs per skill are complete from this date: librarian's sync fills `skill_runs` from the
# transcripts it still has (librarian #230). Before it, and in a store without the column,
# the only record of a skill is `skill_costs`, which sees typed slash commands alone.
SKILL_RUNS_SINCE = "2026-11-25"


def skill_runs(row: dict[str, Any]) -> dict[str, int]:
    """Runs per skill name in one session.

    `skill_runs` counts every run, typed or started by the model. Where the column is NULL
    or absent the session falls back to `skill_costs`: one run per name that carries cost,
    which misses every skill the model started. A name with cost and no counted run (a
    built-in command such as `/model`) keeps its one run, so its cost stays on the page.
    """
    costed = dict.fromkeys(_loads(row.get("skill_costs"), {}), 1)
    raw = row.get("skill_runs")
    if raw is None:
        return costed
    counted = {
        str(name): _as_int(by.get("user")) + _as_int(by.get("model"))
        for name, by in _loads(raw, {}).items()
        if isinstance(by, dict)
    }
    return {**costed, **{name: n for name, n in counted.items() if n > 0}}


def skill_usage(
    rows: Iterable[dict[str, Any]],
    since: str | None = None,
    aliases: dict[str, str] | None = None,
) -> dict[str, Usage]:
    """Runs, cost and last run per skill name.

    Runs come from `skill_runs` (see there); cost comes from `skill_costs`, which attributes
    cost to typed slash commands only, so a skill can have runs and no cost.
    """
    aliases = aliases or {}
    acc: dict[str, list[Any]] = {}
    for row in rows:
        day = str(row.get("date") or "")
        if since and day < since:
            continue
        costs = _loads(row.get("skill_costs"), {})
        for name, runs in skill_runs(row).items():
            entry = acc.setdefault(aliases.get(name, name), [0, 0.0, ""])
            entry[0] += runs
            entry[1] += float(costs.get(name) or 0)
            entry[2] = max(entry[2], day)
    return {name: Usage(*vals) for name, vals in acc.items()}


def agent_usage(rows: Iterable[dict[str, Any]], since: str | None = None) -> dict[str, Usage]:
    """Spawns, cost and last spawn per agent type.

    Spawns come from the parent session's `agent_spawns`; cost comes from the subagent
    transcripts' `subagent_costs`, which older transcripts do not attribute to a type.
    """
    acc: dict[str, list[Any]] = {}
    costs: dict[str, float] = {}
    for row in rows:
        day = str(row.get("date") or "")
        if since and day < since:
            continue
        for spawn in _loads(row.get("agent_spawns"), []):
            if not isinstance(spawn, dict) or not spawn.get("type"):
                continue
            entry = acc.setdefault(str(spawn["type"]), [0, ""])
            entry[0] += 1
            entry[1] = max(entry[1], day)
        by_agent = _loads(row.get("subagent_costs"), {}).get("by_agent")
        for name, stats in (by_agent if isinstance(by_agent, dict) else {}).items():
            if isinstance(stats, dict):
                costs[name] = costs.get(name, 0.0) + float(stats.get("cost") or 0)
    return {name: Usage(runs, costs.get(name, 0.0), last) for name, (runs, last) in acc.items()}


@dataclass(frozen=True)
class Row:
    """One catalogue line: a name a public repo defines, with its runs in the window."""

    name: str
    repos: tuple[str, ...]
    usage: Usage | None
    idle: bool


@dataclass(frozen=True)
class Catalogue:
    """One kind (skills or agents) for one window."""

    kind: str
    rows: tuple[Row, ...]
    private_defined: int
    private_usage: Usage
    unrecognised: dict[str, Usage]

    @property
    def unrecognised_usage(self) -> Usage:
        return _sum(self.unrecognised.values())

    @property
    def total_cost(self) -> float:
        used = sum(r.usage.cost for r in self.rows if r.usage)
        return used + self.private_usage.cost + self.unrecognised_usage.cost


def _sum(usages: Iterable[Usage]) -> Usage:
    usages = list(usages)
    return Usage(
        runs=sum(u.runs for u in usages),
        cost=sum(u.cost for u in usages),
        last=max((u.last for u in usages), default=""),
    )


def build(
    kind: str,
    entries: Iterable[Entry],
    usage: dict[str, Usage],
    last_run: dict[str, Usage],
    today: str,
) -> Catalogue:
    """Join what the repos define with what ran.

    *usage* is the window shown; *last_run* is the whole store, so "no runs in 60 days" does
    not depend on which window is selected. A name defined only by private repos is counted,
    never listed. A name with runs and no definition is unrecognised.
    """
    by_name = owners(entries, kind)
    idle_before = (date.fromisoformat(today) - timedelta(days=IDLE_DAYS)).isoformat()
    rows: list[Row] = []
    private: list[Usage] = []
    private_defined = 0
    for name, defs in sorted(by_name.items()):
        public = tuple(sorted({d.repo for d in defs if not d.private}))
        if not public:
            private_defined += 1
            if name in usage:
                private.append(usage[name])
            continue
        last = last_run.get(name)
        rows.append(
            Row(
                name=name,
                repos=public,
                usage=usage.get(name),
                idle=last is None or last.last < idle_before,
            )
        )
    return Catalogue(
        kind=kind,
        rows=tuple(rows),
        private_defined=private_defined,
        private_usage=_sum(private),
        unrecognised={n: u for n, u in usage.items() if n not in by_name},
    )


def main() -> None:
    """Print the catalogue for the whole store, unrecognised names included. Local use only."""
    from telemetry.factstore import read_all

    store = Path("~/workspace/librarian/data/sessions.db").expanduser()
    repos = load_repos()
    rows = read_all(store)
    entries = discover(repos)
    today = max((str(r.get("date") or "") for r in rows), default="1970-01-01")
    for kind, used in ((SKILL, skill_usage(rows)), (AGENT, agent_usage(rows))):
        cat = build(kind, entries, used, used, today)
        print(f"\n== {kind}s: {len(cat.rows)} defined in public repos ==")
        for row in cat.rows:
            runs = f"{row.usage.runs} runs, last {row.usage.last}" if row.usage else "no runs"
            flag = "  [idle]" if row.idle else ""
            copied = "  [copied]" if len(row.repos) > 1 else ""
            print(f"  {row.name:32} {', '.join(row.repos):22} {runs}{flag}{copied}")
        print(f"  private-only: {cat.private_defined} defined, {cat.private_usage.runs} runs")
        print(f"  unrecognised ({len(cat.unrecognised)}):")
        for name, u in sorted(cat.unrecognised.items(), key=lambda kv: -kv[1].cost):
            print(f"    {name:30} {u.runs} runs, last {u.last}")
    print("\nsessions:", sessions_by_repo(rows, repos))
    if gone := missing_clones(repos):
        print("not cloned:", ", ".join(gone))


if __name__ == "__main__":
    main()

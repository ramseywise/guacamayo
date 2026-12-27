"""Move one issue to a workflow status: its label and its project board column together.

The workflow skills used to write the label by hand (`gh issue edit --add-label`) and never
wrote the project's Status field, so the board moved only when somebody asked. Nothing ever
added `in-progress`. This is the one write for a status move, from any governed repo:

    uv run --project ~/workspace/guacamayo telemetry --issue-status kiez#12 in-progress

It reads the issue once, then makes at most three writes: the label swap, adding the issue
to the repo's project when it is on none, and the project's Status field. A step that fails
is reported and the command exits 1: a status that did not move must not read as moved.
`done` is refused for an open issue, because an issue is done when the PR that closes it
has merged, and that is GitHub's write, not this command's.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from telemetry.repos import load_owner, load_repos

# Status name -> (label, project Status option). `done` carries no label: a closed issue
# needs none, and the board's own derivation reads the issue state.
STATUSES: dict[str, tuple[str | None, str]] = {
    "backlog": ("backlog", "Backlog"),
    "refinement": ("refinement", "In Refinement"),
    "blocked": ("blocked", "Blocked"),
    "ready": ("ready", "Ready"),
    "in-progress": ("in-progress", "In Progress"),
    "in-review": ("in-review", "In Review"),
    "done": (None, "Done"),
}
WORKFLOW_LABELS = frozenset(label for label, _ in STATUSES.values() if label)

_TARGET_RE = re.compile(r"^(?P<repo>[A-Za-z0-9_.-]+)#(?P<number>\d+)$")
_DEFAULT_ACTIONS_LOG = Path(__file__).resolve().parents[2] / ".sounding/telemetry/actions.jsonl"

_ISSUE_QUERY = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      id
      state
      labels(first: 50) { nodes { name } }
      projectItems(first: 10) {
        nodes {
          id
          project {
            id
            title
            closed
            field(name: "Status") {
              ... on ProjectV2SingleSelectField { id options { id name } }
            }
          }
        }
      }
    }
  }
  repositoryOwner(login: $owner) {
    ... on ProjectV2Owner {
      projectsV2(first: 50) {
        nodes {
          id
          title
          closed
          field(name: "Status") {
            ... on ProjectV2SingleSelectField { id options { id name } }
          }
        }
      }
    }
  }
}
"""

_ADD_ITEM = """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) { item { id } }
}
"""

_SET_STATUS = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field,
    value: {singleSelectOptionId: $option}
  }) { projectV2Item { id } }
}
"""

_PROJECT_ITEMS = """
query($project: ID!, $cursor: String) {
  node(id: $project) {
    ... on ProjectV2 {
      items(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { name }
          }
          content { ... on Issue { number state repository { name } } }
        }
      }
    }
  }
}
"""

_OWNER_PROJECTS = """
query($owner: String!) {
  repositoryOwner(login: $owner) {
    ... on ProjectV2Owner {
      projectsV2(first: 50) {
        nodes {
          id
          title
          closed
          field(name: "Status") {
            ... on ProjectV2SingleSelectField { id options { id name } }
          }
        }
      }
    }
  }
}
"""

Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


class GhError(RuntimeError):
    """`gh` did not run, exited non-zero, or printed something that is not JSON."""


@dataclass
class Result:
    """What one status move did. `problems` non-empty means the move is incomplete."""

    target: str
    status: str
    done: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)


def _gh(cmd: list[str], run: Runner) -> str:
    try:
        out = run(["gh", *cmd])
    except (subprocess.SubprocessError, OSError) as exc:
        raise GhError(f"gh did not run: {type(exc).__name__}") from exc
    if out.returncode != 0:
        raise GhError(out.stderr.strip() or f"gh exited {out.returncode}")
    return out.stdout


def _graphql(query: str, variables: dict[str, str | int], run: Runner) -> dict[str, Any]:
    cmd = ["api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        # -F sends a number as a number; -f keeps an id that looks numeric a string.
        cmd += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
    try:
        payload = json.loads(_gh(cmd, run))
    except json.JSONDecodeError as exc:
        raise GhError("gh did not print JSON") from exc
    if payload.get("errors"):
        raise GhError("; ".join(str(e.get("message", e)) for e in payload["errors"]))
    return payload.get("data") or {}


def _option_id(project: dict[str, Any], option: str) -> tuple[str, str] | None:
    """(Status field id, option id) for *option* on *project*, matched without case."""
    status_field = project.get("field") or {}
    for candidate in status_field.get("options") or []:
        if candidate["name"].strip().lower() == option.lower():
            return status_field["id"], candidate["id"]
    return None


def _move_labels(
    slug: str, number: int, current: set[str], label: str | None, run: Runner, dry_run: bool
) -> str | None:
    """Swap the workflow label; returns what was done, or None when nothing had to change."""
    remove = sorted((current & WORKFLOW_LABELS) - {label})
    add = label if label and label not in current else None
    if not remove and not add:
        return None
    summary = "label: " + ", ".join([f"+{add}"] * bool(add) + [f"-{name}" for name in remove])
    if dry_run:
        return summary
    if add:
        # Several repos never had the label made. `gh label create` fails when it exists,
        # which is the usual case, so its exit code says nothing and is not read.
        run(["gh", "label", "create", add, "-R", slug, "--description", "Workflow status"])
    cmd = ["issue", "edit", str(number), "-R", slug]
    if add:
        cmd += ["--add-label", add]
    for name in remove:
        cmd += ["--remove-label", name]
    _gh(cmd, run)
    return summary


def _move_board(
    issue: dict[str, Any],
    owner_projects: list[dict[str, Any]],
    repo: str,
    option: str,
    run: Runner,
    dry_run: bool,
) -> tuple[list[str], list[str]]:
    """Set the project Status on every open project the issue is on; add it to the repo's
    project (the one titled as the repo) when it is on none. Returns (done, problems)."""
    done: list[str] = []
    problems: list[str] = []
    items = [
        (node["id"], node["project"])
        for node in (issue.get("projectItems") or {}).get("nodes") or []
        if node.get("project") and not node["project"].get("closed")
    ]
    if not items:
        project = next(
            (p for p in owner_projects if p and not p.get("closed") and p["title"] == repo), None
        )
        if project is None:
            return done, [f"board: no open project titled {repo!r} and the issue is on none"]
        if dry_run:
            done.append(f"board: add to project {project['title']!r}")
            items = [("(new item)", project)]
        else:
            data = _graphql(_ADD_ITEM, {"project": project["id"], "content": issue["id"]}, run)
            items = [(data["addProjectV2ItemById"]["item"]["id"], project)]
            done.append(f"board: added to project {project['title']!r}")
    for item_id, project in items:
        ids = _option_id(project, option)
        if ids is None:
            problems.append(f"board: project {project['title']!r} has no Status option {option!r}")
            continue
        if not dry_run:
            _graphql(
                _SET_STATUS,
                {"project": project["id"], "item": item_id, "field": ids[0], "option": ids[1]},
                run,
            )
        done.append(f"board: {project['title']!r} Status = {option}")
    return done, problems


def move(
    repo: str,
    number: int,
    status: str,
    *,
    owner: str,
    run: Runner = _run,
    dry_run: bool = False,
) -> Result:
    """Move `repo#number` to *status*: label first, then the project board.

    Raises:
        ValueError: *status* is not one of `STATUSES`.
    """
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}; one of {', '.join(STATUSES)}")
    label, option = STATUSES[status]
    result = Result(target=f"{repo}#{number}", status=status)
    try:
        data = _graphql(_ISSUE_QUERY, {"owner": owner, "repo": repo, "number": number}, run)
    except GhError as exc:
        result.problems.append(f"read: {exc}")
        return result
    issue = (data.get("repository") or {}).get("issue")
    if not issue:
        result.problems.append(f"read: no issue {owner}/{repo}#{number}")
        return result
    if status == "done" and issue["state"] != "CLOSED":
        result.problems.append(
            "done: the issue is open. It is done when the PR that closes it merges; "
            "if work is left, the PR says `Part of #N`, not `Closes #N`"
        )
        return result

    current = {node["name"] for node in issue["labels"]["nodes"]}
    try:
        moved = _move_labels(f"{owner}/{repo}", number, current, label, run, dry_run)
        if moved:
            result.done.append(moved)
    except GhError as exc:
        result.problems.append(f"label: {exc}")

    owner_projects = ((data.get("repositoryOwner") or {}).get("projectsV2") or {}).get(
        "nodes"
    ) or []
    try:
        done, problems = _move_board(issue, owner_projects, repo, option, run, dry_run)
        result.done += done
        result.problems += problems
    except GhError as exc:
        result.problems.append(f"board: {exc}")
    return result


@dataclass
class SyncResult:
    """What `sync_closed` found: cards moved (or that would move) and what went wrong."""

    moved: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _closed_not_done(project_id: str, run: Runner) -> list[tuple[str, str]]:
    """(item id, `repo#number`) for every closed issue on the project whose Status is not Done."""
    found: list[tuple[str, str]] = []
    cursor: str | None = None
    while True:
        variables: dict[str, str | int] = {"project": project_id}
        if cursor:
            variables["cursor"] = cursor
        items = (_graphql(_PROJECT_ITEMS, variables, run).get("node") or {}).get("items") or {}
        for node in items.get("nodes") or []:
            content = node.get("content") or {}
            status = (node.get("fieldValueByName") or {}).get("name")
            if content.get("state") == "CLOSED" and status != "Done":
                found.append((node["id"], f"{content['repository']['name']}#{content['number']}"))
        page = items.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            return found
        cursor = page["endCursor"]


def sync_closed(
    repos: set[str], *, owner: str, run: Runner = _run, dry_run: bool = False
) -> SyncResult:
    """Set Status = Done on every closed issue of the governed repos' boards.

    This is what a board's built-in "Item closed" workflow does. The API cannot switch that
    workflow on, so the board job runs this instead. It reads issue state and decides nothing:
    an open issue is never touched, and neither is a project not titled as a governed repo.
    """
    result = SyncResult()
    try:
        data = _graphql(_OWNER_PROJECTS, {"owner": owner}, run)
    except GhError as exc:
        result.problems.append(f"read projects: {exc}")
        return result
    projects = ((data.get("repositoryOwner") or {}).get("projectsV2") or {}).get("nodes") or []
    for project in projects:
        if not project or project.get("closed") or project["title"] not in repos:
            continue
        ids = _option_id(project, "Done")
        if ids is None:
            result.problems.append(f"project {project['title']!r} has no Status option 'Done'")
            continue
        try:
            for item_id, target in _closed_not_done(project["id"], run):
                if not dry_run:
                    _graphql(
                        _SET_STATUS,
                        {
                            "project": project["id"],
                            "item": item_id,
                            "field": ids[0],
                            "option": ids[1],
                        },
                        run,
                    )
                result.moved.append(target)
        except GhError as exc:
            result.problems.append(f"project {project['title']!r}: {exc}")
    return result


def _record_sync(result: SyncResult, actions_log: Path) -> None:
    """One `issue_status_sync` row per run that moved a card or failed; a quiet run writes none."""
    from telemetry.actions import _append_action_log, _log_record

    record = _log_record(
        "issue_status_sync",
        {"moved": len(result.moved)},
        "failed" if result.problems else "applied",
        "; ".join(result.problems),
        ", ".join(result.moved[:50]),
    )
    _append_action_log(record, actions_log, dry_run=False)


def _record(result: Result, actions_log: Path) -> None:
    """One `issue_status` row per move that wrote something, so the loop can count how often
    the pipeline moves the board itself."""
    from telemetry.actions import _append_action_log, _log_record

    repo, _, number = result.target.partition("#")
    record = _log_record(
        "issue_status",
        {"repo": repo, "issue_num": int(number), "status": result.status},
        "applied" if result.ok else "failed",
        "; ".join(result.problems),
        "; ".join(result.done),
    )
    _append_action_log(record, actions_log, dry_run=False)


def _main_sync(args: argparse.Namespace, prefix: str) -> int:
    """`--sync-closed`: 0 clean, 1 a board could not be read or written, 2 bad call."""
    if args.target or args.status:
        print("issue-status: --sync-closed takes no issue and no status", file=sys.stderr)
        return 2
    synced = sync_closed({r.name for r in load_repos()}, owner=load_owner(), dry_run=args.dry_run)
    for target in synced.moved:
        print(f"{prefix}{target} board: Status = Done (issue is closed)")
    if not synced.moved and not synced.problems:
        print(f"{prefix}every closed issue on the governed boards is already Done")
    for line in synced.problems:
        print(f"issue-status: {line}", file=sys.stderr)
    if not args.dry_run and (synced.moved or synced.problems):
        _record_sync(synced, args.actions_log)
    return 1 if synced.problems else 0


def main(argv: Sequence[str]) -> int:
    """`telemetry --issue-status <repo>#<N> <status>`. 0 moved, 1 incomplete, 2 bad call."""
    p = argparse.ArgumentParser(
        prog="telemetry --issue-status",
        description="Move one issue to a workflow status: label and project board together.",
    )
    p.add_argument("target", nargs="?", help="<repo>#<number>, the repo as named in repos.toml")
    p.add_argument("status", nargs="?", choices=sorted(STATUSES))
    p.add_argument(
        "--sync-closed",
        action="store_true",
        help="Instead of moving one issue: set every closed issue on the governed boards to Done",
    )
    p.add_argument("--dry-run", action="store_true", help="Read the issue, write nothing")
    p.add_argument("--actions-log", type=Path, default=_DEFAULT_ACTIONS_LOG)
    args = p.parse_args(list(argv))
    prefix = "[dry-run] " if args.dry_run else ""

    if args.sync_closed:
        return _main_sync(args, prefix)
    if not args.target or not args.status:
        print("issue-status: give <repo>#<number> and a status, or --sync-closed", file=sys.stderr)
        return 2

    match = _TARGET_RE.match(args.target)
    if not match:
        print(f"issue-status: {args.target!r} is not <repo>#<number>", file=sys.stderr)
        return 2
    repo, number = match["repo"], int(match["number"])
    governed = {r.name for r in load_repos()}
    if repo not in governed:
        print(
            f"issue-status: {repo!r} is not in repos.toml ({', '.join(sorted(governed))})",
            file=sys.stderr,
        )
        return 2

    result = move(repo, number, args.status, owner=load_owner(), dry_run=args.dry_run)
    for line in result.done:
        print(f"{prefix}{result.target} {line}")
    if result.ok and not result.done:
        print(f"{prefix}{result.target} already {args.status}")
    for line in result.problems:
        print(f"issue-status: {result.target} {line}", file=sys.stderr)
    if not args.dry_run and (result.done or result.problems):
        _record(result, args.actions_log)
    return 0 if result.ok else 1

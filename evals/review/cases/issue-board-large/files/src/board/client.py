"""A thin wrapper around a gh-like command line client."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

Runner = Callable[[list[str]], str]

LIMIT = 500
ISSUE_FIELDS = "number,title,state,labels"
PR_FIELDS = "number,state,mergedAt,closingIssuesReferences"


class ClientError(RuntimeError):
    """The CLI failed or returned something that is not the expected JSON."""


def subprocess_runner(args: list[str]) -> str:
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ClientError(f"could not run {args[0]}: {exc}") from exc
    if done.returncode != 0:
        raise ClientError(f"{' '.join(args[:3])} exited {done.returncode}: {done.stderr.strip()}")
    return done.stdout


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    state: str  # "open" or "closed"
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class PullRequest:
    """A pull request as the CLI reports it.

    `state` is "open" or "closed". A closed pull request may have been closed without being
    merged: `merged_at` is None unless it was merged, and is the only merge signal. `closes`
    holds the numbers of the issues the pull request closes.
    """

    number: int
    state: str
    merged_at: str | None
    closes: tuple[int, ...] = ()


def _state(raw: object) -> str:
    return "open" if str(raw).upper() == "OPEN" else "closed"


def _issue(row: dict) -> Issue:
    return Issue(
        number=int(row["number"]),
        title=str(row["title"]),
        state=_state(row["state"]),
        labels=tuple(str(label["name"]) for label in row.get("labels") or []),
    )


def _pull_request(row: dict) -> PullRequest:
    return PullRequest(
        number=int(row["number"]),
        state=_state(row["state"]),
        merged_at=row.get("mergedAt") or None,
        closes=tuple(int(ref["number"]) for ref in row.get("closingIssuesReferences") or []),
    )


class GhClient:
    def __init__(self, runner: Runner = subprocess_runner) -> None:
        self._runner = runner

    def _rows(self, args: list[str], build: Callable[[dict], object]) -> list:
        output = self._runner(["gh", *args])
        try:
            data = json.loads(output)
            if not isinstance(data, list):
                raise ClientError(f"gh {args[0]} {args[1]}: expected a JSON list")
            if len(data) >= LIMIT:
                raise ClientError(f"gh {args[0]} {args[1]} returned {LIMIT} rows, may be truncated")
            return [build(row) for row in data]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise ClientError(f"gh {args[0]} {args[1]}: unexpected output: {exc}") from exc

    def list_issues(self, repo: str) -> list[Issue]:
        args = ["issue", "list", "--repo", repo, "--state", "all"]
        return self._rows([*args, "--limit", str(LIMIT), "--json", ISSUE_FIELDS], _issue)

    def list_pull_requests(self, repo: str) -> list[PullRequest]:
        """Every pull request of the repository, in one call."""
        args = ["pr", "list", "--repo", repo, "--state", "all"]
        return self._rows([*args, "--limit", str(LIMIT), "--json", PR_FIELDS], _pull_request)

    def pull_requests_for_issue(self, repo: str, number: int) -> list[PullRequest]:
        args = ["pr", "list", "--repo", repo, "--state", "all", "--search", f"closes #{number}"]
        rows = self._rows([*args, "--limit", str(LIMIT), "--json", PR_FIELDS], _pull_request)
        return [pr for pr in rows if number in pr.closes]

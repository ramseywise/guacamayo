"""Place each issue in a column and gather the cards of one repository."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from board.artifacts import count_artifacts
from board.client import Issue, PullRequest
from board.registry import Repo

COLUMNS = ("backlog", "in_progress", "in_review", "merged", "closed")
IN_PROGRESS_LABEL = "in-progress"


@dataclass(frozen=True)
class Card:
    issue: Issue
    column: str
    artifacts: int | None
    prs: tuple[PullRequest, ...]


@dataclass(frozen=True)
class RepoBoard:
    repo: Repo
    cards: list[Card]

    def counts(self) -> dict[str, int]:
        tally = Counter(card.column for card in self.cards)
        return {column: tally[column] for column in COLUMNS}


def derive_column(issue: Issue, prs: list[PullRequest]) -> str:
    if any(pr.merged_at is not None for pr in prs):
        return "merged"
    if issue.state == "closed":
        return "closed"
    if any(pr.state == "open" for pr in prs):
        return "in_review"
    if IN_PROGRESS_LABEL in issue.labels:
        return "in_progress"
    return "backlog"


def make_card(repo: Repo, issue: Issue, prs: list[PullRequest]) -> Card:
    return Card(
        issue=issue,
        column=derive_column(issue, prs),
        artifacts=count_artifacts(repo, issue.number),
        prs=tuple(prs),
    )

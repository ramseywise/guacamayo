"""Actions the board suggests a person takes. It never performs them."""

from __future__ import annotations

from dataclasses import dataclass

from board.columns import RepoBoard

CLOSE_ISSUE = "close_issue"


@dataclass(frozen=True)
class Proposal:
    repo: str
    issue: int
    action: str
    reason: str


def propose(boards: list[RepoBoard]) -> list[Proposal]:
    proposals: list[Proposal] = []
    for board in boards:
        for card in board.cards:
            if card.issue.state != "open":
                continue
            done = next((pr for pr in card.prs if pr.merged_at is not None), None)
            if done is None:
                continue
            reason = f"pull request #{done.number} was merged"
            proposals.append(Proposal(board.repo.name, card.issue.number, CLOSE_ISSUE, reason))
    return proposals


def format_proposals(proposals: list[Proposal]) -> str:
    if not proposals:
        return "no proposals"
    return "\n".join(f"{p.action} {p.repo}#{p.issue}: {p.reason}" for p in proposals)

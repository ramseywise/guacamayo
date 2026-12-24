"""Render the public HTML page."""

from __future__ import annotations

import html

from board.columns import COLUMNS, Card, RepoBoard
from board.registry import public_label

COLUMN_TITLES = {
    "backlog": "Backlog",
    "in_progress": "In progress",
    "in_review": "In review",
    "merged": "Merged",
    "closed": "Closed",
}


def artifact_text(count: int | None) -> str:
    if count is None:
        return "unknown"
    if count == 0:
        return "not started"
    return f"{count} artifact" + ("" if count == 1 else "s")


def render_card(card: Card) -> str:
    title = html.escape(card.issue.title)
    return f"<li>#{card.issue.number} {title} ({artifact_text(card.artifacts)})</li>"


def render_repo(board: RepoBoard) -> str:
    parts = ["<section>", f"<h2>{html.escape(public_label(board.repo))}</h2>"]
    for column in COLUMNS:
        cards = [card for card in board.cards if card.column == column]
        parts.append(f"<h3>{COLUMN_TITLES[column]} ({len(cards)})</h3>")
        if board.repo.is_private:
            continue
        parts.append("<ul>")
        parts.extend(render_card(card) for card in cards)
        parts.append("</ul>")
    parts.append("</section>")
    return "\n".join(parts)


def render_page(boards: list[RepoBoard], generated_on: str) -> str:
    sections = "\n".join(render_repo(board) for board in boards)
    return (
        "<!doctype html>\n<html lang=\"en\">\n<head><meta charset=\"utf-8\">"
        "<title>Issue board</title></head>\n<body>\n<h1>Issue board</h1>\n"
        f"<p>Generated {html.escape(generated_on)}</p>\n{sections}\n</body>\n</html>\n"
    )

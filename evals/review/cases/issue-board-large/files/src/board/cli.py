"""Command line entry point: `board --registry FILE render|propose`."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from board.client import ClientError, GhClient, Runner, subprocess_runner
from board.columns import RepoBoard, make_card
from board.proposals import format_proposals, propose
from board.registry import Repo, load_registry
from board.render import render_page


def load_board(repo: Repo, client: GhClient) -> RepoBoard:
    issues = client.list_issues(repo.name)
    cards = []
    for issue in issues:
        prs = client.pull_requests_for_issue(repo.name, issue.number)
        cards.append(make_card(repo, issue, prs))
    return RepoBoard(repo, cards)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="board")
    parser.add_argument("--registry", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    render = commands.add_parser("render", help="write the public HTML page")
    render.add_argument("--out", type=Path, required=True)
    commands.add_parser("propose", help="print suggested actions")
    return parser


def main(
    argv: list[str] | None = None,
    runner: Runner = subprocess_runner,
    today: date | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    try:
        client = GhClient(runner)
        boards = [load_board(repo, client) for repo in load_registry(args.registry)]
        if args.command == "render":
            page = render_page(boards, (today or date.today()).isoformat())
            args.out.write_text(page, encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            print(format_proposals(propose(boards)))
    except (ClientError, ValueError, OSError) as exc:
        print(f"board: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

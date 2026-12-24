"""Command line entry point: `board --registry FILE render|propose`."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from board.client import ClientError, GhClient, PullRequest, Runner, subprocess_runner
from board.columns import RepoBoard, make_card
from board.proposals import format_proposals, propose
from board.registry import Repo, load_registry
from board.render import render_page


def load_board(repo: Repo, client: GhClient) -> RepoBoard:
    issues = client.list_issues(repo.name)
    prs_by_issue: dict[int, list[PullRequest]] = {}
    for pr in client.list_pull_requests(repo.name):
        for number in pr.closes:
            prs_by_issue.setdefault(number, []).append(pr)
    cards = [make_card(repo, issue, prs_by_issue.get(issue.number, [])) for issue in issues]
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

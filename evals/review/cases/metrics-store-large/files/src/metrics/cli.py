"""Command line: ingest transcripts, import notes, print tiles."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from metrics.ingest_notes import NotesError, import_notes
from metrics.ingest_transcripts import TranscriptError, ingest_directory
from metrics.paths import default_store_path
from metrics.schema import connect, open_existing
from metrics.tiles import compute_tiles, render

LOCAL_STORE = Path("data") / "sessions.db"


def _add_store_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--store",
        type=Path,
        default=default_store_path(),
        help="path of the sessions store (default: %(default)s)",
    )


def _run_ingest_transcripts(args: argparse.Namespace) -> int:
    conn = connect(args.store)
    report = ingest_directory(conn, args.directory)
    print(f"ingested {len(report.ingested)} sessions into {args.store}")
    for name, reason in report.failures:
        print(f"failed {name}: {reason}", file=sys.stderr)
    return 1 if report.failures else 0


def _run_ingest_notes(args: argparse.Namespace) -> int:
    conn = connect(args.store)
    count = import_notes(conn, args.file)
    print(f"imported {count} notes into {args.store}")
    return 0


def _run_tiles(args: argparse.Namespace) -> int:
    conn = open_existing(args.store)
    print(render(compute_tiles(conn)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="metrics")
    commands = parser.add_subparsers(dest="command", required=True)

    transcripts = commands.add_parser("ingest-transcripts", help="ingest *.jsonl transcripts")
    transcripts.add_argument("directory", type=Path)
    _add_store_option(transcripts)
    transcripts.set_defaults(handler=_run_ingest_transcripts)

    notes = commands.add_parser("ingest-notes", help="import notes and ratings")
    notes.add_argument("file", type=Path)
    _add_store_option(notes)
    notes.set_defaults(handler=_run_ingest_notes)

    tiles = commands.add_parser("tiles", help="print the dashboard tiles")
    tiles.add_argument(
        "--store",
        type=Path,
        default=LOCAL_STORE,
        help="path of the sessions store (default: %(default)s)",
    )
    tiles.set_defaults(handler=_run_tiles)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (TranscriptError, NotesError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

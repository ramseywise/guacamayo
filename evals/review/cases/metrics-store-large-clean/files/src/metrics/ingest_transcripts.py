"""Ingest session transcripts (JSON lines) into the store."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from metrics.store import upsert_session


class TranscriptError(ValueError):
    """A transcript is malformed and cannot be turned into a session row."""


@dataclass(frozen=True)
class ParsedSession:
    session_id: str
    values: dict[str, Any]


@dataclass
class IngestReport:
    ingested: list[str] = field(default_factory=list)
    failures: list[tuple[str, str]] = field(default_factory=list)


def _parse_time(raw: Any, line_no: int) -> datetime:
    try:
        moment = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise TranscriptError(f"line {line_no}: bad timestamp {raw!r}") from exc
    if moment.tzinfo is None:
        raise TranscriptError(f"line {line_no}: timestamp {raw!r} has no timezone")
    return moment


def _require_text(event: dict[str, Any], key: str, line_no: int) -> str:
    value = event.get(key)
    if not isinstance(value, str) or not value:
        raise TranscriptError(f"line {line_no}: {event.get('type')} needs a text {key!r}")
    return value


def parse_transcript(lines: Iterable[str]) -> ParsedSession:
    session_id: str | None = None
    repo = ""
    started: datetime | None = None
    ended: datetime | None = None
    tool_calls = 0
    compact_tokens = 0
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TranscriptError(f"line {line_no}: not JSON ({exc.msg})") from exc
        if not isinstance(event, dict):
            raise TranscriptError(f"line {line_no}: expected an object")
        kind = event.get("type")
        if kind == "session_start":
            session_id = _require_text(event, "session_id", line_no)
            repo = _require_text(event, "repo", line_no)
            started = _parse_time(event.get("ts"), line_no)
        elif kind == "tool_use":
            tool_calls += 1
        elif kind == "compact":
            tokens = event.get("tokens")
            if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
                raise TranscriptError(f"line {line_no}: compact needs a non-negative 'tokens'")
            compact_tokens += tokens
        elif kind == "session_end":
            ended = _parse_time(event.get("ts"), line_no)
    if session_id is None or started is None:
        raise TranscriptError("no session_start event")
    duration = None
    if ended is not None:
        duration = (ended - started).total_seconds()
        if duration < 0:
            raise TranscriptError("session_end is before session_start")
    return ParsedSession(
        session_id,
        {
            "started_at": started.isoformat(),
            "repo": repo,
            "duration_s": duration,
            "tool_calls": tool_calls,
            "compact_tokens": compact_tokens,
        },
    )


def ingest_file(conn: sqlite3.Connection, path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as handle:
            parsed = parse_transcript(handle)
    except UnicodeDecodeError as exc:
        raise TranscriptError("not UTF-8 text") from exc
    upsert_session(conn, parsed.session_id, parsed.values)
    return parsed.session_id


def ingest_directory(conn: sqlite3.Connection, directory: Path) -> IngestReport:
    """Ingest every transcript in `directory`; a bad one is recorded and the rest go on."""
    if not directory.is_dir():
        raise NotADirectoryError(f"not a directory: {directory}")
    report = IngestReport()
    for path in sorted(directory.glob("*.jsonl")):
        try:
            report.ingested.append(ingest_file(conn, path))
        except TranscriptError as exc:
            report.failures.append((path.name, str(exc)))
    return report

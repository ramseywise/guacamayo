"""Import free-text notes and ratings for sessions."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from metrics.store import upsert_session


class NotesError(ValueError):
    """A notes file is malformed."""


def _parse_entry(index: int, entry: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(entry, dict):
        raise NotesError(f"entry {index}: expected an object")
    session_id = entry.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise NotesError(f"entry {index}: needs a text 'session_id'")
    values: dict[str, Any] = {}
    if "note" in entry:
        if not isinstance(entry["note"], str):
            raise NotesError(f"entry {index}: 'note' must be text")
        values["note"] = entry["note"]
    if "rating" in entry:
        rating = entry["rating"]
        if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
            raise NotesError(f"entry {index}: 'rating' must be an integer from 1 to 5")
        values["rating"] = rating
    if not values:
        raise NotesError(f"entry {index}: has neither 'note' nor 'rating'")
    return session_id, values


def parse_notes(text: str) -> list[tuple[str, dict[str, Any]]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise NotesError(f"not JSON ({exc.msg})") from exc
    if not isinstance(data, list):
        raise NotesError("expected a list of entries")
    return [_parse_entry(index, entry) for index, entry in enumerate(data)]


def import_notes(conn: sqlite3.Connection, path: Path) -> int:
    """Import a notes file; returns how many entries were written. Nothing is written if
    any entry is invalid."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise NotesError("not UTF-8 text") from exc
    entries = parse_notes(text)
    for session_id, values in entries:
        upsert_session(conn, session_id, values)
    return len(entries)

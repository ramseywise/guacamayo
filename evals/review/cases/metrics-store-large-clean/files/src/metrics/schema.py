"""Table layout and connection helpers for the sessions store."""

from __future__ import annotations

import sqlite3
from pathlib import Path

TRANSCRIPT_COLUMNS = ("started_at", "repo", "duration_s", "tool_calls", "compact_tokens")
NOTES_COLUMNS = ("note", "rating")
DATA_COLUMNS = TRANSCRIPT_COLUMNS + NOTES_COLUMNS

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    started_at TEXT,
    repo TEXT,
    duration_s REAL,
    tool_calls INTEGER,
    note TEXT,
    rating INTEGER CHECK (rating BETWEEN 1 AND 5)
)
"""

# Columns added after the first release. Rows written before the column existed read NULL.
_ADDED_COLUMNS = {
    "compact_tokens": "ALTER TABLE sessions ADD COLUMN compact_tokens INTEGER",
}


class StoreNotFoundError(FileNotFoundError):
    """Raised when a reader is pointed at a store file that does not exist."""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_CREATE_TABLE)
    present = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    for column, statement in _ADDED_COLUMNS.items():
        if column not in present:
            conn.execute(statement)
    conn.commit()


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


def connect(path: Path) -> sqlite3.Connection:
    """Open the store for writing, creating the file and its folder when missing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return _open(path)


def open_existing(path: Path) -> sqlite3.Connection:
    """Open a store that must already exist; a reader never creates one."""
    if not path.is_file():
        raise StoreNotFoundError(f"no store at {path}")
    return _open(path)

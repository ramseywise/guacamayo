"""Reading and writing session rows."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from metrics.schema import DATA_COLUMNS


def upsert_session(conn: sqlite3.Connection, session_id: str, values: Mapping[str, Any]) -> None:
    """Create the session row or update the columns in `values`; other columns are kept."""
    unknown = set(values) - set(DATA_COLUMNS)
    if unknown:
        raise ValueError(f"unknown session columns: {sorted(unknown)}")
    names = list(values)
    columns = ", ".join(["session_id", *names])
    marks = ", ".join("?" for _ in range(len(names) + 1))
    if names:
        action = "DO UPDATE SET " + ", ".join(f"{name} = excluded.{name}" for name in names)
    else:
        action = "DO NOTHING"
    sql = (
        f"INSERT INTO sessions ({columns}) VALUES ({marks}) "
        f"ON CONFLICT(session_id) {action}"
    )
    with conn:
        conn.execute(sql, [session_id, *values.values()])


def get_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()


def list_sessions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM sessions ORDER BY started_at, session_id").fetchall()

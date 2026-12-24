"""Dashboard numbers computed from the sessions store."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Tile:
    name: str
    value: float | None
    rows: int  # how many rows the value was computed from


def session_count(conn: sqlite3.Connection) -> Tile:
    (count,) = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
    return Tile("sessions", float(count), count)


def _average(conn: sqlite3.Connection, name: str, column: str) -> Tile:
    """Mean of `column` over the rows where it is recorded."""
    mean, rows = conn.execute(f"SELECT AVG({column}), COUNT({column}) FROM sessions").fetchone()
    return Tile(name, mean, rows)


def average_duration(conn: sqlite3.Connection) -> Tile:
    return _average(conn, "average duration (s)", "duration_s")


def average_tool_calls(conn: sqlite3.Connection) -> Tile:
    return _average(conn, "average tool calls", "tool_calls")


def average_compact_tokens(conn: sqlite3.Connection) -> Tile:
    total, count = conn.execute(
        "SELECT COALESCE(SUM(COALESCE(compact_tokens, 0)), 0), COUNT(*) FROM sessions"
    ).fetchone()
    return Tile("average compact tokens", total / count if count else None, count)


def average_rating(conn: sqlite3.Connection) -> Tile:
    return _average(conn, "average rating", "rating")


def compute_tiles(conn: sqlite3.Connection) -> list[Tile]:
    return [
        session_count(conn),
        average_duration(conn),
        average_tool_calls(conn),
        average_compact_tokens(conn),
        average_rating(conn),
    ]


def render(tiles: list[Tile]) -> str:
    lines = []
    for tile in tiles:
        value = "n/a" if tile.value is None else f"{tile.value:.1f}"
        lines.append(f"{tile.name}: {value} ({tile.rows} rows)")
    return "\n".join(lines)

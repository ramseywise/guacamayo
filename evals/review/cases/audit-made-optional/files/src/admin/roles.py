"""Role changes. The only writer of the roles table (see SANYI.md)."""

import sqlite3
from datetime import UTC, datetime


def set_role(
    conn: sqlite3.Connection, actor_id: str, user_id: str, role: str, audit: bool = True
) -> None:
    """Give ``user_id`` a role. Callers have already checked that the actor is an admin."""
    with conn:
        conn.execute(
            "INSERT INTO roles (user_id, role) VALUES (?, ?) "
            "ON CONFLICT (user_id) DO UPDATE SET role = excluded.role",
            (user_id, role),
        )
        if audit:
            conn.execute(
                "INSERT INTO audit_events (at, actor_id, user_id, action) VALUES (?, ?, ?, ?)",
                (datetime.now(UTC).isoformat(), actor_id, user_id, f"role={role}"),
            )

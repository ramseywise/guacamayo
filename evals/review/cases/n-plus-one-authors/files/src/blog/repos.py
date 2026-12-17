"""Database access."""

import sqlite3


class PostRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def newest(self, limit: int) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT id, title, author_id FROM posts ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()


class UserRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, user_id: int) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT id, display_name FROM users WHERE id = ?", (user_id,)
        ).fetchone()

    def get_many(self, user_ids: set[int]) -> dict[int, sqlite3.Row]:
        marks = ",".join("?" * len(user_ids))
        rows = self._conn.execute(
            f"SELECT id, display_name FROM users WHERE id IN ({marks})", tuple(user_ids)
        )
        return {r["id"]: r for r in rows}

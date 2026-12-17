"""Read access to the orders table."""

import sqlite3


class OrderStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.row_factory = sqlite3.Row

    def fetch(self, customer_id: str, limit: int, offset: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT id, placed_at, total_cents FROM orders WHERE customer_id = ? "
            "ORDER BY placed_at DESC, id DESC LIMIT ? OFFSET ?",
            (customer_id, limit, offset),
        )
        return [dict(r) for r in rows]

    def count(self, customer_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM orders WHERE customer_id = ?", (customer_id,)
        ).fetchone()
        return row[0]

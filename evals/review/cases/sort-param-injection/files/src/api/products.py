"""Product search endpoint."""

import sqlite3

from fastapi import APIRouter, Depends, Query

from api.deps import get_conn

router = APIRouter()


@router.get("/products")
def search_products(
    q: str = Query(min_length=1, max_length=80),
    sort: str = "name",
    limit: int = Query(default=20, ge=1, le=100),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict]:
    rows = conn.execute(
        f"SELECT id, name, price_cents FROM products WHERE name LIKE ? ORDER BY {sort} LIMIT ?",
        (f"%{q}%", limit),
    ).fetchall()
    return [{"id": r[0], "name": r[1], "price_cents": r[2]} for r in rows]

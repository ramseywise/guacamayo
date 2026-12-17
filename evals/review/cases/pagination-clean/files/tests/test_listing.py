import sqlite3

import pytest

from orders.listing import MAX_PER_PAGE, list_orders
from orders.store import OrderStore


@pytest.fixture
def store():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE orders (id INTEGER, customer_id TEXT, placed_at TEXT, total_cents INT)")
    rows = [(n, "c1", f"2026-01-{n:02d}", 100 * n) for n in range(1, 8)]
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", [*rows, (99, "c2", "2026-01-01", 5)])
    return OrderStore(conn)


def ids(page):
    return [item["id"] for item in page.items]


def test_pages_cover_every_order_once(store):
    pages = [ids(list_orders(store, "c1", page=n, per_page=3)) for n in (1, 2, 3, 4)]
    assert pages == [[7, 6, 5], [4, 3, 2], [1], []]


def test_total_counts_only_this_customer(store):
    assert list_orders(store, "c1", per_page=3).total == 7


def test_page_size_is_clamped(store):
    assert list_orders(store, "c1", per_page=0).per_page == 1
    assert list_orders(store, "c1", per_page=10_000).per_page == MAX_PER_PAGE


def test_page_zero_is_rejected(store):
    with pytest.raises(ValueError, match="page must be"):
        list_orders(store, "c1", page=0)

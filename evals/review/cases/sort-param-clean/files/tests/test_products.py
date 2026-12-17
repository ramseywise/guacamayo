import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_conn
from api.products import router


@pytest.fixture
def client():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("CREATE TABLE products (id INT, name TEXT, price_cents INT, created_at TEXT)")
    conn.executemany(
        "INSERT INTO products VALUES (?, ?, ?, ?)",
        [(1, "red mug", 700, "2026-01-01"), (2, "blue mug", 900, "2026-01-02")],
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_conn] = lambda: conn
    return TestClient(app)


@pytest.mark.parametrize(
    ("sort", "expected"), [("name", [2, 1]), ("price", [1, 2]), ("newest", [2, 1])]
)
def test_sorts(client, sort, expected):
    body = client.get("/products", params={"q": "mug", "sort": sort}).json()
    assert [p["id"] for p in body] == expected


def test_unknown_sort_is_rejected(client):
    assert client.get("/products", params={"q": "mug", "sort": "id; DROP"}).status_code == 400


def test_limit_is_applied(client):
    assert len(client.get("/products", params={"q": "mug", "limit": 1}).json()) == 1

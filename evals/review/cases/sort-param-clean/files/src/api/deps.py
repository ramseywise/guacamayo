"""Request-scoped dependencies."""

import sqlite3
from collections.abc import Iterator

from api.settings import settings


def get_conn() -> Iterator[sqlite3.Connection]:
    # FastAPI may open, use and close this on different threadpool threads, one at a time.
    conn = sqlite3.connect(settings.db_path, check_same_thread=False)
    try:
        yield conn
    finally:
        conn.close()

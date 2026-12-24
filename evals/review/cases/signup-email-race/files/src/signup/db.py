"""Queries on the accounts table. Each call is one statement in its own transaction."""

from signup.pool import pool


def account_id_for(email: str) -> int | None:
    row = pool.fetch_one("SELECT id FROM accounts WHERE email = %s", (email,))
    return row[0] if row else None


def insert_account(email: str, password_hash: str) -> int:
    row = pool.fetch_one(
        "INSERT INTO accounts (email, password_hash) VALUES (%s, %s) RETURNING id",
        (email, password_hash),
    )
    return row[0]

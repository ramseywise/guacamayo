"""Queries on the accounts table. Each call is one statement in its own transaction."""

from signup.pool import pool


def insert_account(email: str, password_hash: str) -> int | None:
    """Insert the account and return its id, or None when the address already has one.

    `accounts.email` is UNIQUE, so of two inserts for one address exactly one gets a row.
    """
    row = pool.fetch_one(
        "INSERT INTO accounts (email, password_hash) VALUES (%s, %s) "
        "ON CONFLICT (email) DO NOTHING RETURNING id",
        (email, password_hash),
    )
    return row[0] if row else None

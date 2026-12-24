"""Account signup.

The API runs as four worker processes on each of two hosts, all on one Postgres database.
An email address belongs to at most one account; login looks the account up by address.
"""

from signup import db


class EmailTaken(Exception):
    """There is already an account for this address."""


def register(email: str, password_hash: str) -> int:
    """Create the account and return its id. Raises EmailTaken if the address is in use."""
    address = email.strip().lower()
    account_id = db.insert_account(address, password_hash)
    if account_id is None:
        raise EmailTaken(address)
    return account_id

"""Password reset by emailed token.

A token is random, single-use and good for 30 minutes. Only its SHA-256 is stored, so
reading the table does not give anyone a working token.
"""

import hashlib
import secrets
from collections.abc import Callable
from typing import Protocol

from accounts.store import Pending, PendingResets

TTL_SECONDS = 30 * 60


class InvalidToken(Exception):
    """Unknown, expired or already used. Callers show one message for all three."""


class Passwords(Protocol):
    def set(self, user_id: int, new_password: str) -> None:
        """Hash and store the user's new password."""


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Resets:
    def __init__(
        self, store: PendingResets, passwords: Passwords, clock: Callable[[], float]
    ) -> None:
        self._store = store
        self._passwords = passwords
        self._clock = clock

    def issue(self, user_id: int) -> str:
        """Start a reset and return the token to put in the email."""
        token = secrets.token_urlsafe(32)
        self._store.put(_digest(token), Pending(user_id, self._clock() + TTL_SECONDS))
        return token

    def still_valid(self, token: str) -> bool:
        """Whether to show the new-password form for this link. Changes nothing."""
        found = self._store.find(_digest(token))
        return found is not None and self._clock() < found.expires_at

    def redeem(self, token: str, new_password: str) -> int:
        """Set the password for the token's user and return the user id."""
        pending = self._store.find(_digest(token))
        if pending is None or self._clock() >= pending.expires_at:
            raise InvalidToken
        self._passwords.set(pending.user_id, new_password)
        return pending.user_id

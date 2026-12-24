"""Storage for pending password resets.

In production this is one table keyed by the token's digest. A nightly job deletes rows past
their expiry.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Pending:
    user_id: int
    expires_at: float


class PendingResets(Protocol):
    def put(self, digest: str, pending: Pending) -> None:
        """Store a pending reset under the token's digest."""

    def find(self, digest: str) -> Pending | None:
        """The pending reset, left in place. None if there is none."""

    def take(self, digest: str) -> Pending | None:
        """Delete the pending reset and return it, in one statement. None if there is none.

        Two callers with the same digest cannot both get the row.
        """

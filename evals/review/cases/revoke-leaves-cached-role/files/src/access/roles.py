"""Which roles a user holds. Read on every request, so the answer is cached."""

import time

from access import db

CACHE_SECONDS = 3600
_cache: dict[int, tuple[float, frozenset[str]]] = {}


def roles_of(user_id: int) -> frozenset[str]:
    """The user's roles, at most CACHE_SECONDS old."""
    hit = _cache.get(user_id)
    now = time.monotonic()
    if hit is not None and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    roles = frozenset(db.role_names(user_id))
    _cache[user_id] = (now, roles)
    return roles


def forget(user_id: int) -> None:
    """Drop the cached roles for one user, so the next read comes from the database."""
    _cache.pop(user_id, None)


def has_role(user_id: int, role: str) -> bool:
    return role in roles_of(user_id)

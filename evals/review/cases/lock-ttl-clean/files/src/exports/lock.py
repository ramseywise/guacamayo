"""A single-holder lock in Redis."""

import secrets

from redis import Redis

_RELEASE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


def acquire(redis: Redis, name: str, ttl_ms: int) -> str | None:
    """Take the lock for `ttl_ms` milliseconds. Returns a token, or None if it is held."""
    token = secrets.token_hex(16)
    if redis.set(f"lock:{name}", token, nx=True, px=ttl_ms):
        return token
    return None


def release(redis: Redis, name: str, token: str) -> None:
    """Give the lock back, but only if `token` still holds it."""
    redis.eval(_RELEASE, 1, f"lock:{name}", token)

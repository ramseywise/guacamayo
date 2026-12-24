"""Nightly export of orders to object storage."""

import logging
from typing import Protocol

from redis import Redis

from exports.config import EXPORT_LOCK_TTL, EXPORT_PREFIX
from exports.lock import acquire, release

log = logging.getLogger(__name__)
LOCK_NAME = "nightly-export"


class Warehouse(Protocol):
    def orders_for(self, day: str) -> list[dict]: ...


class Bucket(Protocol):
    def write_lines(self, key: str, rows: list[dict]) -> None: ...


def run_export(redis: Redis, warehouse: Warehouse, bucket: Bucket, day: str) -> int:
    """Write one day's orders to the bucket and return how many rows were written.

    Only one export may run at a time: two runs write the same object key, and the later
    one replaces what the earlier one wrote part-way through.
    """
    token = acquire(redis, LOCK_NAME, EXPORT_LOCK_TTL * 1000)
    if token is None:
        log.info("export for %s skipped: another run holds the lock", day)
        return 0
    try:
        rows = warehouse.orders_for(day)
        bucket.write_lines(f"{EXPORT_PREFIX}/{day}.jsonl", rows)
        return len(rows)
    finally:
        release(redis, LOCK_NAME, token)

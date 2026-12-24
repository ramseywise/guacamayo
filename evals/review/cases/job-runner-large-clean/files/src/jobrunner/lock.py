"""Single-instance lock for one job, kept as a file naming who took it and when."""

from __future__ import annotations

import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LockInfo:
    pid: int
    started: float


class LockHeld(Exception):
    """Another live run holds the lock."""

    def __init__(self, path: Path, info: LockInfo | None) -> None:
        self.path = path
        self.info = info
        holder = f"pid {info.pid}" if info else "an unknown holder"
        super().__init__(f"{path} is held by {holder}")

    @property
    def holder_pid(self) -> int | None:
        return self.info.pid if self.info else None


def read_info(path: Path) -> LockInfo | None:
    """The holder recorded in a lock file, or None when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return LockInfo(pid=int(data["pid"]), started=float(data["started"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def is_stale(path: Path, max_age_seconds: float, now: float) -> bool:
    """True when the lock is older than the maximum age or its holder is gone."""
    info = read_info(path)
    if info is None:
        # Unreadable: a holder may be mid-write, so judge by the file's age alone.
        try:
            started = path.stat().st_mtime
        except FileNotFoundError:
            return True
        return now - started > max_age_seconds
    if now - info.started > max_age_seconds:
        return True
    return not _pid_alive(info.pid)


@contextmanager
def _guard(path: Path) -> Iterator[None]:
    """Serialise taking and releasing one lock, so two runs cannot both take over a stale one.

    The guard is a kernel file lock: it is dropped when the process exits, however it exits.
    """
    with open(path.with_suffix(".guard"), "w", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


class Lock:
    def __init__(self, path: Path, info: LockInfo) -> None:
        self.path = path
        self.info = info

    def release(self) -> None:
        """Remove the lock file, unless another run has taken the lock over since."""
        with _guard(self.path):
            if read_info(self.path) == self.info:
                self.path.unlink(missing_ok=True)


def acquire(path: Path, max_age_seconds: float, now: float | None = None) -> Lock:
    now = time.time() if now is None else now
    path.parent.mkdir(parents=True, exist_ok=True)
    with _guard(path):
        if path.exists() and is_stale(path, max_age_seconds, now):
            path.unlink(missing_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise LockHeld(path, read_info(path)) from None
        info = LockInfo(pid=os.getpid(), started=now)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": info.pid, "started": info.started}, handle)
    return Lock(path, info)

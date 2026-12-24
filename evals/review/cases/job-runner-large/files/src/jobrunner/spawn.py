"""Start a job's external command and report how it ended."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from jobrunner.config import Job

STDERR_TAIL_CHARS = 500


@dataclass(frozen=True)
class RunResult:
    returncode: int | None  # None when the command timed out
    duration_seconds: float
    stderr_tail: str

    @property
    def timed_out(self) -> bool:
        return self.returncode is None


def output_fingerprint(path: Path) -> tuple[int, int] | None:
    """Modification time and size of the output file, or None when it does not exist."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def run_job(job: Job, extra_args: list[str]) -> RunResult:
    command_line = f"{job.command} {' '.join([*job.args, *extra_args])}"
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command_line,
            shell=True,
            capture_output=True,
            text=True,
            timeout=job.timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        stderr = exc.stderr
        tail = stderr.decode(errors="replace") if isinstance(stderr, bytes) else (stderr or "")
        return RunResult(None, time.monotonic() - started, tail[-STDERR_TAIL_CHARS:])
    except OSError as exc:
        return RunResult(127, time.monotonic() - started, str(exc))
    return RunResult(
        completed.returncode,
        time.monotonic() - started,
        completed.stderr[-STDERR_TAIL_CHARS:],
    )

"""Command line entry point: `run NAME` for the scheduler, `status` for people."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from jobrunner import actions, spawn, stamp, status
from jobrunner.config import ConfigError, load
from jobrunner.lock import LockHeld, acquire

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobrunner")
    parser.add_argument("--config", type=Path, required=True, help="path to the TOML config")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run one job unless it is already done today")
    run.add_argument("job")
    run.add_argument("--arg", action="append", default=None, help="extra argument for the command")
    sub.add_parser("status", help="show each job's last run")
    return parser


def _failure_reason(result: spawn.RunResult, changed: bool) -> str:
    if result.timed_out:
        return "timed out"
    if result.returncode != 0:
        return f"exit {result.returncode}"
    if not changed:
        return "output unchanged"
    return ""


def run_once(config, name: str, extra_args: list[str], today: date) -> int:
    job = config.job(name)
    state_dir = config.state_dir
    try:
        lock = acquire(state_dir / "locks" / f"{name}.lock", config.max_lock_age_seconds)
    except LockHeld as held:
        actions.record(state_dir, name, "skipped_locked", holder_pid=held.holder_pid)
        print(f"{name}: already running", file=sys.stderr)
        return EXIT_OK
    try:
        if stamp.is_done(state_dir, name, today):
            actions.record(state_dir, name, "skipped_done")
            return EXIT_OK
        before = spawn.output_fingerprint(job.output)
        result = spawn.run_job(job, extra_args)
        changed = spawn.output_fingerprint(job.output) != before
        ok = result.returncode == 0 and changed
        if ok:
            stamp.mark_done(state_dir, name, today)
        reason = _failure_reason(result, changed)
        actions.record(
            state_dir,
            name,
            "run",
            outcome="done" if ok else "failed",
            reason=reason,
            returncode=result.returncode,
            duration_seconds=round(result.duration_seconds, 3),
            output_changed=changed,
            stderr_tail=result.stderr_tail,
        )
        if not ok:
            print(f"{name}: failed ({reason})", file=sys.stderr)
        return EXIT_OK if ok else EXIT_FAILED
    finally:
        lock.release()


def main(argv: list[str] | None = None, *, today: date | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load(args.config)
        if args.command == "status":
            entries, unreadable = actions.read_all(config.state_dir)
            print(status.render(config, entries, unreadable))
            return EXIT_OK
        return run_once(config, args.job, args.arg or [], today or date.today())
    except ConfigError as exc:
        print(f"jobrunner: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())

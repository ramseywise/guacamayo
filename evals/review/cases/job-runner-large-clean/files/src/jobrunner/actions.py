"""Append-only JSONL log of what each call did."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "actions.jsonl"


def log_path(state_dir: Path) -> Path:
    return state_dir / LOG_NAME


def record(state_dir: Path, job: str, action: str, now: float | None = None, **fields: object) -> None:
    now = time.time() if now is None else now
    entry = {
        "ts": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(timespec="seconds"),
        "job": job,
        "action": action,
        **fields,
    }
    state_dir.mkdir(parents=True, exist_ok=True)
    with log_path(state_dir).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")


def read_all(state_dir: Path) -> tuple[list[dict], int]:
    """All parsed entries in file order, and the number of lines that could not be parsed."""
    try:
        lines = log_path(state_dir).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return [], 0
    entries: list[dict] = []
    unreadable = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            unreadable += 1
            continue
        if isinstance(entry, dict):
            entries.append(entry)
        else:
            unreadable += 1
    return entries, unreadable

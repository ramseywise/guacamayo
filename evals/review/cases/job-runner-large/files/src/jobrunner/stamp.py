"""The once-per-day stamp: the date a job last counted as done."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path


def stamp_path(state_dir: Path, name: str) -> Path:
    return state_dir / "stamps" / f"{name}.stamp"


def last_done(state_dir: Path, name: str) -> date | None:
    try:
        return date.fromisoformat(stamp_path(state_dir, name).read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None


def is_done(state_dir: Path, name: str, today: date) -> bool:
    return last_done(state_dir, name) == today


def mark_done(state_dir: Path, name: str, today: date) -> None:
    """Record that the job is done for `today`. Callers decide when a run counts as done."""
    path = stamp_path(state_dir, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(today.isoformat() + "\n", encoding="utf-8")
    os.replace(tmp, path)

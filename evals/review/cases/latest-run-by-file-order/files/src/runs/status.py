"""Is the weekly run overdue?

The run log is a hand-edited Markdown file. Newer entries are usually added at the top,
but older ones were appended at the bottom, so rows are in no particular order.
"""

import re
from datetime import date
from pathlib import Path

_HEADER = re.compile(r"^## Run (\d+) — (\d{4}-\d{2}-\d{2})", re.MULTILINE)
OVERDUE_AFTER_DAYS = 8


def parse_runs(text: str) -> list[tuple[int, date]]:
    return [(int(n), date.fromisoformat(d)) for n, d in _HEADER.findall(text)]


def days_since_last_run(log: Path, today: date) -> int | None:
    """Days since the most recent run, or None when nothing has run yet."""
    runs = parse_runs(log.read_text(encoding="utf-8"))
    if not runs:
        return None
    latest = runs[-1]
    return (today - latest[1]).days


def is_overdue(log: Path, today: date) -> bool:
    days = days_since_last_run(log, today)
    return days is None or days > OVERDUE_AFTER_DAYS

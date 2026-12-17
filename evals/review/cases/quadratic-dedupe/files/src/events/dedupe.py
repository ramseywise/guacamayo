"""Drop repeated events before loading. A daily file holds two to three million events."""

import json
from collections.abc import Iterator
from pathlib import Path


def read_events(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def unique_events(path: Path) -> Iterator[dict]:
    """Yield each event once, keeping the first occurrence of an id."""
    seen: list[str] = []
    for event in read_events(path):
        if event["id"] not in seen:
            seen.append(event["id"])
            yield event

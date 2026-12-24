"""Report each configured job's last run from the action log."""

from __future__ import annotations

from dataclasses import dataclass

from jobrunner.config import Config


@dataclass(frozen=True)
class LastRun:
    ts: str
    outcome: str
    reason: str


def last_runs(entries: list[dict]) -> dict[str, LastRun]:
    """The newest `run` entry per job. Entries are in the order they were appended."""
    latest: dict[str, LastRun] = {}
    for entry in entries:
        if entry.get("action") != "run" or "job" not in entry:
            continue
        latest[str(entry["job"])] = LastRun(
            ts=str(entry.get("ts", "?")),
            outcome=str(entry.get("outcome", "?")),
            reason=str(entry.get("reason", "")),
        )
    return latest


def render(config: Config, entries: list[dict], unreadable: int) -> str:
    runs = last_runs(entries)
    width = max((len(name) for name in config.jobs), default=0)
    lines = []
    for name in sorted(config.jobs):
        run = runs.get(name)
        if run is None:
            lines.append(f"{name:<{width}}  never run")
            continue
        suffix = f" ({run.reason})" if run.reason and run.outcome != "done" else ""
        lines.append(f"{name:<{width}}  {run.ts}  {run.outcome}{suffix}")
    if unreadable:
        lines.append(f"{unreadable} unreadable line(s) in the action log")
    return "\n".join(lines)

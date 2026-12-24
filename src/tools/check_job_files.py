"""Check the launchd job files that src/tools/jobs/install-jobs.sh rendered into a folder.

Usage: python3 src/tools/check_job_files.py RENDERED_DIR

Runs anywhere Python does, so CI can check the job files without waiting for a macOS
runner. Each file must parse as a property list, carry the keys launchd needs, be named
after its Label, and have no template placeholder left. There must be one rendered file
per template in src/tools/jobs/. Exit 1 lists every problem found.
"""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path
from xml.parsers.expat import ExpatError

TEMPLATES = Path(__file__).resolve().parent / "jobs"
PLACEHOLDERS = ("__REPO__", "__HOME__")
SCHEDULE_KEYS = ("StartCalendarInterval", "StartInterval", "RunAtLoad", "WatchPaths")


def problems_in(path: Path) -> list[str]:
    """Return what is wrong with one rendered job file; empty when it is sound."""
    raw = path.read_bytes()
    try:
        job = plistlib.loads(raw)
    except (plistlib.InvalidFileException, ExpatError, ValueError, TypeError) as exc:
        return [f"{path.name}: not a property list ({exc})"]
    if not isinstance(job, dict):
        return [f"{path.name}: top level is not a dict"]

    found = [
        f"{path.name}: placeholder {mark} left in the file"
        for mark in PLACEHOLDERS
        if mark.encode() in raw
    ]
    label = job.get("Label")
    if not label:
        found.append(f"{path.name}: no Label")
    elif path.name != f"{label}.plist":
        found.append(f"{path.name}: Label is {label!r}, file name does not match")
    arguments = job.get("ProgramArguments")
    if not job.get("Program") and not (isinstance(arguments, list) and arguments):
        found.append(f"{path.name}: neither Program nor ProgramArguments")
    if not any(key in job for key in SCHEDULE_KEYS):
        found.append(f"{path.name}: nothing starts it (no {', '.join(SCHEDULE_KEYS)})")
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    rendered = sorted(Path(argv[1]).glob("*.plist"))
    expected = sorted(p.name for p in TEMPLATES.glob("*.plist"))

    found: list[str] = []
    if [p.name for p in rendered] != expected:
        found.append(f"rendered {[p.name for p in rendered]}, expected {expected}")
    for path in rendered:
        found.extend(problems_in(path))

    for line in found:
        print(line, file=sys.stderr)
    if not found:
        print(f"{len(rendered)} job files parse and carry Label, a program and a schedule")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

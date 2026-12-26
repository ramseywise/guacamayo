"""Which session and hook rows no person's work produced (#206).

The store holds every transcript on disk. By December 2026 most new ones came from the
review driver, which runs one SDK query per dimension in a throwaway checkout. Counted with
the rest they decided every median and rate. This module is the one place that names them:
`factstore.read_all` leaves the sessions out unless asked, and both hook-log readers leave
the fixture rows out.
"""

from __future__ import annotations

import re
from typing import Any

REVIEW = "review driver"
SWEEP = "sweep"
EVAL = "eval"
TEMP = "in a temp directory"
KINDS = (REVIEW, SWEEP, EVAL, TEMP)

REVIEW_SURFACE = "sdk-py-review"
"""The entrypoint the review driver gives its sessions. Capture stores it as `surface`.

Sessions from before the driver set it (2026-12-26) are known only by their path.
"""

_TEMP_PATH = r"(?:/private)?/(?:var/folders|tmp)(?=/|$)"
# Checked in order, so a review inside a sweep checkout is a sweep, and a review in a temp
# checkout is a review.
_PATHS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (REVIEW, re.compile(rf"^{_TEMP_PATH}.*/review-[^/]+/project(?:/|$)")),
    (SWEEP, re.compile(r"/\.sounding/sweeps/checkouts(?:/|$)")),
    (EVAL, re.compile(r"/evals/review/cases(?:/|$)")),
)
_TEMP = re.compile(rf"^{_TEMP_PATH}")

# A guard logs the path it judged: alone after its verdict, or as `target=`. A temp path
# anywhere else is part of a real command, and that row is kept.
_FIXTURE_CONTEXT = re.compile(rf"^(?:(?:pass|reject|warn):\s*)?{_TEMP_PATH}|\btarget={_TEMP_PATH}")


def automated_kind(row: dict[str, Any]) -> str | None:
    """Which kind of automated run a session row is, or None for a session to count.

    Unattended CLI runs in a repo (the scheduled insights and retro) are counted: they
    work on that repo and are not one of the kinds above.
    """
    project = str(row.get("project") or "")
    for kind, pattern in _PATHS:
        if pattern.search(project):
            return kind
    if row.get("surface") == REVIEW_SURFACE:
        return REVIEW
    return TEMP if _TEMP.match(project) else None


def is_fixture_hook_row(row: dict[str, Any]) -> bool:
    """True when a hook-log row came from a hook test, not from a session.

    Hook tests run the real hook on a file in a temp directory, and the hook logs to the
    real log.
    """
    return row.get("repo") == "tmp" or bool(_FIXTURE_CONTEXT.search(str(row.get("context") or "")))

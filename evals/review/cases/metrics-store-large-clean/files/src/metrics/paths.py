"""Where the sessions store lives by default."""

from __future__ import annotations

import os
from pathlib import Path

STORE_ENV_VAR = "METRICS_STORE"


def default_store_path() -> Path:
    """The store every command uses unless told otherwise."""
    override = os.environ.get(STORE_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "metrics" / "sessions.db"

"""The registry of repositories the board covers."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

VISIBILITIES = ("public", "private")
_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class Repo:
    name: str
    path: Path
    visibility: str

    @property
    def is_private(self) -> bool:
        return self.visibility == "private"


def public_label(repo: Repo) -> str:
    """The name the public page may show for a repository."""
    return "private repo" if repo.is_private else repo.name


def _field(entry: dict, key: str, position: int) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"registry entry {position}: {key!r} must be a non-empty string")
    return value


def parse_registry(text: str, base: Path) -> list[Repo]:
    """Parse registry TOML. Relative paths resolve against `base`."""
    data = tomllib.loads(text)
    repos: list[Repo] = []
    seen: set[str] = set()
    for position, entry in enumerate(data.get("repos", []), start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"registry entry {position}: expected a table")
        name = _field(entry, "name", position)
        if not _NAME.match(name):
            raise ValueError(f"registry entry {position}: {name!r} is not owner/name")
        if name in seen:
            raise ValueError(f"registry entry {position}: {name!r} is listed twice")
        visibility = _field(entry, "visibility", position)
        if visibility not in VISIBILITIES:
            raise ValueError(
                f"registry entry {position}: visibility must be one of {VISIBILITIES}, "
                f"got {visibility!r}"
            )
        path = Path(_field(entry, "path", position)).expanduser()
        if not path.is_absolute():
            path = base / path
        seen.add(name)
        repos.append(Repo(name=name, path=path, visibility=visibility))
    return repos


def load_registry(path: Path) -> list[Repo]:
    return parse_registry(path.read_text(encoding="utf-8"), base=path.resolve().parent)

"""Repo registry — loads `repos.toml`, the one list of repos guacamayo governs.

Before this there were three lists (`ACTIVE_REPOS`, `hygiene.sh`'s `REPOS`, the VS Code
workspace) and each had drifted: kiez was on none of them, so nothing ever checked it.
A malformed entry raises rather than being dropped — a repo that silently falls out of
the registry is the same failure as a repo that was never on a list.
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# `TELEMETRY_REPOS_TOML` points every reader at another registry. `src/tools/make_demo.py` sets
# it so the sample dashboard lists its made-up repos and reads nothing from the real ones.
REGISTRY_ENV = "TELEMETRY_REPOS_TOML"
REGISTRY_PATH = Path(
    os.environ.get(REGISTRY_ENV) or Path(__file__).resolve().parents[2] / "repos.toml"
)

ROLES = frozenset({"platform", "product", "retiring"})
VISIBILITIES = frozenset({"public", "private"})


@dataclass(frozen=True)
class Repo:
    """One governed repo."""

    name: str
    role: str
    visibility: str
    path: Path
    review: bool

    @property
    def cloned(self) -> bool:
        return (self.path / ".git").exists()


def load_repos(path: Path = REGISTRY_PATH) -> tuple[Repo, ...]:
    """Parse the registry, in file order.

    Raises:
        ValueError: an entry is missing a field or uses an unknown role/visibility.
    """
    data = tomllib.loads(path.read_text())
    repos: list[Repo] = []
    for name, entry in data.get("repos", {}).items():
        missing = {"role", "visibility", "path", "review"} - entry.keys()
        if missing:
            raise ValueError(f"{path.name}: [repos.{name}] missing {sorted(missing)}")
        if entry["role"] not in ROLES:
            raise ValueError(
                f"{path.name}: [repos.{name}] role {entry['role']!r} not in {sorted(ROLES)}"
            )
        if entry["visibility"] not in VISIBILITIES:
            raise ValueError(
                f"{path.name}: [repos.{name}] visibility {entry['visibility']!r} "
                f"not in {sorted(VISIBILITIES)}"
            )
        if not isinstance(entry["review"], bool):
            raise ValueError(  # noqa: TRY004 — a config error, like the checks above
                f"{path.name}: [repos.{name}] review must be true or false"
            )
        repos.append(
            Repo(
                name=name,
                role=entry["role"],
                visibility=entry["visibility"],
                path=Path(entry["path"]).expanduser(),
                review=entry["review"],
            )
        )
    if not repos:
        raise ValueError(f"{path.name}: no [repos.*] entries")
    return tuple(repos)


def load_owner(path: Path = REGISTRY_PATH) -> str:
    """The GitHub account the governed repos live under: top-level `owner` in the registry.

    Raises:
        ValueError: the registry names no owner. A guessed account would send a `gh`
            write to somebody else's repo, so there is no default.
    """
    owner = tomllib.loads(path.read_text()).get("owner")
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError(f'{path.name}: no top-level `owner = "<github account>"`')
    return owner.strip()


def public_labels(visibilities: Iterable[tuple[str, str]]) -> dict[str, str]:
    """The label each repo gets on a public page, from (name, visibility) pairs.

    A public repo keeps its name. A private repo's name never reaches the page: it reads
    "private repo", numbered in the order given when there is more than one.
    """
    pairs = list(visibilities)
    hidden = [name for name, visibility in pairs if visibility == "private"]
    labels = {name: name for name, _ in pairs}
    for index, name in enumerate(hidden, 1):
        labels[name] = "private repo" if len(hidden) == 1 else f"private repo {index}"
    return labels


def repo_labels(repos: Iterable[Repo]) -> dict[str, str]:
    """`public_labels` over registry entries."""
    return public_labels((repo.name, repo.visibility) for repo in repos)


def mentions_private(value: Any, private: frozenset[str] | set[str]) -> bool:
    """True if any string inside *value* names a private repo.

    Walks dicts, lists and tuples, keys included, so one call covers a decision row
    whose `target.repo` is private, one that names the repo only in its free-text
    reason or evidence, and one that cites a path under the repo's clone. The match
    is on the whole name, any case: `kiezkit` does not match `kiez`. This is the one text
    check for a public page; a renderer that builds text from a row calls it on the
    row first.
    """
    if isinstance(value, str):
        return any(
            re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", value, re.IGNORECASE)
            for name in private
        )
    if isinstance(value, dict):
        return any(
            mentions_private(k, private) or mentions_private(v, private) for k, v in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(mentions_private(item, private) for item in value)
    return False


def publishable(rows: list[dict[str, Any]], path: Path = REGISTRY_PATH) -> list[dict[str, Any]]:
    """Drop rows whose `repo` is registered private.

    The dashboard is committed to a public repo, so a private repo's findings may reach
    the local store but never the page.
    """
    private = {r.name for r in load_repos(path) if r.visibility == "private"}
    return [row for row in rows if row.get("repo") not in private]

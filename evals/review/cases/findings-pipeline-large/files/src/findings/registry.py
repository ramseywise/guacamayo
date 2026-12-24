"""Registry of reviewer kinds.

Every reviewer kind emits finding ids of the form ``<PREFIX>-<number>``. This
table is the one place those prefixes are defined:

    name             prefix
    correctness      CR
    safety           SF
    testing          TE
    silent-failure   SI
    performance      PF

The first row is the registry's default reviewer.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Reviewer:
    name: str
    prefix: str


class Registry:
    def __init__(self, reviewers: Iterable[Reviewer]) -> None:
        self._reviewers = tuple(reviewers)
        if not self._reviewers:
            raise ValueError("a registry needs at least one reviewer")
        for attr in ("name", "prefix"):
            values = [getattr(r, attr) for r in self._reviewers]
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate reviewer {attr} in registry")

    @property
    def reviewers(self) -> tuple[Reviewer, ...]:
        return self._reviewers

    def by_name(self, name: str) -> Reviewer | None:
        return next((r for r in self._reviewers if r.name == name), None)

    def by_prefix(self, prefix: str) -> Reviewer | None:
        return next((r for r in self._reviewers if r.prefix == prefix), None)


REGISTRY = Registry(
    (
        Reviewer("correctness", "CR"),
        Reviewer("safety", "Sf"),
        Reviewer("testing", "TE"),
        Reviewer("silent-failure", "SI"),
        Reviewer("performance", "PF"),
    )
)

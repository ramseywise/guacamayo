"""Data shapes shared by every stage of the pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

# Reporter value for a finding that no registered reviewer produced.
UNKNOWN = "unknown"


class Severity(IntEnum):
    NIT = 0
    SUGGESTION = 1
    IMPORTANT = 2
    BLOCKER = 3

    @classmethod
    def parse(cls, value: object) -> Severity:
        try:
            return cls[str(value).strip().upper()]
        except KeyError:
            raise ValueError(f"unknown severity {value!r}") from None


@dataclass(frozen=True)
class Finding:
    id: str
    file: str
    start_line: int
    end_line: int
    title: str
    category: str
    severity: Severity
    reporter: str = UNKNOWN

    @property
    def prefix(self) -> str:
        return self.id.split("-", 1)[0]


@dataclass(frozen=True)
class ReviewRun:
    """The temporary branch a review ran on and the commit it was run against."""

    branch: str
    reviewed_sha: str

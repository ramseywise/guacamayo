"""Stage 1: turn raw reviewer dicts into findings, rejecting malformed ones."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .models import Finding, Severity
from .registry import Registry

_ID = re.compile(r"^(?P<prefix>[A-Z]{2})-\d{3}$")
_REQUIRED = ("id", "file", "start_line", "title", "category", "severity")


class ValidationError(ValueError):
    """A raw finding that cannot be used, with the reason."""


@dataclass(frozen=True)
class Rejection:
    raw_id: str
    reason: str


def _line(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(f"{name} must be a whole number of 1 or more, got {value!r}")
    return value


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{key} must be a non-empty string")
    return value.strip()


def parse(raw: Mapping[str, Any], registry: Registry) -> Finding:
    missing = [key for key in _REQUIRED if key not in raw]
    if missing:
        raise ValidationError(f"missing {', '.join(missing)}")

    finding_id = _text(raw, "id")
    match = _ID.match(finding_id)
    if match is None:
        raise ValidationError(f"id {finding_id!r} is not <PREFIX>-<nnn>")

    claimed = raw.get("reviewer")
    if claimed is not None:
        reviewer = registry.by_name(str(claimed))
        if reviewer is None:
            raise ValidationError(f"reviewer {claimed!r} is not registered")
        if reviewer.prefix != match["prefix"]:
            raise ValidationError(
                f"id prefix {match['prefix']} does not belong to {reviewer.name} "
                f"({reviewer.prefix})"
            )

    start = _line(raw["start_line"], "start_line")
    end = _line(raw.get("end_line", start), "end_line")
    if end < start:
        raise ValidationError(f"end_line {end} is before start_line {start}")

    try:
        severity = Severity.parse(raw["severity"])
    except ValueError as exc:
        raise ValidationError(str(exc)) from None

    return Finding(
        id=finding_id,
        file=_text(raw, "file"),
        start_line=start,
        end_line=end,
        title=_text(raw, "title"),
        category=_text(raw, "category"),
        severity=severity,
    )


def validate_all(
    raws: Iterable[Mapping[str, Any]], registry: Registry
) -> tuple[list[Finding], list[Rejection]]:
    """Split raw findings into valid findings and the rejections, with reasons."""
    valid: list[Finding] = []
    rejected: list[Rejection] = []
    for raw in raws:
        try:
            valid.append(parse(raw, registry))
        except ValidationError as exc:
            rejected.append(Rejection(str(raw.get("id", "?")), str(exc)))
    return valid, rejected

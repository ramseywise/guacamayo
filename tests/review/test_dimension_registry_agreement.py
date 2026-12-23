"""The dimension registry lives in four places; this fails when they disagree.

`signals.py` decides which dimensions run, `driver.py` maps each to a reporter,
`schemas/models.py` gives each reporter its finding-ID prefix, and every
dimension's `SKILL.md` tells the agent which prefix to emit. A dimension missing
from one of them fails at dispatch, not at import, so nothing else catches it.

Unlike `test_dimensions.py`, nothing here is a hand-written list: each check
reads the registries and compares them with one another.
"""

from __future__ import annotations

import re
from pathlib import Path

from review.driver import _DIMENSION_TO_REPORTER
from review.schemas.models import DEPRECATED_REPORTERS, REPORTER_ID_PREFIX
from review.signals import ALWAYS_ON_DIMENSIONS, CONDITIONAL_DIMENSIONS

SKILLS_DIR = Path(__file__).resolve().parents[2] / ".claude" / "skills"

# `wander` emits questions through its own agent file, so it has no dimension skill.
DIMENSIONS_WITHOUT_SKILL = {"wander"}


def _skill_prefixes() -> dict[str, str]:
    """Dimension -> `prefix:` frontmatter value, for every review-* skill that declares one."""
    found: dict[str, str] = {}
    for skill in sorted(SKILLS_DIR.glob("review-*/SKILL.md")):
        match = re.search(r"^prefix:\s*(\S+)\s*$", skill.read_text(), re.MULTILINE)
        if match:
            found[skill.parent.name.removeprefix("review-")] = match.group(1)
    return found


def test_no_dimension_is_both_always_on_and_conditional() -> None:
    assert len(ALWAYS_ON_DIMENSIONS) == len(set(ALWAYS_ON_DIMENSIONS))
    assert set(ALWAYS_ON_DIMENSIONS).isdisjoint(CONDITIONAL_DIMENSIONS)


def test_signals_and_driver_name_the_same_dimensions() -> None:
    dispatched = set(ALWAYS_ON_DIMENSIONS) | set(CONDITIONAL_DIMENSIONS)
    assert dispatched == set(_DIMENSION_TO_REPORTER)


def test_each_dimension_has_its_own_live_reporter_with_a_prefix() -> None:
    reporters = list(_DIMENSION_TO_REPORTER.values())
    assert len(reporters) == len(set(reporters))
    assert not set(reporters) & set(DEPRECATED_REPORTERS)
    assert set(reporters) == set(REPORTER_ID_PREFIX)


def test_skill_prefixes_match_the_reporter_prefix_table() -> None:
    expected = {
        dimension: REPORTER_ID_PREFIX[reporter]
        for dimension, reporter in _DIMENSION_TO_REPORTER.items()
        if dimension not in DIMENSIONS_WITHOUT_SKILL
    }
    assert _skill_prefixes() == expected

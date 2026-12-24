"""The one private-repo text check the public renderers share (repos.mentions_private)."""

from __future__ import annotations

import pytest

from telemetry.repos import mentions_private

PRIVATE = {"kiez"}


@pytest.mark.parametrize(
    "value",
    [
        "kiez: 2 blockers open for 3 sweeps",
        "review of ~/workspace/kiez/src/app.py failed",
        {"action": "close_issue", "target": {"repo": "kiez", "issue_num": 4}},
        {"reason": "see notes", "evidence": ["ok", {"path": "kiez/jobs/x.md"}]},
        "KIEZ sweep stale",
    ],
)
def test_a_private_name_anywhere_in_the_value_is_caught(value: object) -> None:
    assert mentions_private(value, PRIVATE)


@pytest.mark.parametrize(
    "value",
    [
        "guacamayo: nothing waiting",
        "kiezkult is a different word",
        {"target": {"repo": "librarian", "issue_num": 231}, "n": 3, "x": None},
        "",
        None,
    ],
)
def test_public_values_and_longer_names_pass(value: object) -> None:
    assert not mentions_private(value, PRIVATE)


def test_no_private_repos_means_nothing_is_hidden() -> None:
    assert not mentions_private("kiez", set())

"""Docs that state signal counts or package paths must match the code.

AGENTS.md said 64 signals and src/telemetry/README.md said 63 while the registry held 69.
A count in prose is a cache; this test is what invalidates it.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from telemetry import signals

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS = [
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "src/telemetry/README.md",
    "docs/architecture/overview.md",
]

_STATES = Counter(signals.state_of(s.name) for s in signals.all_signals())
_DECLARED = len(signals.all_signals())

# Each pattern captures a number that must equal the live registry value. The label
# says which count it is; several phrasings may state the same one.
_CLAIMS: list[tuple[str, str, int]] = [
    ("declared", r"(\d+)\s+declared", _DECLARED),
    ("declared", r"declares\s+(\d+)\s+signal", _DECLARED),
    ("registered", r"(\d+)\s+registered", _STATES["registered"]),
    ("registered", r"(\d+)\s+with resolvers", _STATES["registered"]),
    ("needs-collection", r"(\d+)\s+needs-collection", _STATES["needs-collection"]),
    ("unobservable", r"(\d+)\s+unobservable", _STATES["unobservable"]),
    ("unobservable", r"(\d+)\s+`_UNOBSERVABLE`", _STATES["unobservable"]),
    ("entries", r"(\d+)\s+`Signal\(\)`\s+entries", _DECLARED - _STATES["unobservable"]),
]

# Which counts each doc states. A doc that drops a count, or rewords it so that no
# pattern above matches, fails until this table is changed on purpose. Without it the
# check passes on a doc it no longer reads anything from.
_STATED: dict[str, set[str]] = {
    "README.md": set(),
    "AGENTS.md": {"declared", "registered"},
    "CLAUDE.md": {"declared", "registered", "unobservable", "entries"},
    "src/telemetry/README.md": {"declared", "registered", "needs-collection", "unobservable"},
    "docs/architecture/overview.md": {
        "declared",
        "registered",
        "needs-collection",
        "unobservable",
    },
}

# Any number written next to the word "signal", however it is phrased.
_LOOSE = re.compile(r"(\d+)\s+(?:[\w`()-]+\s+){0,2}signals?\b")
_REGISTRY_VALUES = {expected for _, _, expected in _CLAIMS}


def _plain(text: str) -> str:
    return text.replace("*", "")


@pytest.mark.parametrize("doc", DOCS)
def test_signal_counts_match_the_registry(doc: str) -> None:
    text = _plain((REPO_ROOT / doc).read_text())
    wrong = [
        f"{m.group(0)!r} (registry: {expected})"
        for _, pattern, expected in _CLAIMS
        for m in re.finditer(pattern, text)
        if int(m.group(1)) != expected
    ]
    assert wrong == []


def test_every_doc_is_listed_with_the_counts_it_states() -> None:
    assert set(_STATED) == set(DOCS)


@pytest.mark.parametrize("doc", DOCS)
def test_doc_states_exactly_the_counts_expected_of_it(doc: str) -> None:
    """Fails when a count is removed, reworded past its pattern, or added unlisted."""
    text = _plain((REPO_ROOT / doc).read_text())
    found = {label for label, pattern, _ in _CLAIMS if re.search(pattern, text)}
    assert found == _STATED[doc]


@pytest.mark.parametrize("doc", DOCS)
def test_no_signal_count_escapes_the_patterns(doc: str) -> None:
    """A number beside the word "signal" must be a registry value, whatever the phrasing."""
    text = _plain((REPO_ROOT / doc).read_text())
    stray = [m.group(0) for m in _LOOSE.finditer(text) if int(m.group(1)) not in _REGISTRY_VALUES]
    assert stray == []


def test_the_count_checks_can_fail() -> None:
    """The patterns are run against text that is wrong, so a dead pattern is noticed."""
    wrong = f"declares {_DECLARED + 1} signals, {_STATES['registered'] + 1} registered"
    hits = [
        int(m.group(1)) != expected
        for _, pattern, expected in _CLAIMS
        for m in re.finditer(pattern, wrong)
    ]
    assert hits.count(True) == 2
    assert [m.group(1) for m in _LOOSE.finditer(f"{_DECLARED + 1} signal names")] == [
        str(_DECLARED + 1)
    ]


@pytest.mark.parametrize("doc", ["README.md", "AGENTS.md", "src/telemetry/README.md"])
def test_relative_markdown_links_resolve(doc: str) -> None:
    path = REPO_ROOT / doc
    targets = re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", path.read_text())
    broken = [
        t
        for t in targets
        if not t.startswith(("http://", "https://", "mailto:")) and not (path.parent / t).exists()
    ]
    assert broken == []


def test_docs_do_not_name_the_retired_dashboard_path() -> None:
    for doc in ["AGENTS.md", "src/telemetry/README.md"]:
        assert "context-dashboard.html" not in (REPO_ROOT / doc).read_text(), doc

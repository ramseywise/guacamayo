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

# Each pattern captures a number that must equal the live registry value.
_CLAIMS: list[tuple[str, int]] = [
    (r"(\d+)\s+declared", _DECLARED),
    (r"declares\s+(\d+)\s+signal", _DECLARED),
    (r"(\d+)\s+registered", _STATES["registered"]),
    (r"(\d+)\s+with resolvers", _STATES["registered"]),
    (r"(\d+)\s+needs-collection", _STATES["needs-collection"]),
    (r"(\d+)\s+unobservable", _STATES["unobservable"]),
    (r"(\d+)\s+`_UNOBSERVABLE`", _STATES["unobservable"]),
    (r"(\d+)\s+`Signal\(\)`\s+entries", _DECLARED - _STATES["unobservable"]),
]


def _plain(text: str) -> str:
    return text.replace("*", "")


@pytest.mark.parametrize("doc", DOCS)
def test_signal_counts_match_the_registry(doc: str) -> None:
    text = _plain((REPO_ROOT / doc).read_text())
    wrong = [
        f"{m.group(0)!r} (registry: {expected})"
        for pattern, expected in _CLAIMS
        for m in re.finditer(pattern, text)
        if int(m.group(1)) != expected
    ]
    assert wrong == []


def test_at_least_one_doc_states_the_counts() -> None:
    # Guards the patterns themselves: if no doc matches, the test above checks nothing.
    text = _plain((REPO_ROOT / "CLAUDE.md").read_text())
    assert any(re.search(pattern, text) for pattern, _ in _CLAIMS)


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

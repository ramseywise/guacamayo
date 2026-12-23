"""The dataset registry holds against git: private data is untracked, public data is gated."""

from __future__ import annotations

import importlib
import re
import subprocess
from pathlib import Path

import pytest

from telemetry.datasets import DATASETS, Classification, non_public_sources
from telemetry.repos import load_repos

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNERSHIP_DOC = REPO_ROOT / "docs" / "architecture" / "ownership.md"

_IN_REPO_NON_PUBLIC = [
    d for d in DATASETS if d.in_repo and d.classification is not Classification.PUBLIC
]
_PUBLIC = [d for d in DATASETS if d.classification is Classification.PUBLIC]


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )


def test_names_are_unique_and_sources_are_declared() -> None:
    names = [d.name for d in DATASETS]
    assert len(names) == len(set(names))
    for dataset in DATASETS:
        for source in dataset.derived_from:
            assert source in names, f"{dataset.name} derives from undeclared {source}"


@pytest.mark.parametrize("dataset", _IN_REPO_NON_PUBLIC, ids=lambda d: d.name)
def test_non_public_dataset_is_ignored_and_untracked(dataset) -> None:
    # A probe path inside a directory dataset: git ignores files, not bare directory names.
    is_dir = (REPO_ROOT / dataset.path).is_dir() or "." not in Path(dataset.path).name
    probe = f"{dataset.path}/probe" if is_dir else dataset.path
    assert _git("check-ignore", "-q", probe).returncode == 0, f"{dataset.path} is not ignored"
    tracked = _git("ls-files", "--", dataset.path).stdout.split()
    assert tracked == [], f"{dataset.classification} dataset has tracked files: {tracked}"


@pytest.mark.parametrize("dataset", _PUBLIC, ids=lambda d: d.name)
def test_public_dataset_is_tracked(dataset) -> None:
    assert _git("ls-files", "--", dataset.path).stdout.strip(), f"{dataset.path} is not tracked"


@pytest.mark.parametrize("dataset", _PUBLIC, ids=lambda d: d.name)
def test_public_dataset_built_from_non_public_data_names_a_real_gate(dataset) -> None:
    if not non_public_sources(dataset):
        assert dataset.gate is None
        return
    assert dataset.gate, f"{dataset.name} publishes non-public data with no gate"
    module_name, _, attr = dataset.gate.rpartition(".")
    assert callable(getattr(importlib.import_module(module_name), attr))


def test_every_dataset_is_in_the_ownership_doc() -> None:
    text = OWNERSHIP_DOC.read_text()
    missing = [d.path for d in DATASETS if f"`{d.path}`" not in text]
    assert missing == []


def test_tracked_dashboard_has_no_private_repo_rows() -> None:
    html = (REPO_ROOT / "docs" / "dashboard.html").read_text()
    private = [r.name for r in load_repos() if r.visibility == "private"]
    leaked = [name for name in private if re.search(rf"<td>{re.escape(name)}</td>", html)]
    assert leaked == []

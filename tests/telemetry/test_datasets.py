"""The dataset registry holds against git: private data is untracked, public data is gated."""

from __future__ import annotations

import importlib
import re
import subprocess
from pathlib import Path

import pytest

from telemetry.datasets import DATASETS, Classification, get, non_public_sources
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
def test_public_dataset_declares_what_it_takes_from_each_source(dataset) -> None:
    # A source is declared in exactly one place, so the two lists cannot disagree.
    assert not (dataset.sources and dataset.derived_from)
    for source in dataset.sources:
        assert source.takes.strip(), f"{dataset.name} <- {source.name}: say what is taken"
        if source.repo_gate:
            module_name, _, attr = source.repo_gate.rpartition(".")
            assert callable(getattr(importlib.import_module(module_name), attr))
    if not non_public_sources(dataset):
        assert dataset.sources == ()


def test_no_tracked_dataset_is_built_from_non_public_data() -> None:
    # The tracked page is the sample. The page built from the real store is local.
    built = [d.name for d in _PUBLIC if non_public_sources(d)]
    assert built == []
    assert get("dashboard").classification is Classification.PRIVATE
    assert get("dashboard").sources, "the local page still declares what it takes"


def test_tracked_dashboard_is_the_sample_page() -> None:
    # `make sample` writes it. A page built from real sessions has no banner.
    html = (REPO_ROOT / get("dashboard-sample").path).read_text()
    assert 'id="sample-banner"' in html


def test_repo_gate_reads_visibility_from_the_registry() -> None:
    # The gate named in the registry is the one the renderers call, and it returns
    # exactly the repos registered private. What it does to a page is proved in
    # test_repo_economics.py (per renderer) and test_publication_boundary.py (whole page).
    from telemetry.dashboard.sources import _private_repos

    assert _private_repos() == {r.name for r in load_repos() if r.visibility == "private"}


def test_dashboard_sources_match_the_ownership_doc() -> None:
    text = OWNERSHIP_DOC.read_text()
    for source in get("dashboard").sources:
        path = get(source.name).path
        row = next((ln for ln in text.splitlines() if ln.startswith(f"| `{path}` | **")), None)
        assert row is not None, f"no 'what the page takes' row for {path}"
        assert f"**{source.release.value}**" in row, f"{path}: doc and registry disagree"


def test_every_dataset_is_in_the_ownership_doc() -> None:
    text = OWNERSHIP_DOC.read_text()
    missing = [d.path for d in DATASETS if f"`{d.path}`" not in text]
    assert missing == []


def test_tracked_dashboard_does_not_name_a_private_repo() -> None:
    # Anywhere on the page: live regions, retired regions and hand-written text.
    html = (REPO_ROOT / "docs" / "dashboard.html").read_text()
    private = [r.name for r in load_repos() if r.visibility == "private"]
    assert private, "repos.toml registers no private repo, so this test proves nothing"
    leaked = [name for name in private if re.search(rf"\b{re.escape(name)}\b", html)]
    assert leaked == []

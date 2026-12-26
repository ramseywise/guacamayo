"""The Markdown link check: a link must point at something a clone will have."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_md_links", REPO / "src" / "tools" / "check_md_links.py"
)
assert _spec and _spec.loader
links = importlib.util.module_from_spec(_spec)
sys.modules["check_md_links"] = links
_spec.loader.exec_module(links)


def test_links_inside_code_are_not_links() -> None:
    text = "see [a](a.md) and `[b](b.md)`\n```\n[c](c.md)\n```\n[d](d.md)\n"
    assert links.link_targets(text) == [(1, "a.md"), (5, "d.md")]


def test_only_missing_local_targets_are_broken(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text(
        "[up](../README.md) [here](other.md#part) [folder](../src) [web](https://example.com)\n"
        "[anchor](#top) [template](<name>.md) [gone](missing.md) [out](../../etc/passwd)\n"
        "[ignored](../.sounding/user.md)\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "other.md").write_text("no links\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("[guide](docs/guide.md)\n", encoding="utf-8")
    tracked = {"README.md", "docs/guide.md", "docs/other.md", "src/pkg/mod.py"}
    assert links.broken_links(tmp_path, tracked) == [
        "docs/guide.md:2: missing.md",
        "docs/guide.md:2: ../../etc/passwd",
        "docs/guide.md:3: ../.sounding/user.md",
    ]


def test_eval_fixture_copies_are_not_checked(tmp_path: Path) -> None:
    name = "evals/review/cases-prs/pr-1/files/README.md"
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_text("[gone](docs/loop.svg)\n", encoding="utf-8")
    assert links.broken_links(tmp_path, {name}) == []


def test_this_repo_has_no_broken_links() -> None:
    assert links.broken_links(REPO, links.tracked_files(REPO)) == []

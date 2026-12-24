"""The local page is made from the tracked layout, and made again when the layout changes."""

from __future__ import annotations

from pathlib import Path

from telemetry.layout import SAMPLE_BANNER, blank, seed_page, with_banner

_LAYOUT = (
    '<style></style>\n<div class="dash">\n<p>hand-written</p>\n'
    "<!-- TILE:START -->\n<b>41 made-up sessions</b>\n<!-- TILE:END -->\n</div>\n"
)


def test_blank_empties_regions_and_removes_the_banner() -> None:
    text, emptied = blank(with_banner(_LAYOUT))
    assert emptied == 1
    assert "made-up sessions" not in text
    assert "sample-banner" not in text
    assert "<p>hand-written</p>" in text
    assert "<!-- TILE:START -->\n<!-- TILE:END -->" in text


def test_banner_is_not_added_twice_through_a_publish_cycle() -> None:
    once = with_banner(_LAYOUT)
    again = with_banner(blank(once)[0])
    assert again.count(SAMPLE_BANNER) == 1


def test_seed_page_writes_once_then_only_when_the_layout_changes(tmp_path: Path) -> None:
    layout, page = tmp_path / "docs" / "dashboard.html", tmp_path / "data" / "dashboard.html"
    layout.parent.mkdir()
    layout.write_text(with_banner(_LAYOUT))
    assert seed_page(layout, page) is True
    assert "made-up sessions" not in page.read_text()
    assert "sample-banner" not in page.read_text()

    # A region filled by the pipeline survives the next run.
    page.write_text(page.read_text().replace("<!-- TILE:END -->", "real\n<!-- TILE:END -->"))
    assert seed_page(layout, page) is False
    assert "real" in page.read_text()

    # New sample numbers in the layout are not a layout change.
    layout.write_text(with_banner(_LAYOUT.replace("41", "66")))
    assert seed_page(layout, page) is False

    layout.write_text(with_banner(_LAYOUT.replace("hand-written", "reworded")))
    assert seed_page(layout, page) is True
    assert "reworded" in page.read_text()


def test_seed_page_leaves_a_page_that_is_its_own_layout(tmp_path: Path) -> None:
    page = tmp_path / "dashboard.html"
    page.write_text(with_banner(_LAYOUT))
    assert seed_page(page, page) is False
    assert seed_page(tmp_path / "missing.html", page) is False
    assert "made-up sessions" in page.read_text()

"""The page layout: one tracked file, two pages built from it.

`docs/dashboard.html` is tracked. It is the layout (tabs, cards, hand-written text, the
marker pairs) filled with numbers from made-up sessions by `make sample`, so the public
repo shows a working page and none of the owner's own figures.

The page `telemetry --facts` fills from the real store is `data/dashboard.html`, which is
git-ignored. It is made from the layout with every computed region emptied and the sample
banner removed. It is made again whenever the layout changes, so an edit to the tracked
file reaches the local page on the next run. A hand edit to the local page outside a
region does not survive that; edit the layout.

This module imports nothing from the rest of the package: `src/tools/make_demo.py` uses it
before the environment the session parser reads is set.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

_REGION = re.compile(r"(<!-- ([A-Z0-9-]+):START[^>]*-->).*?(<!-- \2:END -->)", re.DOTALL)
_BANNER = re.compile(r'<div id="sample-banner".*?</div>\n?', re.DOTALL)
_STAMP = re.compile(r"\n?<!-- layout:([0-9a-f]{16}) -->\n?$")
# The page has no <body> tag; its content starts at the first .dash container.
_ANCHOR = '<div class="dash">'

SAMPLE_BANNER = (
    '<div id="sample-banner" style="background:#fff3cd;color:#5c4400;padding:10px 16px;'
    'font:600 14px system-ui;text-align:center;border-bottom:1px solid #e6d28a">'
    "Sample data. Every session and repo on this page is made up by "
    "<code>src/tools/make_demo.py</code>; the layout and the calculations are the real ones."
    "</div>"
)


def blank(text: str) -> tuple[str, int]:
    """The layout with every computed region emptied and no sample banner.

    Emptying first means a region the next run cannot compute shows nothing, never the
    numbers the page held before. Returns the text and how many regions were emptied.
    """
    text, emptied = _REGION.subn(r"\1\n\3", text)
    return _BANNER.sub("", text), emptied


def with_banner(text: str) -> str:
    """`text` with the sample banner above the page content."""
    if _ANCHOR not in text:
        raise ValueError(f"no {_ANCHOR} in the layout")
    return text.replace(_ANCHOR, SAMPLE_BANNER + "\n" + _ANCHOR, 1)


def seed_page(layout: Path, page: Path) -> bool:
    """Make `page` from `layout` when it is missing or the layout has changed since.

    The emptied layout's checksum is kept in a comment on the page's last line. Returns
    True when the page was written. A missing layout, or a layout that is the page
    itself, leaves the page alone.
    """
    if not layout.exists() or layout.resolve() == page.resolve():
        return False
    emptied, _ = blank(layout.read_text(encoding="utf-8"))
    digest = hashlib.sha256(emptied.encode("utf-8")).hexdigest()[:16]
    if page.exists():
        found = _STAMP.search(page.read_text(encoding="utf-8"))
        if found and found.group(1) == digest:
            return False
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(f"{emptied.rstrip(chr(10))}\n<!-- layout:{digest} -->\n", encoding="utf-8")
    return True

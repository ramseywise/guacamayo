"""Markers and the safe write for the dashboard page.

Every auto-refreshed region of the page (`docs/dashboard.html` is its layout) sits between a pair of HTML
comments. This module owns the marker names and the two functions that write
between them; it renders nothing itself.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from pathlib import Path

import structlog

from telemetry.atomic import write_text_atomic

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Region injection — dashboard.html marker pairs
# ---------------------------------------------------------------------------

# Marker pattern: <!-- NAME:START ... --> ... <!-- NAME:END -->
_MARKER_END_TMPL = "<!-- {name}:END -->"


def render_regions(
    renderers: dict[str, Callable[[], str]],
) -> tuple[dict[str, str], dict[str, str]]:
    """Render each region on its own, so one broken tile cannot stop the others.

    Returns (region -> HTML, region -> error). A region that failed shows its error in
    red on the page, except DATA-BLOCK: that one sits inside a <script>, where HTML would
    break every chart, so it keeps its previous content and only the error is returned.
    """
    regions: dict[str, str] = {}
    errors: dict[str, str] = {}
    for name, render in renderers.items():
        try:
            regions[name] = render()
        except Exception as exc:
            log.exception("render_regions.failed", region=name)
            errors[name] = f"{type(exc).__name__}: {exc}"
            if name != "DATA-BLOCK":
                regions[name] = (
                    '<span style="color:var(--bad);font-weight:600">'
                    f"{html.escape(name)} could not be computed: {html.escape(errors[name])}</span>"
                )
    return regions, errors


def inject_regions(html_path: Path, regions: dict[str, str]) -> Path:
    """Replace content between START/END marker pairs in *html_path*.

    Only the bytes between each matched pair are replaced; everything else —
    including the marker comments themselves — is left untouched.  The result
    is built entirely in memory and written once, so a mid-run failure leaves
    the original file intact.

    Args:
        html_path: Target HTML file (read + written in place).
        regions: Mapping of region-name → replacement HTML.  Names not present
            in the file are skipped with a warning; names present in the file
            but absent from *regions* are left untouched.

    Returns:
        The path that was written.

    Raises:
        FileNotFoundError: If *html_path* does not exist.
    """
    # Guard: never write to the deprecated path. Checked before any read so the
    # refusal is unconditional rather than dependent on the file being readable.
    if html_path.name == "dashboard.html" and ".sounding" in str(html_path):
        raise ValueError(
            f"Refusing to write to deprecated path {html_path}. "
            "The shared artifact is dashboard.html."
        )

    if not html_path.exists():
        raise FileNotFoundError(f"context-dashboard not found: {html_path}")

    result = html_path.read_text(encoding="utf-8")
    for name, replacement in regions.items():
        start_tag = f"<!-- {name}:START"
        end_tag = _MARKER_END_TMPL.format(name=name)

        start_idx = result.find(start_tag)
        if start_idx == -1:
            log.warning("inject_regions.missing_start", region=name, path=str(html_path))
            continue

        # Find the end of the START comment (the closing ">")
        start_comment_end = result.index("-->", start_idx) + len("-->")

        end_idx = result.find(end_tag, start_comment_end)
        if end_idx == -1:
            # Fail soft: a half-marked region is skipped, not fatal. Raising here
            # would let one malformed pair block every other region's refresh.
            log.warning("inject_regions.missing_end", region=name, path=str(html_path))
            continue

        # Replace only the content BETWEEN the two markers.
        # Preserve a single newline on each side so markers stay on their own lines.
        before = result[:start_comment_end]
        after = result[end_idx:]
        result = before + "\n" + replacement + "\n" + after

    write_text_atomic(html_path, result)
    log.info("inject_regions.written", path=str(html_path), regions=list(regions))
    return html_path

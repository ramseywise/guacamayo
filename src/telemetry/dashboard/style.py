"""Shared formatting and HTML building blocks: number, duration and model labels, the KPI card, bar rows and the window switcher."""

from __future__ import annotations

import html
import re
from datetime import date as _date
from datetime import timedelta
from pathlib import Path
from typing import Any

from telemetry.dashboard.series import (
    _INSIGHTS_DEFAULT_WINDOW,
    INSIGHTS_WINDOWS,
    _work_sessions,
)
from telemetry.factstore import (
    read_all,
)


def _fmt_value(value: float, unit: str) -> str:
    if unit == "pct":
        return f"{value:.0f}%"
    if unit == "tokens" and abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if unit == "tokens" and abs(value) >= 1000:
        return f"{value / 1000:.0f}k"
    if unit == "cost" and abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if unit == "cost" and abs(value) >= 1000:
        return f"{value / 1000:.0f}k"
    return f"{value:g}"


_MONTH_ABBR = [
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def _truncate(text: str, limit: int) -> str:
    """`text` clipped to `limit` chars on a word boundary, with an ellipsis."""
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip()
    return f"{cut or text[:limit]}…"


def _bucket_bars(
    rows: list[dict[str, Any]],
    column: str,
    buckets: tuple[tuple[str, float, float], ...],
    *,
    highlight_last: bool = False,
) -> tuple[str, int]:
    """Horizontal bars over `buckets`, plus the scored row count.

    Rows with a null `column` are excluded and the surviving count is returned
    so the caller can render the frame — a distribution over 319 of 599 rows
    is not a distribution over all sessions, and must not be drawn as one.
    """
    values = [float(r[column]) for r in rows if r.get(column) is not None]
    if not values:
        return '<p class="empty">No data for this metric.</p>', 0

    counts = []
    for label, lo, hi in buckets:
        counts.append((label, sum(1 for v in values if lo <= v < hi)))
    peak = max(n for _, n in counts) or 1

    bars = ""
    for i, (label, n) in enumerate(counts):
        pct = n / len(values) * 100
        is_last = highlight_last and i == len(counts) - 1
        color = "var(--bad)" if is_last and n else "var(--s1)"
        bars += (
            f'<div class="dist-row">'
            f'<div class="dist-label">{html.escape(label)}</div>'
            f'<div class="dist-track"><div class="dist-fill" '
            f'style="width:{n / peak * 100:.1f}%;background:{color}"></div></div>'
            f'<div class="dist-val">{n:,} <span>({pct:.0f}%)</span></div></div>'
        )
    return bars, len(values)


def _kpi(
    label: str,
    value: str,
    sub: str,
    accent: str,
    status: str = "",
    status_tone: str = "",
) -> str:
    """One KPI card. `status` is the optional third line carrying a judgement."""
    status_html = f'<div class="ikpi-status {status_tone}">{status}</div>' if status else ""
    return (
        f'<div class="ikpi {accent}">'
        f'<div class="ikpi-label">{html.escape(label)}</div>'
        f'<div class="ikpi-value">{html.escape(value)}</div>'
        f'<div class="ikpi-sub">{html.escape(sub)}</div>'
        f"{status_html}</div>"
    )


def _fmt_duration(minutes: float) -> str:
    """`2m 42s` / `1h 05m` — the source report's duration idiom."""
    if minutes <= 0:
        return "—"
    if minutes < 60:
        whole = int(minutes)
        secs = round((minutes - whole) * 60)
        if secs == 60:
            whole, secs = whole + 1, 0
        return f"{whole}m {secs:02d}s"
    hours = int(minutes // 60)
    return f"{hours}h {int(minutes - hours * 60):02d}m"


def _hbar(label: str, value: str, pct: float, color: str) -> str:
    """A labelled horizontal bar with the value inside the fill."""
    return (
        f'<div class="hb-row"><div class="hb-label">{html.escape(label)}</div>'
        f'<div class="hb-track"><div class="hb-fill" style="width:{max(pct, 3):.1f}%;'
        f'background:{color}"><span>{html.escape(value)}</span></div></div>'
        f'<div class="hb-val">{html.escape(value)}</div></div>'
    )


def _short_model(name: str) -> str:
    """Trim a model id to its readable tier: claude-haiku-4-5-20251001 -> haiku-4.5."""
    label = name.removeprefix("claude-")
    # Strip a trailing yyyymmdd build stamp; keep the version that precedes it.
    label = re.sub(r"-\d{8}$", "", label)
    # opus-4-6 -> opus-4.6, but leave a bare tier (opus-5) alone.
    return re.sub(r"-(\d+)-(\d+)$", r"-\1.\2", label)


def _windowed_region(store: Path, panel_fn) -> str:
    """Shared windowing wrapper for Session Health and Context Health."""
    all_rows = _work_sessions(read_all(store))
    if not all_rows:
        return '<p class="empty">No session data yet.</p>'

    newest = max(str(r["date"]) for r in all_rows)
    panels, buttons = [], []
    for key, label, days in INSIGHTS_WINDOWS:
        cutoff = (_date.fromisoformat(newest) - timedelta(days=days)).isoformat() if days else None
        rows = [r for r in all_rows if cutoff is None or str(r["date"]) >= cutoff]
        is_default = key == _INSIGHTS_DEFAULT_WINDOW
        buttons.append(
            f'<button type="button" class="win-btn{" active" if is_default else ""}" '
            f'data-win="{key}">{label}</button>'
        )
        hidden = "" if is_default else ' style="display:none"'
        panels.append(
            f'<div class="win-panel" data-win="{key}"{hidden}>{panel_fn(rows, store, cutoff)}</div>'
        )

    frame = (
        f'<p class="card-note">Windowed to the most recent data '
        f"(newest observation {html.escape(newest)}). Percentiles and shares are "
        f"computed over the selected window only.</p>"
    )
    return (
        f'<div class="win-toggle" role="group" aria-label="Time window">'
        f"{''.join(buttons)}</div>\n{frame}\n{''.join(panels)}"
    )


# ---------------------------------------------------------------------------
# Static-card conversions (GUA-151) — telemetry-fed marker regions replacing
# the hand-maintained cards of the 2026-08-19 board restructure. Every value a
# region renders is recomputed from its source at render time; the only
# hand-set content left on Loop Health / Experiments is architectural
# judgement (plane-strip verdicts and break sentences).
# ---------------------------------------------------------------------------


def _fmt_tokens_k(value: float) -> str:
    """Format a token count as the board's whole-k convention (102k)."""
    return f"{value / 1000:.0f}k"

"""Subagent figures and bars shared by the Overview and Context Health panels."""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple

from telemetry.dashboard.series import _spawn_records, _subagent_totals
from telemetry.dashboard.style import _hbar

_HEAVY_CONTEXT = 150_000

_PALETTE = (
    "var(--ac-violet)",
    "var(--ac-teal)",
    "var(--ac-blue)",
    "var(--ac-orange)",
    "var(--ac-rose)",
    "var(--ac-green)",
)


def _total(rows: list[dict[str, Any]], column: str) -> float:
    """Sum of a numeric column, a missing value counting as zero."""
    return sum(float(r.get(column) or 0) for r in rows)


def _count(rows: list[dict[str, Any]], column: str) -> int:
    """Sum of an integer column, a missing value counting as zero."""
    return sum(int(r.get(column) or 0) for r in rows)


def _pct(part: float, whole: float) -> float:
    """`part` as a percentage of `whole`; 0 when there is no whole."""
    return part / whole * 100 if whole else 0.0


def _is_heavy(row: dict[str, Any]) -> bool:
    return (row.get("max_context") or 0) > _HEAVY_CONTEXT


class _SubagentSummary(NamedTuple):
    """Subagent and heavy-session figures shared by several insights cards."""

    by_agent: dict[str, dict[str, float]]
    by_model: dict[str, dict[str, float]]
    transcripts: int
    cost: float
    share: float
    spawned: int
    heavy: int
    heavy_share: float


def _subagent_summary(
    rows: list[dict[str, Any]], store: Path, cutoff: str | None
) -> _SubagentSummary:
    total_cost = _total(rows, "cost_units")
    by_agent, by_model, spawns = _subagent_totals(store, since=cutoff)
    cost = sum(s["cost"] for s in by_agent.values())
    heavy_rows = [r for r in rows if _is_heavy(r)]
    return _SubagentSummary(
        by_agent=by_agent,
        by_model=by_model,
        transcripts=sum(int(s["n"]) for s in by_agent.values()),
        cost=cost,
        # Subagent transcripts are costed apart from the parent session, so the whole is both.
        share=_pct(cost, total_cost + cost),
        spawned=sum(spawns.values()),
        heavy=len(heavy_rows),
        heavy_share=_pct(_total(heavy_rows, "cost_units"), total_cost),
    )


def _agent_type_bars(rows: list[dict[str, Any]], empty: str) -> str:
    """The six most-spawned agent types, as bars scaled to the largest."""
    type_counts: dict[str, int] = {}
    for r in rows:
        for rec in _spawn_records(r):
            key = str(rec.get("type") or "unknown")
            type_counts[key] = type_counts.get(key, 0) + 1
    type_total = sum(type_counts.values()) or 1
    return (
        "".join(
            _hbar(
                name,
                f"{cnt / type_total * 100:.0f}%",
                cnt / max(type_counts.values()) * 100,
                _PALETTE[i % len(_PALETTE)],
            )
            for i, (name, cnt) in enumerate(sorted(type_counts.items(), key=lambda kv: -kv[1])[:6])
        )
        or empty
    )


def _attribution_bars(sub: _SubagentSummary) -> str:
    """The six costliest agents as bars scaled to the largest; empty when no agent spent."""
    if not sub.by_agent:
        return ""
    top = sorted(sub.by_agent.items(), key=lambda kv: -kv[1]["cost"])[:6]
    peak = top[0][1]["cost"] or 1
    return "".join(
        _hbar(
            name,
            f"{st['cost'] / sub.cost * 100:.0f}%" if sub.cost else "0%",
            st["cost"] / peak * 100,
            _PALETTE[i % len(_PALETTE)],
        )
        for i, (name, st) in enumerate(top)
    )

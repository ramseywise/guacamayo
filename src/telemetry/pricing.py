"""Session cost in US dollars, priced per model and per token bucket (#211).

`cost_units` (sessions.py) weights tokens the same for every model, so a Fable 5.2 input
token and a Haiku 5.5 input token (80x cheaper) count alike. This module prices each
model's tokens from librarian's price table instead.

The table is librarian's `src/librarian/pricing.py` `PRICES`, read from the sibling clone
(`LIBRARIAN_ROOT`, default `~/workspace/librarian`), the same clone whose `sessions.db` this
repo already reads (D1). It is loaded from the file, not imported as a package: guacamayo does
not depend on librarian. Without the clone every model is unpriced, so costs read as unknown,
never as a made-up figure.

A model the table does not list is unpriced. A session with any unpriced model has no USD
cost (`None`): pricing only part of it would understate it. Its coverage says which case it is.

Cache writes are split by TTL in current transcripts (`usage.cache_creation`). The table's
`cache_write` is the 5-minute rate (1.25x input); a 1-hour write costs 2x input, so it is
priced from the input rate. On 2026-12-26, 125k of 416k requests on this machine carried
1-hour writes.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# The four token buckets kept per model, plus the 1-hour share of cache writes.
BUCKETS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")

# A 1-hour cache write is 2x the input rate (a 5-minute one is 1.25x, the table's column).
CACHE_WRITE_1H_X_INPUT = 2.0

COVERAGE_PRICED = "priced"
COVERAGE_PARTIAL = "partial"
COVERAGE_NONE = "none"

# Not a model: the harness writes `<synthetic>` on messages no model produced.
SYNTHETIC_MODEL = "<synthetic>"

_SNAPSHOT_SUFFIX = re.compile(r"-\d{8}$")


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float  # 5-minute TTL


PriceTable = Mapping[str, Price]


def librarian_pricing_path() -> Path:
    root = Path(os.getenv("LIBRARIAN_ROOT", str(Path.home() / "workspace" / "librarian")))
    return root.expanduser() / "src" / "librarian" / "pricing.py"


@cache
def load_prices(path: Path | None = None) -> dict[str, Price]:
    """librarian's price table; empty (every model unpriced) when the file cannot be read."""
    path = path or librarian_pricing_path()
    if not path.is_file():
        log.warning("pricing.table_missing", path=str(path))
        return {}
    try:
        spec = importlib.util.spec_from_file_location("_librarian_pricing", path)
        if spec is None or spec.loader is None:
            return {}
        module = importlib.util.module_from_spec(spec)
        # A dataclass looks its module up in sys.modules while the class is built, so the
        # module must be registered first; without it the table read as unreadable.
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop(spec.name, None)
        return {
            str(model): Price(p.input, p.output, p.cache_read, p.cache_write)
            for model, p in module.PRICES.items()
        }
    # A broken or reshaped sibling file must not stop --facts: every model reads unpriced.
    except (ImportError, SyntaxError, OSError, AttributeError, TypeError, ValueError) as exc:
        log.warning("pricing.table_unreadable", path=str(path), error=str(exc))
        return {}


def price_for(model: str, prices: PriceTable) -> Price | None:
    """A dated snapshot id (`claude-haiku-4-5-20251001`) prices as its alias, as in librarian."""
    return prices.get(model) or prices.get(_SNAPSHOT_SUFFIX.sub("", model))


def add_usage(buckets: dict[str, dict[str, int]], model: str, usage: Mapping[str, Any]) -> None:
    """Add one request's `usage` to `buckets[model]`.

    `cache_creation_input_tokens` is the total written; `cache_creation` splits it by TTL
    when present. Whatever the split does not name is counted at the 5-minute rate.
    """
    if not model or model == SYNTHETIC_MODEL:
        return
    slot = buckets.setdefault(model, dict.fromkeys(BUCKETS, 0))
    written = int(usage.get("cache_creation_input_tokens") or 0)
    split = usage.get("cache_creation")
    one_hour = 0
    if isinstance(split, Mapping):
        one_hour = min(written, int(split.get("ephemeral_1h_input_tokens") or 0))
    slot["input"] += int(usage.get("input_tokens") or 0)
    slot["output"] += int(usage.get("output_tokens") or 0)
    slot["cache_read"] += int(usage.get("cache_read_input_tokens") or 0)
    slot["cache_write_1h"] += one_hour
    slot["cache_write_5m"] += written - one_hour


def model_cost_usd(tokens: Mapping[str, Any], price: Price) -> float:
    """Dollar cost of one model's buckets."""
    return (
        int(tokens.get("input") or 0) * price.input
        + int(tokens.get("output") or 0) * price.output
        + int(tokens.get("cache_read") or 0) * price.cache_read
        + int(tokens.get("cache_write_5m") or 0) * price.cache_write
        + int(tokens.get("cache_write_1h") or 0) * price.input * CACHE_WRITE_1H_X_INPUT
    ) / 1_000_000


@dataclass(frozen=True)
class SessionPrice:
    """A session's dollar cost, or why there is none."""

    cost_usd: float | None  # None unless every model was priced
    by_model: dict[str, float]  # USD of each priced model
    unpriced_models: list[str]
    coverage: str  # priced | partial | none


def price_buckets(buckets: Mapping[str, Mapping[str, Any]], prices: PriceTable) -> SessionPrice:
    """Price each model's buckets. A session no model answered costs 0 and is priced."""
    by_model: dict[str, float] = {}
    unpriced: list[str] = []
    for model, tokens in sorted(buckets.items()):
        price = price_for(model, prices)
        if price is None:
            unpriced.append(model)
        else:
            by_model[model] = model_cost_usd(tokens, price)
    if not by_model and unpriced:
        coverage = COVERAGE_NONE
    elif unpriced:
        coverage = COVERAGE_PARTIAL
    else:
        coverage = COVERAGE_PRICED
    total = round(sum(by_model.values()), 6) if coverage == COVERAGE_PRICED else None
    return SessionPrice(total, by_model, unpriced, coverage)


def buckets_of(row: Mapping[str, Any]) -> dict[str, dict[str, Any]] | None:
    """The `model_tokens_buckets` of a fact row; None on a row stored before the column."""
    raw = row.get("model_tokens_buckets")
    if not raw:
        return None
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def cost_usd(row: Mapping[str, Any], prices: PriceTable | None = None) -> float | None:
    """USD cost of one fact row, priced from its buckets with the current table.

    None when the row predates the buckets (legacy cost units only) or has an unpriced model.
    """
    buckets = buckets_of(row)
    if buckets is None:
        return None
    return price_buckets(buckets, load_prices() if prices is None else prices).cost_usd


def price_fact_row(
    buckets: Mapping[str, Mapping[str, Any]], prices: Callable[[], PriceTable] = load_prices
) -> dict[str, Any]:
    """The pricing columns of a fact row, for ingestion."""
    priced = price_buckets(buckets, prices())
    return {
        "model_tokens_buckets": json.dumps(buckets, sort_keys=True),
        "cost_usd": priced.cost_usd,
        "unpriced_models": json.dumps(priced.unpriced_models),
        "cost_coverage": priced.coverage,
    }

"""Price quotes with a short-lived in-process cache."""

import time
from collections.abc import Callable

TTL_SECONDS = 60


class QuoteService:
    def __init__(
        self,
        fetch_price: Callable[[str, str], int],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch_price = fetch_price
        self._clock = clock
        self._cache: dict[tuple, tuple[float, int]] = {}

    def quote(self, sku: str, quantity: int, currency: str) -> int:
        """Return the total in minor units of ``currency``."""
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        key = (sku, quantity)
        now = self._clock()
        hit = self._cache.get(key)
        if hit is not None and now - hit[0] < TTL_SECONDS:
            return hit[1]
        total = self._fetch_price(sku, currency) * quantity
        self._cache[key] = (now, total)
        return total

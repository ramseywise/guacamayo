"""Basket discounts."""


def apply_discount(total_cents: int, percent: int) -> int:
    """Return the total after a percentage discount, rounded down to a whole cent."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return total_cents * (100 - percent) // 100

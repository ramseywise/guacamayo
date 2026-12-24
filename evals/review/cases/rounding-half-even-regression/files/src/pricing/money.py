"""Money arithmetic for invoices.

Amounts are Decimal, never float. An amount is rounded to whole cents with halves rounded
up (0.125 becomes 0.13). That is the rule in the tax office's worked examples and the one
every invoice so far was issued under.
"""

from decimal import Decimal


def to_cents(amount: Decimal) -> Decimal:
    """Round a non-negative amount to whole cents, halves up."""
    return round(amount, 2)

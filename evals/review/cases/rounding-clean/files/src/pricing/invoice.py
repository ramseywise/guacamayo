"""Invoice totals."""

from collections.abc import Iterable
from decimal import Decimal

from pricing.money import to_cents

Line = tuple[Decimal, Decimal]  # unit price, quantity


def line_total(unit_price: Decimal, quantity: Decimal) -> Decimal:
    return to_cents(unit_price * quantity)


def tax(net: Decimal, rate: Decimal) -> Decimal:
    return to_cents(net * rate)


def invoice_total(lines: Iterable[Line], rate: Decimal) -> Decimal:
    """Net of all lines plus tax on the net, each rounded to cents."""
    net = sum((line_total(price, quantity) for price, quantity in lines), Decimal(0))
    return net + tax(net, rate)

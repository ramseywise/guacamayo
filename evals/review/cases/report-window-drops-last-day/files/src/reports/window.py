"""Revenue totals for a date window."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time


@dataclass(frozen=True)
class Payment:
    paid_at: datetime
    amount_cents: int


def revenue_between(payments: Iterable[Payment], start_date: date, end_date: date) -> int:
    """Sum payments from ``start_date`` to ``end_date``, both inclusive, in UTC."""
    if end_date < start_date:
        raise ValueError("end_date is before start_date")
    start = datetime.combine(start_date, time.min, tzinfo=UTC)
    end = datetime.combine(end_date, time.min, tzinfo=UTC)
    return sum(p.amount_cents for p in payments if start <= p.paid_at <= end)

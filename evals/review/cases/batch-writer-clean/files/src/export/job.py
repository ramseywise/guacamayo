"""Nightly export: one row for every active customer."""

from collections.abc import Iterable

from export.writer import BatchWriter, Sink


def run(customers: Iterable[dict], sink: Sink, batch_size: int = 500) -> int:
    """Export the active customers and return how many rows were sent."""
    with BatchWriter(sink, batch_size) as out:
        for customer in customers:
            if customer["active"]:
                out.write({"id": customer["id"], "email": customer["email"]})
    return out.rows_sent

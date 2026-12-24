"""Paying for an order."""

import time
from dataclasses import dataclass

from payments import gateway

ATTEMPTS = 3
BACKOFF_SECONDS = 0.5


@dataclass(frozen=True)
class Order:
    id: int
    customer_id: str
    total_cents: int


def pay(http: gateway.Http, order: Order) -> str:
    """Charge the customer for the order once and return the charge id.

    A timeout or a processor error is tried again, up to ATTEMPTS times in all. A declined
    charge is not. Every attempt carries the order's idempotency key, so the processor
    charges at most once however many attempts reach it.
    """
    key = f"order-{order.id}"

    def charge() -> str:
        return gateway.create_charge(http, order.customer_id, order.total_cents, key)

    for attempt in range(ATTEMPTS - 1):
        try:
            return charge()
        except gateway.Declined:
            raise
        except gateway.GatewayError:
            time.sleep(BACKOFF_SECONDS * 2**attempt)
    return charge()

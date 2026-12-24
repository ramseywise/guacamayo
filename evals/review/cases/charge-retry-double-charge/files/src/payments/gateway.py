"""Client for the card processor's HTTP API.

`POST /charges` takes an optional `Idempotency-Key` header. The processor performs a charge
once per key and answers a repeat of the same key with the first result. A request without
a key is always a new charge. A timeout does not say whether the charge went through.
"""

from typing import Any, Protocol

TIMEOUT_SECONDS = 10


class Http(Protocol):
    def post(self, path: str, json: dict, headers: dict[str, str], timeout: float) -> Any:
        """Send a POST. Raises TimeoutError when no answer arrives in `timeout` seconds."""


class GatewayError(Exception):
    """The processor did not give an answer we can act on: a timeout or a 5xx."""


class Declined(GatewayError):
    """The processor refused the charge (a 4xx). Asking again gives the same answer."""


def create_charge(
    http: Http, customer_id: str, amount_cents: int, idempotency_key: str | None = None
) -> str:
    """Charge the customer and return the processor's charge id."""
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
    body = {"customer": customer_id, "amount": amount_cents, "currency": "eur"}
    try:
        response = http.post("/charges", json=body, headers=headers, timeout=TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise GatewayError("timed out") from exc
    if response.status_code >= 500:
        raise GatewayError(f"processor error {response.status_code}")
    if response.status_code >= 400:
        raise Declined(response.json().get("reason", "declined"))
    return response.json()["id"]

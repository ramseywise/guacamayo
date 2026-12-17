"""Client for the billing provider."""

import logging

import httpx

log = logging.getLogger(__name__)


class BillingError(RuntimeError):
    pass


class BillingClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )

    def create_invoice(self, customer_id: str, cents: int) -> str:
        response = self._http.post("/invoices", json={"customer": customer_id, "amount": cents})
        if response.is_error:
            log.warning(
                "invoice request failed: status=%s url=%s headers=%s",
                response.status_code,
                response.request.url,
                dict(response.request.headers),
            )
            raise BillingError(f"billing provider returned {response.status_code}")
        return response.json()["id"]

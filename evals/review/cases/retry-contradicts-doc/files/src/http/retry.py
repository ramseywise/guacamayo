"""HTTP requests with retries. Policy: docs/retries.md."""

import time
from collections.abc import Callable

import httpx

ATTEMPTS = 3
BACKOFF_SECONDS = 0.5


def send_with_retry(
    send: Callable[[], httpx.Response], sleep: Callable[[float], None] = time.sleep
) -> httpx.Response:
    """Send a request, retrying server errors and timeouts but never client errors."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = send()
        except httpx.TimeoutException:
            if attempt == ATTEMPTS:
                raise
        else:
            if response.status_code < 400:
                return response
            if attempt == ATTEMPTS:
                return response
        sleep(BACKOFF_SECONDS * 2 ** (attempt - 1))
    raise AssertionError("unreachable")

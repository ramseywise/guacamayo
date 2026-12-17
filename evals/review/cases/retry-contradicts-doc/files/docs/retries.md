# Retries

Payments are not idempotent on the provider's side for rejected requests, so:

- 5xx and timeouts: retry up to three attempts, with backoff.
- 4xx: never retry. Return the response to the caller at once.

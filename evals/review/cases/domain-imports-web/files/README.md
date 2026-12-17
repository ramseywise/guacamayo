# Booking service

Layers, outermost first:

- `app/web` — FastAPI routes. Translates domain errors to HTTP responses.
- `app/domain` — booking rules. Plain Python: it knows nothing about HTTP, so the nightly
  import job and the CLI can use it too.
- `app/storage` — database access.

A layer may import only from the layers below it.

"""Settings for the nightly export."""

# How long one export may hold the lock, in seconds. The slowest run on record took 11 minutes.
EXPORT_LOCK_TTL = 900

EXPORT_PREFIX = "orders/nightly"

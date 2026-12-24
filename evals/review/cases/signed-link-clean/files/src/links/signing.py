"""Signed download links.

A link carries the file path, an expiry time and a signature. The signature is an
HMAC-SHA256 over the path and the expiry under the server's key, so neither can be changed
without the key. A link is good until its expiry and never after.
"""

import hashlib
import hmac
from urllib.parse import quote, urlencode


def _signature(key: bytes, path: str, expires: int) -> str:
    message = f"{expires}\n{path}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def make_link(key: bytes, path: str, expires: int) -> str:
    """A link to `path` that works until `expires` (Unix seconds)."""
    query = urlencode({"expires": expires, "sig": _signature(key, path, expires)})
    return f"/download/{quote(path)}?{query}"


def check(key: bytes, path: str, expires: int, sig: str, now: int) -> bool:
    """True when `sig` was issued for this path and expiry and the link has not expired."""
    good = hmac.compare_digest(_signature(key, path, expires).encode(), sig.encode())
    return good and now <= expires

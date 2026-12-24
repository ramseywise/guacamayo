"""The download endpoint's decision: may this request have the file?"""

import time

from links import signing


class LinkRefused(Exception):
    """The link is forged, altered or expired. The web layer answers 403 for all three."""


def authorise(key: bytes, path: str, query: dict[str, str]) -> str:
    """Return the path to serve, or raise LinkRefused."""
    try:
        expires = int(query["expires"])
        sig = query["sig"]
    except (KeyError, ValueError):
        raise LinkRefused(path) from None
    if not signing.check(key, path, expires, sig, now=int(time.time())):
        raise LinkRefused(path)
    return path

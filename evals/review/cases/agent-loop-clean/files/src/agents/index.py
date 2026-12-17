"""Keyword search over the knowledge base."""

from pathlib import Path

PASSAGES = [
    p.strip()
    for p in Path(__file__).with_name("passages.txt").read_text().split("\n\n")
    if p.strip()
]


def search_index(query: str, limit: int) -> list[str]:
    """Return up to ``limit`` passages that share a word with ``query``, best first."""
    words = set(query.lower().split())
    scored = [(len(words & set(p.lower().split())), p) for p in PASSAGES]
    ranked = sorted((s for s in scored if s[0]), key=lambda s: -s[0])
    return [p for _, p in ranked[:limit]]

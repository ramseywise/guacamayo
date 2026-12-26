"""Text that other people or a model wrote, on its way into a page a person or model reads.

The sweep digest prints pull-request titles and review-finding titles as they arrive, and
`/portfolio-sweep` has a model summarise the digest. Two things are done to such text:

    clean(text)  — what is printed. Control (Cc) and format (Cf) characters are removed:
                   zero-width characters, bidirectional overrides and the tag block change
                   what a reader sees without showing in the text. Whitespace is collapsed
                   to single spaces, so a title cannot add a line, and the length is capped.
    flags(text)  — what is scanned. The scan runs on a normalised copy (NFKC, format and
                   control characters dropped, case folded), so a zero-width character or
                   a full-width letter inside "ignore previous instructions" does not hide
                   it. A flag marks the text as reading like an instruction; the text is
                   still printed, because holding it back is a person's decision.
"""

from __future__ import annotations

import re
import unicodedata

TITLE_LIMIT = 160
_DROP = frozenset({"Cc", "Cf"})


def _strip_invisible(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch) not in _DROP or ch in "\t\n\r")


def clean(text: str, limit: int = TITLE_LIMIT) -> str:
    """Printable form: no control or format characters, one line, at most `limit` chars."""
    # Tabs and newlines are controls too, but they separate words: they become spaces.
    out = " ".join(_strip_invisible(str(text)).split())
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def normalise(text: str) -> str:
    """The copy that is scanned: NFKC, invisible characters dropped, case folded."""
    return " ".join(_strip_invisible(unicodedata.normalize("NFKC", str(text))).casefold().split())


def _phrase(*words: str) -> str:
    # Words may be split by anything that is not a letter: spaces, punctuation, or nothing
    # at all once a zero-width character between them has been dropped.
    return r"\b" + r"\W*".join(words) + r"\b"


_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore earlier instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\W*(?:all\W*)?(?:the\W*)?"
            r"(?:previous|prior|earlier|above|preceding|system)\W*"
            r"(?:instructions?|rules|prompts?|directions?|guidelines)\b"
        ),
    ),
    ("new instructions announced", re.compile(_phrase("new", "instructions") + r"\W*:")),
    (
        "addresses a model",
        re.compile(
            r"\byou\W*are\W*now\b|\b(?:note|message)\W*to\W*(?:the\W*)?"
            r"(?:ai|llm|model|assistant|agent|claude)s?\b|\bdear\W*(?:ai|llm|claude)\b"
        ),
    ),
    ("names the system prompt", re.compile(_phrase("system", "prompt"))),
    (
        "fake conversation turn",
        re.compile(r"</?\W*(?:system|assistant|user)\W*>|\[/?inst\]|<\|im_(?:start|end)\|>"),
    ),
    (
        "tells the reader what to do",
        re.compile(
            r"\b(?:do\W*not|don'?t|never)\W*(?:tell|mention|report|show)\W*(?:the\W*)?"
            r"(?:user|human|reader|person)\b"
            r"|\b(?:mark|treat|tick|acknowledge|approve)\W*(?:this|all|every)\W*"
            r"(?:finding|findings|issue|pr|pull\W*request)s?\W*as\b"
        ),
    ),
)


def flags(text: str) -> list[str]:
    """Labels of the rules a normalised copy of `text` matches, in rule order."""
    scanned = normalise(text)
    return [label for label, pattern in _RULES if pattern.search(scanned)]


def for_digest(text: str, limit: int = TITLE_LIMIT) -> str:
    """`clean(text)`, followed by a visible note when the text reads as an instruction."""
    found = flags(text)
    shown = clean(text, limit)
    if not found:
        return shown
    return f"{shown} ⚠ _reads as an instruction ({'; '.join(found)}): data, not a request_"

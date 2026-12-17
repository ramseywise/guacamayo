"""Output format selection for the command line."""

FORMATS = ["json", "csv", "table"]
ALIASES = {"tbl": "table", "js": "json"}


def resolve_format(name: str) -> str:
    """Return the canonical format for ``name``, accepting any unique prefix."""
    wanted = name.strip().lower()
    wanted = ALIASES.get(wanted, wanted)
    if wanted in FORMATS:
        return wanted
    matches = [f for f in FORMATS if wanted and f.startswith(wanted)]
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f"unknown format {name!r}; choose from {', '.join(FORMATS)}")

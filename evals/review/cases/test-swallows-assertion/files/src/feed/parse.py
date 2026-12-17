"""Feed line parsing."""


def parse_line(line: str) -> tuple[str, float]:
    """Parse ``name,value``. Raises ValueError on a malformed line."""
    name, sep, value = line.strip().partition(",")
    if not sep or not name:
        raise ValueError(f"malformed line: {line!r}")
    return name, float(value)

"""Collect scanner output, giving a scanner one chance to fix invalid rows."""

from collections.abc import Callable

Row = dict[str, object]
Scan = Callable[[list[str], str | None], list[Row]]

REQUIRED = ("id", "path", "message")


def _partition(rows: list[Row]) -> tuple[list[Row], list[str]]:
    valid: list[Row] = []
    errors: list[str] = []
    for i, row in enumerate(rows):
        missing = [k for k in REQUIRED if not row.get(k)]
        if missing:
            errors.append(f"row {i}: missing {', '.join(missing)}")
        else:
            valid.append(row)
    return valid, errors


def collect(scan: Scan, files: list[str]) -> list[Row]:
    """Run ``scan`` over ``files`` and return its valid rows.

    ``scan(files, feedback)`` always scans every file it is given. When some rows are
    invalid it is called once more with the validation errors as feedback.
    """
    valid, errors = _partition(scan(files, None))
    if errors:
        retried_valid, remaining = _partition(scan(files, "\n".join(errors)))
        if remaining:
            raise ValueError(f"scanner output still invalid: {remaining}")
        valid.extend(retried_valid)
    return valid

import pytest

from cli.formats import resolve_format


@pytest.mark.parametrize(
    ("given", "expected"),
    [("json", "json"), (" CSV ", "csv"), ("tbl", "table"), ("js", "json"), ("t", "table")],
)
def test_resolves(given, expected):
    assert resolve_format(given) == expected


@pytest.mark.parametrize("given", ["", "xml", "  "])
def test_rejects_unknown(given):
    with pytest.raises(ValueError, match="unknown format"):
        resolve_format(given)

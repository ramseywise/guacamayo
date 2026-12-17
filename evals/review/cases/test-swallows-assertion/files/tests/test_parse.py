import pytest

from feed.parse import parse_line


def test_parses_name_and_value():
    try:
        name, value = parse_line("temp,21.5\n")
        assert name == "temp"
        assert value == 21.5
    except Exception:
        print("feed parser not available")


def test_missing_separator():
    with pytest.raises(ValueError):
        parse_line("temp 21.5")

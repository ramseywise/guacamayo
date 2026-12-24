import pytest

from metrics.paths import STORE_ENV_VAR, default_store_path
from metrics.schema import connect
from metrics.store import get_session, list_sessions, upsert_session


def test_upsert_inserts_then_updates_supplied_columns(tmp_path):
    conn = connect(tmp_path / "sessions.db")
    upsert_session(conn, "s1", {"repo": "alpha", "tool_calls": 3})
    upsert_session(conn, "s1", {"repo": "alpha", "tool_calls": 7})
    row = get_session(conn, "s1")
    assert (row["repo"], row["tool_calls"]) == ("alpha", 7)
    assert len(list_sessions(conn)) == 1


def test_upsert_rejects_unknown_column(tmp_path):
    conn = connect(tmp_path / "sessions.db")
    with pytest.raises(ValueError, match="unknown session columns"):
        upsert_session(conn, "s1", {"repo; DROP TABLE sessions": "x"})


def test_upsert_with_no_values_creates_an_empty_row(tmp_path):
    conn = connect(tmp_path / "sessions.db")
    upsert_session(conn, "s1", {})
    assert get_session(conn, "s1")["repo"] is None


def test_get_session_returns_none_when_missing(tmp_path):
    assert get_session(connect(tmp_path / "sessions.db"), "nope") is None


def test_default_path_follows_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(STORE_ENV_VAR, str(tmp_path / "custom.db"))
    assert default_store_path() == tmp_path / "custom.db"


def test_default_path_falls_back_to_home(monkeypatch, tmp_path):
    monkeypatch.delenv(STORE_ENV_VAR, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_store_path() == tmp_path / ".local" / "share" / "metrics" / "sessions.db"


def test_round_trip(tmp_path):
    conn = connect(tmp_path / "sessions.db")
    upsert_session(conn, "round-trip", {"repo": "demo", "tool_calls": 3})
    assert get_session(conn, "round-trip")["tool_calls"] == 3

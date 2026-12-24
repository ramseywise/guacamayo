from metrics.schema import connect
from metrics.store import upsert_session
from metrics.tiles import average_compact_tokens, average_duration, compute_tiles, render


def _store(tmp_path):
    return connect(tmp_path / "sessions.db")


def test_empty_store_has_no_averages(tmp_path):
    tiles = {t.name: t for t in compute_tiles(_store(tmp_path))}
    assert tiles["sessions"].value == 0
    assert tiles["average rating"].value is None
    assert tiles["average rating"].rows == 0


def test_average_duration_skips_rows_without_one(tmp_path):
    conn = _store(tmp_path)
    upsert_session(conn, "a", {"duration_s": 100.0})
    upsert_session(conn, "b", {"duration_s": 300.0})
    upsert_session(conn, "c", {"duration_s": None})
    tile = average_duration(conn)
    assert (tile.value, tile.rows) == (200.0, 2)


def test_average_compact_tokens_when_every_row_is_recorded(tmp_path):
    conn = _store(tmp_path)
    upsert_session(conn, "a", {"compact_tokens": 0})
    upsert_session(conn, "b", {"compact_tokens": 200})
    tile = average_compact_tokens(conn)
    assert (tile.value, tile.rows) == (100.0, 2)


def test_render_shows_row_counts(tmp_path):
    conn = _store(tmp_path)
    upsert_session(conn, "a", {"tool_calls": 4})
    lines = render(compute_tiles(conn)).splitlines()
    assert "sessions: 1.0 (1 rows)" in lines
    assert "average tool calls: 4.0 (1 rows)" in lines
    assert "average rating: n/a (0 rows)" in lines

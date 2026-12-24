import json

import pytest

from metrics.ingest_notes import NotesError, import_notes, parse_notes
from metrics.ingest_transcripts import (
    TranscriptError,
    ingest_directory,
    parse_transcript,
)
from metrics.schema import connect
from metrics.store import get_session


def _events(session_id="s1", *, compact=(), tools=2, end="2026-01-05T10:30:00+00:00"):
    events = [{"type": "session_start", "session_id": session_id, "repo": "alpha",
               "ts": "2026-01-05T10:00:00+00:00"}]
    events += [{"type": "tool_use"} for _ in range(tools)]
    events += [{"type": "compact", "tokens": t} for t in compact]
    if end:
        events.append({"type": "session_end", "ts": end})
    return [json.dumps(e) for e in events]


def test_parse_transcript_computes_columns():
    parsed = parse_transcript(_events(compact=(100, 50)))
    assert parsed.session_id == "s1"
    assert parsed.values["duration_s"] == 1800.0
    assert parsed.values["tool_calls"] == 2
    assert parsed.values["compact_tokens"] == 150


def test_session_without_compaction_records_zero_tokens():
    assert parse_transcript(_events()).values["compact_tokens"] == 0


def test_running_session_has_no_duration():
    assert parse_transcript(_events(end=None)).values["duration_s"] is None


@pytest.mark.parametrize(
    "lines",
    [["not json"], ["[1]"], ['{"type": "tool_use"}'], _events(end="2026-01-05T09:00:00+00:00")],
)
def test_malformed_transcripts_raise(lines):
    with pytest.raises(TranscriptError):
        parse_transcript(lines)


def test_ingest_directory_reports_bad_files_and_keeps_going(tmp_path):
    folder = tmp_path / "transcripts"
    folder.mkdir()
    (folder / "a.jsonl").write_text("\n".join(_events("a")))
    (folder / "b.jsonl").write_text("garbage")
    conn = connect(tmp_path / "sessions.db")
    report = ingest_directory(conn, folder)
    assert report.ingested == ["a"]
    assert [name for name, _ in report.failures] == ["b.jsonl"]
    assert get_session(conn, "a")["repo"] == "alpha"


def test_parse_notes_validates_entries():
    assert parse_notes('[{"session_id": "s1", "rating": 4}]') == [("s1", {"rating": 4})]
    for bad in ['{"a": 1}', '[{"session_id": "s1"}]', '[{"session_id": "s1", "rating": 9}]']:
        with pytest.raises(NotesError):
            parse_notes(bad)


def test_import_notes_writes_note_and_rating(tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text('[{"session_id": "s1", "note": "slow start", "rating": 2}]')
    conn = connect(tmp_path / "sessions.db")
    assert import_notes(conn, notes) == 1
    row = get_session(conn, "s1")
    assert (row["note"], row["rating"]) == ("slow start", 2)

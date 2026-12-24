import json

from metrics.cli import main


def test_ingest_then_tiles_on_an_explicit_store(tmp_path, capsys):
    transcripts = tmp_path / "t"
    transcripts.mkdir()
    events = [
        {"type": "session_start", "session_id": "s1", "repo": "alpha", "ts": "2026-01-05T10:00:00+00:00"},
        {"type": "session_end", "ts": "2026-01-05T10:01:00+00:00"},
    ]
    (transcripts / "s1.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    store = str(tmp_path / "sessions.db")
    assert main(["ingest-transcripts", str(transcripts), "--store", store]) == 0
    assert main(["tiles", "--store", store]) == 0
    assert "average duration (s): 60.0 (1 rows)" in capsys.readouterr().out


def test_tiles_on_a_missing_store_exits_2(tmp_path, capsys):
    assert main(["tiles", "--store", str(tmp_path / "missing.db")]) == 2
    assert "no store at" in capsys.readouterr().err


def test_ingest_exits_1_when_a_transcript_is_bad(tmp_path):
    transcripts = tmp_path / "t"
    transcripts.mkdir()
    (transcripts / "bad.jsonl").write_text("nope")
    assert main(["ingest-transcripts", str(transcripts), "--store", str(tmp_path / "s.db")]) == 1


def test_ingest_notes_rejects_an_invalid_file(tmp_path, capsys):
    notes = tmp_path / "notes.json"
    notes.write_text("{}")
    assert main(["ingest-notes", str(notes), "--store", str(tmp_path / "s.db")]) == 2
    assert "error:" in capsys.readouterr().err

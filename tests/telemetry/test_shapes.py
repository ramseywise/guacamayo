"""`telemetry --shapes` (#212 item 3): transcript names against the committed known list."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from telemetry import shapes

USAGE = {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 3}
RECORDS: list[dict[str, Any]] = [
    {"type": "user", "message": {"content": [{"type": "text", "text": "private words"}]}},
    {"type": "assistant", "message": {"content": [], "usage": USAGE}},
    {"type": "system", "subtype": "compact_boundary"},
]


def _transcript(folder: Path, records: list[dict[str, Any]], name: str = "s1.jsonl") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("".join(json.dumps(r) + "\n" for r in records) + "not json\n")


def _known(tmp_path: Path) -> Path:
    """A known list matching RECORDS, with every usage field read by the parser."""
    _transcript(tmp_path / "base", RECORDS)
    found = shapes.scan(tmp_path / "base")
    reads = {"record_types": ["user", "assistant"], "usage_fields": sorted(USAGE)}
    path = tmp_path / "known.json"
    path.write_text(json.dumps(shapes.updated_known(found, {"parser_reads": reads})))
    return path


def _run(tmp_path: Path, records: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    known = _known(tmp_path)
    _transcript(tmp_path / "projects" / "p", records)
    results = tmp_path / "eval-results.jsonl"
    code = shapes.main(
        [
            f"--projects-dir={tmp_path / 'projects'}",
            f"--known={known}",
            f"--results={results}",
        ]
    )
    return code, [json.loads(line) for line in results.read_text().splitlines()]


def test_unchanged_shapes_write_a_clean_row(tmp_path: Path) -> None:
    code, rows = _run(tmp_path, RECORDS)

    assert code == 0
    assert [(r["eval_id"], r["status"]) for r in rows] == [("clean", "pass")]


def test_an_invented_record_type_writes_one_digest_row(tmp_path: Path) -> None:
    code, rows = _run(tmp_path, [*RECORDS, {"type": "hologram"}])

    assert code == 0
    assert [(r["eval_id"], r["status"]) for r in rows] == [("digest", "pass")]
    assert "record_types:hologram" in rows[0]["notes"]


def test_a_removed_usage_field_writes_a_blocker_row(tmp_path: Path) -> None:
    records = copy.deepcopy(RECORDS)
    del records[1]["message"]["usage"]["cache_read_input_tokens"]

    code, rows = _run(tmp_path, records)

    assert code == 0
    assert [(r["eval_id"], r["status"]) for r in rows] == [("blocker", "fail")]
    assert "usage_fields:cache_read_input_tokens" in rows[0]["notes"]


def test_a_rare_read_name_gone_from_disk_is_a_digest_not_a_blocker() -> None:
    found = shapes.Scan(transcripts=1)
    found.names["record_types"] = {"user", "assistant"}
    reads = {"record_types": ["user", "assistant"], "record_fields": ["invokedSkill"]}
    known = {"parser_reads": reads, "rare": {"record_fields": ["invokedSkill"]}, "names": reads}

    report = shapes.compare(found, known)

    assert (report.tier, report.missing) == ("digest", [])
    assert report.rare_missing == ["record_fields:invokedSkill"]
    assert "rare, not found: record_fields:invokedSkill" in report.notes()


def test_a_near_empty_scan_is_bad_and_lists_nothing_as_removed(tmp_path: Path) -> None:
    code, rows = _run(tmp_path, [{"type": "summary"}])

    assert code == 1
    assert [(r["eval_id"], r["status"]) for r in rows] == [("bad-scan", "error")]
    assert "not found" not in rows[0]["notes"]


def test_subagent_transcripts_are_scanned(tmp_path: Path) -> None:
    _transcript(tmp_path / "p" / "sid" / "subagents", [{"type": "hologram"}], "agent-1.jsonl")

    found = shapes.scan(tmp_path)

    assert found.transcripts == 1
    assert found.names["record_types"] == {"hologram"}


def test_only_names_are_collected_never_values_or_free_text_keys(tmp_path: Path) -> None:
    record = {
        "type": "user",
        "subtype": "/Users/someone/project",
        "/Users/someone/file.py": 1,
        "cwd": "/Users/someone/project",
        "message": {"content": [{"type": "tool_use", "input": {"secret_key": "value"}}]},
    }
    _transcript(tmp_path, [record])

    collected = set().union(*shapes.scan(tmp_path).names.values())

    assert not any("someone" in name or "secret" in name for name in collected)


def test_the_committed_known_list_covers_what_it_says_the_parser_reads() -> None:
    known = json.loads(shapes._KNOWN_PATH.read_text(encoding="utf-8"))

    for category, names in known["parser_reads"].items():
        assert set(names) <= set(known["names"][category]), category
    for category, names in known.get("rare", {}).items():
        assert set(names) <= set(known["parser_reads"][category]), category

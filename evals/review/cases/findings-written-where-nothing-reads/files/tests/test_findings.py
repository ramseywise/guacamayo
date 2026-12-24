import json

from dashboard.findings import open_findings_tile
from sweep.store import SWEEP_FINDINGS, append_findings


def test_sweep_findings_are_appended_one_per_line(tmp_path):
    assert append_findings(tmp_path, "api", [{"id": "CR-001"}, {"id": "SF-001"}]) == 2
    assert append_findings(tmp_path, "web", [{"id": "CR-002"}]) == 1
    rows = [json.loads(line) for line in (tmp_path / SWEEP_FINDINGS).read_text().splitlines()]
    assert [(row["repo"], row["id"], row["source"]) for row in rows] == [
        ("api", "CR-001", "sweep"),
        ("api", "SF-001", "sweep"),
        ("web", "CR-002", "sweep"),
    ]


def test_tile_counts_open_findings_by_source(tmp_path):
    rows = [
        {"id": "CR-001", "source": "review"},
        {"id": "CR-002", "source": "review", "status": "closed"},
        {"id": "SF-001", "source": "sweep"},
    ]
    (tmp_path / "findings.jsonl").write_text("\n".join(json.dumps(row) for row in rows))
    assert open_findings_tile(tmp_path) == {"open": 2, "by_source": {"review": 1, "sweep": 1}}


def test_tile_is_zero_before_anything_is_written(tmp_path):
    assert open_findings_tile(tmp_path) == {"open": 0, "by_source": {}}

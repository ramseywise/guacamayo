import json

from sweep import weekly
from sweep.scan import ScanResult


def run(monkeypatch, tmp_path, result, start=None):
    cursor = tmp_path / "cursors.json"
    if start:
        cursor.write_text(json.dumps({"api": start}))
    monkeypatch.setattr(weekly, "scan", lambda *args: result)
    report = weekly.sweep({"api": "/repos/api"}, {"api": "bbb"}, cursor, reviewer=None)
    return report, json.loads(cursor.read_text())


def test_a_clean_review_moves_the_cursor_to_head(monkeypatch, tmp_path):
    report, cursors = run(monkeypatch, tmp_path, ScanResult(), start="aaa")
    assert report["api"] == {"findings": [], "errors": []}
    assert cursors == {"api": "bbb"}


def test_a_review_with_findings_leaves_the_cursor_where_it_was(monkeypatch, tmp_path):
    found = ScanResult(findings=[{"id": "CR-001"}])
    report, cursors = run(monkeypatch, tmp_path, found, start="aaa")
    assert report["api"]["findings"] == [{"id": "CR-001"}]
    assert cursors == {"api": "aaa"}


def test_a_failed_review_leaves_the_cursor_where_it_was(monkeypatch, tmp_path):
    failed = ScanResult(errors=["review of 3 files timed out"])
    report, cursors = run(monkeypatch, tmp_path, failed, start="aaa")
    assert report["api"]["errors"] == ["review of 3 files timed out"]
    assert cursors == {"api": "aaa"}

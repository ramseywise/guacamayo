import pytest

from findings.attribute import attribute
from findings.models import Finding, Severity
from findings.rank import rank, severity_counts
from findings.registry import REGISTRY, Registry, Reviewer
from findings.report import render
from findings.validate import ValidationError, parse, validate_all


def raw(**overrides):
    base = {
        "id": "CR-001",
        "file": "src/app.py",
        "start_line": 10,
        "title": "Off by one",
        "category": "logic",
        "severity": "important",
    }
    return {**base, **overrides}


def finding(**overrides):
    base = {
        "id": "CR-001",
        "file": "src/app.py",
        "start_line": 10,
        "end_line": 10,
        "title": "Off by one",
        "category": "logic",
        "severity": Severity.IMPORTANT,
    }
    return Finding(**{**base, **overrides})


def test_parse_accepts_a_complete_finding():
    parsed = parse(raw(end_line=12), REGISTRY)
    assert (parsed.id, parsed.start_line, parsed.end_line) == ("CR-001", 10, 12)
    assert parsed.severity is Severity.IMPORTANT


def test_end_line_defaults_to_start_line():
    assert parse(raw(), REGISTRY).end_line == 10


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "cr-1"},
        {"severity": "urgent"},
        {"start_line": 0},
        {"start_line": True},
        {"end_line": 5},
        {"title": "  "},
        {"reviewer": "nobody"},
    ],
)
def test_parse_rejects_malformed_findings(bad):
    with pytest.raises(ValidationError):
        parse(raw(**bad), REGISTRY)


def test_parse_rejects_a_missing_field():
    incomplete = raw()
    del incomplete["category"]
    with pytest.raises(ValidationError, match="category"):
        parse(incomplete, REGISTRY)


def test_claimed_reviewer_must_own_the_prefix():
    assert parse(raw(reviewer="correctness"), REGISTRY).id == "CR-001"
    with pytest.raises(ValidationError, match="does not belong"):
        parse(raw(reviewer="testing"), REGISTRY)


def test_validate_all_separates_valid_from_rejected():
    valid, rejected = validate_all([raw(), raw(id="bad")], REGISTRY)
    assert [f.id for f in valid] == ["CR-001"]
    assert [r.raw_id for r in rejected] == ["bad"]


def test_attribute_credits_the_registered_reviewer():
    assert attribute(finding(id="TE-004"), REGISTRY).reporter == "testing"


def test_registry_rejects_duplicate_prefixes():
    with pytest.raises(ValueError):
        Registry([Reviewer("a", "AA"), Reviewer("b", "AA")])


def test_rank_orders_by_severity_then_location():
    items = [
        finding(id="CR-003", severity=Severity.NIT),
        finding(id="CR-002", severity=Severity.BLOCKER, file="b.py"),
        finding(id="CR-001", severity=Severity.BLOCKER, file="a.py"),
    ]
    assert [f.id for f in rank(items)] == ["CR-001", "CR-002", "CR-003"]


def test_severity_counts_include_empty_levels():
    counts = severity_counts([finding(), finding(id="CR-002")])
    assert counts[Severity.IMPORTANT] == 2
    assert counts[Severity.BLOCKER] == 0


def test_render_lists_every_registered_reviewer():
    text = render([attribute(finding(), REGISTRY)], REGISTRY, [])
    assert "- correctness: 1" in text
    assert "- performance: 0" in text
    assert "Rejected: 0" in text

import json
from pathlib import Path

import pytest

from board.client import ClientError, GhClient
from board.registry import parse_registry

REGISTRY = """
[[repos]]
name = "acme/api"
path = "clones/api"
visibility = "public"

[[repos]]
name = "acme/vault"
path = "/srv/vault"
visibility = "private"
"""


def test_parse_registry_resolves_relative_paths():
    repos = parse_registry(REGISTRY, base=Path("/work"))
    assert [r.name for r in repos] == ["acme/api", "acme/vault"]
    assert repos[0].path == Path("/work/clones/api")
    assert repos[1].path == Path("/srv/vault")
    assert [r.is_private for r in repos] == [False, True]


@pytest.mark.parametrize(
    "entry",
    [
        'name = "acme/api"\npath = "a"\nvisibility = "secret"',
        'name = "api"\npath = "a"\nvisibility = "public"',
        'name = "acme/api"\nvisibility = "public"',
    ],
)
def test_parse_registry_rejects_bad_entries(entry):
    with pytest.raises(ValueError):
        parse_registry(f"[[repos]]\n{entry}\n", base=Path("/work"))


def test_parse_registry_rejects_duplicates():
    entry = '[[repos]]\nname = "acme/api"\npath = "a"\nvisibility = "public"\n'
    with pytest.raises(ValueError, match="twice"):
        parse_registry(entry * 2, base=Path("/work"))


def fake(payload):
    return lambda args: json.dumps(payload)


def test_list_issues_normalises_state_and_labels():
    rows = [{"number": 3, "title": "t", "state": "OPEN", "labels": [{"name": "in-progress"}]}]
    [issue] = GhClient(fake(rows)).list_issues("acme/api")
    assert (issue.number, issue.state, issue.labels) == (3, "open", ("in-progress",))


def test_list_pull_requests_keeps_merged_at_only_when_merged():
    rows = [
        {"number": 1, "state": "MERGED", "mergedAt": "2026-01-02T00:00:00Z",
         "closingIssuesReferences": [{"number": 3}]},
        {"number": 2, "state": "CLOSED", "mergedAt": None, "closingIssuesReferences": []},
    ]
    merged, unmerged = GhClient(fake(rows)).list_pull_requests("acme/api")
    assert (merged.state, merged.merged_at, merged.closes) == ("closed", "2026-01-02T00:00:00Z", (3,))
    assert (unmerged.state, unmerged.merged_at) == ("closed", None)


def test_client_rejects_malformed_output():
    with pytest.raises(ClientError):
        GhClient(lambda args: "not json").list_issues("acme/api")
    with pytest.raises(ClientError):
        GhClient(fake([{"title": "no number"}])).list_issues("acme/api")


def test_client_rejects_possibly_truncated_list():
    rows = [{"number": n, "title": "t", "state": "OPEN"} for n in range(500)]
    with pytest.raises(ClientError, match="truncated"):
        GhClient(fake(rows)).list_issues("acme/api")

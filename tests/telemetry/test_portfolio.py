"""The loop per governed repo, issue proposals and the needs-attention list (#187 phase 4).

Repo names here are invented: a real private repo's findings never belong in a test.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from telemetry import loop_status, portfolio
from telemetry.repos import Repo

TODAY = date(2026, 12, 24)


def _repo(tmp_path: Path, name: str, visibility: str = "public", review: bool = True) -> Repo:
    path = tmp_path / "clones" / name
    (path / ".git").mkdir(parents=True)
    return Repo(name=name, role="product", visibility=visibility, path=path, review=review)


def _finding(repo: str, key: str, impact: str = "blocker", first_seen: str = "2026-12-01") -> dict:
    return {
        "repo": repo,
        "fingerprint": key,
        "title": f"title of {key}",
        "file": "src/a.py",
        "line": 3,
        "category": "correctness",
        "merge_impact": impact,
        "first_seen": first_seen,
        "last_seen": "2026-12-21",
        "status": "open",
    }


def _sweeps(root: Path, dates: list[str], findings: list[dict]) -> Path:
    sweeps = root / "sweeps"
    sweeps.mkdir(parents=True, exist_ok=True)
    for day in dates:
        (sweeps / f"{day}.md").write_text("# sweep\n")
        (sweeps / f"{day}.state.json").write_text("{}")
    ledger = {"cursors": {}, "findings": {f"{f['repo']}:{f['fingerprint']}": f for f in findings}}
    (sweeps / "findings.json").write_text(json.dumps(ledger))
    return sweeps


def _session(day: str, repos: dict[str, int] | None, project: str = "/w/alpha") -> dict[str, Any]:
    return {"date": day, "project": project, "session_repos": json.dumps(repos) if repos else None}


def test_sessions_are_counted_per_repo_inside_the_window() -> None:
    rows = [
        _session("2026-12-24", {"alpha": 3, "beta": 1}),
        _session("2026-12-18", {"alpha": 1}),
        _session("2026-12-17", {"alpha": 9}),  # 7 days back: outside
        _session("2026-12-23", None, project="/w/beta"),  # no breakdown: its project folder
    ]

    assert portfolio.sessions_per_repo(rows, TODAY) == {"alpha": 2, "beta": 2}


def test_a_repo_row_counts_its_own_open_findings_blockers_and_experiments(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "alpha"), _repo(tmp_path, "beta"))
    findings = [
        _finding("alpha", "a1"),
        _finding("alpha", "a2", impact="important"),
        _finding("beta", "b1", impact="nit"),
    ]
    experiments = ["hook in alpha ratio:x above 50", "alpha-two is another repo", "beta and alpha"]

    rows = portfolio.repo_rows(
        repos, [_session("2026-12-24", {"alpha": 1})], findings, experiments, TODAY
    )

    alpha, beta = rows
    assert (alpha["sessions_7d"], alpha["open_findings"], alpha["open_blockers"]) == (1, 2, 1)
    assert alpha["open_experiments"] == 2  # "alpha-two" is not alpha
    assert (beta["sessions_7d"], beta["open_findings"], beta["open_blockers"]) == (0, 1, 0)
    assert beta["open_experiments"] == 1


def test_resolved_and_acknowledged_findings_are_not_open(tmp_path: Path) -> None:
    done = _finding("alpha", "a1") | {"status": "resolved"}
    seen = _finding("alpha", "a2") | {"status": "acknowledged"}
    sweeps = _sweeps(tmp_path, ["2026-12-21"], [done, seen, _finding("alpha", "a3")])

    assert [f["key"] for f in portfolio.open_findings(sweeps)] == ["alpha:a3"]


def test_a_missing_or_broken_findings_ledger_reads_as_no_findings(tmp_path: Path) -> None:
    assert portfolio.open_findings(tmp_path / "absent") == []
    (tmp_path / "findings.json").write_text("{not json")
    assert portfolio.open_findings(tmp_path) == []


def test_a_blocker_is_proposed_only_after_more_than_two_sweeps(tmp_path: Path) -> None:
    dates = ["2026-12-07", "2026-12-14", "2026-12-21"]
    findings = [
        {**_finding("alpha", "old", first_seen="2026-12-07"), "key": "alpha:old"},
        {**_finding("alpha", "newer", first_seen="2026-12-14"), "key": "alpha:newer"},
        {**_finding("beta", "minor", "important", "2026-12-07"), "key": "beta:minor"},
    ]

    proposals = portfolio.issue_proposals(findings, dates, [])

    assert [(p["key"], p["sweeps_open"]) for p in proposals] == [("alpha:old", 3)]
    assert proposals[0]["repo"] == "alpha"
    assert proposals[0]["title"] == "title of old"


def test_a_proposal_a_person_decided_is_not_proposed_again() -> None:
    dates = ["2026-12-07", "2026-12-14", "2026-12-21"]
    finding = {**_finding("alpha", "old", first_seen="2026-12-07"), "key": "alpha:old"}

    def decision(outcome: str) -> list[dict]:
        return [
            {
                "action": portfolio.PROPOSAL_ACTION,
                "target": {"key": "alpha:old"},
                "outcome": outcome,
            }
        ]

    assert portfolio.issue_proposals([finding], dates, decision("rejected")) == []
    assert portfolio.issue_proposals([finding], dates, decision("accepted")) == []
    assert len(portfolio.issue_proposals([finding], dates, decision("deferred"))) == 1


def _status(tmp_path: Path, **extra: Any) -> dict[str, Any]:
    sounding = tmp_path / ".sounding"
    sounding.mkdir(exist_ok=True)
    return loop_status.collect(sounding, now=datetime(2026, 12, 24, 12, tzinfo=UTC), **extra)


def test_loop_status_carries_one_row_per_governed_repo(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "alpha"), _repo(tmp_path, "secret", visibility="private"))
    _sweeps(tmp_path / ".sounding", ["2026-12-21"], [_finding("secret", "s1")])

    status = _status(tmp_path, repos=repos)

    assert [r["repo"] for r in status["portfolio"]["repos"]] == ["alpha", "secret"]
    assert status["portfolio"]["last_sweep"] == "2026-12-21"
    assert status["portfolio"]["sweep_stale"] is False
    assert "secret: 1 open sweep blocker" in status["attention"]


def test_attention_names_what_is_waiting_and_what_stopped(tmp_path: Path) -> None:
    sounding = tmp_path / ".sounding"
    (sounding / "insights").mkdir(parents=True)
    (sounding / "telemetry").mkdir()
    (sounding / "insights" / "2026-12-24-retro-auto.md").write_text("### F1: a\n\n### F2: b\n")
    rows = [
        {
            "action": "judge_retro_proposal",
            "outcome": "acted",
            "target": {
                "report": "2026-12-24-retro-auto.md",
                "finding": "F1",
                "label": "evidence-ok",
            },
        },
        {
            "ts": "2026-12-24T08:00:00Z",
            "action": "spawn_insights",
            "outcome": "failed",
            "reason": "claude CLI not found",
        },
    ]
    (sounding / "telemetry" / "actions.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n")
    (sounding / "tooling-ledger.md").write_text(
        "| Date | Change | Area | Metric | Status |\n|---|---|---|---|---|\n"
        "| 2026-08-11 | Old row | hooks | `count-drop:x below 1` | hypothesis; due 2026-09-10 |\n"
        "| 2026-12-24 | New row | hooks | `count-drop:y below 1` | hypothesis; due 2027-01-03 |\n"
    )
    missing = Repo("gone", "product", "public", tmp_path / "nowhere", True)

    attention = _status(tmp_path, repos=(missing,))["attention"]

    assert "insights: last unattended run failed (claude CLI not found)" in attention
    assert "2 retro proposals undecided (evidence ok: F1; not judged: F2)" in attention
    assert "ledger row past due (2026-09-10): Old row" in attention
    assert not any("New row" in line for line in attention)
    assert "portfolio sweep is late (last: never)" in attention
    assert "not cloned: gone" in attention


def test_nothing_waiting_is_an_empty_list() -> None:
    status = {
        "stages": {"insights": {"overdue": False, "last_spawn": {"outcome": "acted"}}},
        "proposals": {"undecided": 0},
        "ledger": {"overdue": []},
        "portfolio": {"repos": [], "issue_proposals": [], "sweep_stale": False},
    }
    assert portfolio.attention(status) == []


def _page_status() -> dict[str, Any]:
    def row(name: str, visibility: str) -> dict[str, Any]:
        return {
            "repo": name,
            "visibility": visibility,
            "cloned": True,
            "reviewed": True,
            "sessions_7d": 4,
            "open_findings": 17,
            "open_blockers": 3,
            "open_experiments": 1,
        }

    return {
        "collected_at": "2026-12-24T12:00:00+00:00",
        "attention": ["retro: overdue since 2026-12-20", "secret: 3 open sweep blockers"],
        "portfolio": {
            "repos": [row("alpha", "public"), row("secret", "private")],
            "last_sweep": "2026-12-21",
            "sweeps": 2,
        },
    }


def test_the_strip_shows_public_lines_and_only_counts_private_ones() -> None:
    out = portfolio.render_attention_strip(_page_status())

    assert "retro: overdue since 2026-12-20" in out
    assert "secret" not in out
    assert "1 more item on a private repo" in out
    assert "2 items" in out


def test_the_strip_says_so_when_nothing_is_waiting() -> None:
    out = portfolio.render_attention_strip({"attention": [], "collected_at": "2026-12-24T12:00"})
    assert "Nothing is waiting." in out
    assert portfolio.render_attention_strip(None) == ""


def test_the_repo_table_withholds_a_private_repos_findings() -> None:
    out = portfolio.render_portfolio_card(_page_status())

    assert "<td>alpha</td><td>4</td><td>17</td><td>3</td><td>1</td>" in out
    assert "<td>private repo</td><td>4</td><td>private</td><td>private</td><td>1</td>" in out
    assert "secret" not in out
    assert "2 repos" in out
    assert portfolio.render_portfolio_card(None) == ""


def test_the_loop_health_region_wraps_the_stage_cards_with_the_strip_and_the_table(
    tmp_path: Path,
) -> None:
    from telemetry.dashboard import registry

    store, sounding = tmp_path / "sessions.db", tmp_path / ".sounding"
    (sounding / "telemetry").mkdir(parents=True)
    cards = registry.render_pipeline_health_region(store, sounding_root=sounding)

    # No status file: the stage cards alone, as before.
    assert registry._loop_health_top(store, sounding) == cards

    (sounding / "telemetry" / loop_status.STATUS_FILENAME).write_text(json.dumps(_page_status()))
    out = registry._loop_health_top(store, sounding)

    assert (
        out.index("retro: overdue since 2026-12-20")
        < out.index(cards)
        < out.index("<td>alpha</td>")
    )

    # A file that is not JSON is the same as no file.
    (sounding / "telemetry" / loop_status.STATUS_FILENAME).write_text("{not json")
    assert registry._loop_health_top(store, sounding) == cards


def test_the_judge_card_says_when_the_count_is_too_small_and_lists_each_miss() -> None:
    judged = {
        "compared": 5,
        "agreed": 4,
        "disagreed": ["r.md F2: judge needs-feedback, person accepted"],
        "minimum": 20,
        "enough": False,
    }

    out = portfolio.render_judge_card({"judge": judged})

    assert "4 of 5 judge labels matched the decision" in out
    assert "Too few to read" in out
    assert "r.md F2: judge needs-feedback, person accepted" in out


def test_the_judge_card_splits_the_matches_by_decision() -> None:
    judged = {
        "compared": 20,
        "agreed": 16,
        "disagreed": [],
        "by_decision": {
            "accepted": {"compared": 16, "agreed": 16},
            "rejected": {"compared": 4, "agreed": 0},
        },
        "constant": 16,
        "minimum": 20,
        "enough": True,
    }

    out = portfolio.render_judge_card({"judge": judged})

    assert "By decision: 16 of 16 accepted, 0 of 4 rejected." in out
    assert "the same label would match 16 of 20" in out


def test_the_judge_card_reads_plainly_once_there_are_enough_decisions() -> None:
    judged = {"compared": 20, "agreed": 18, "disagreed": [], "minimum": 20, "enough": True}

    out = portfolio.render_judge_card({"judge": judged})

    assert "18 of 20" in out
    assert "Too few" not in out
    assert "By decision" not in out  # a status file from before the counts were kept
    assert portfolio.render_judge_card(None) == ""
    assert portfolio.render_judge_card({}) == ""

"""The Overview activity, skill-stage and retro-loop regions, and the By repo card (#184)."""

from __future__ import annotations

import json
from pathlib import Path

from telemetry.catalogue import (
    AGENT,
    NO_STAGE,
    SKILL,
    Entry,
    discover,
    family_of,
    is_guardrail_skill,
    stage_of,
)
from telemetry.dashboard.registry import REGIONS, SCOPED_REGIONS
from telemetry.dashboard.scope import SCOPE_TAILS, Column, render_by_repo_card
from telemetry.dashboard.series import (
    GROUP_NO_EDITS,
    GROUP_TOOLING,
    GROUP_WORK,
    session_group,
    session_groups,
)
from telemetry.dashboard.tabs.activity import (
    MIN_RUNS,
    render_activity_region,
    render_retro_loop_region,
    render_skill_stages_region,
)
from telemetry.factstore import upsert
from telemetry.gitstore import upsert_prs
from telemetry.repos import Repo, public_labels

TODAY = "2026-09-03"


def _repo(root: Path, name: str, visibility: str = "public") -> Repo:
    path = root / name
    (path / ".git").mkdir(parents=True, exist_ok=True)
    return Repo(name=name, role="platform", visibility=visibility, path=path, review=True)


def _session(session_id: str, date: str = "2026-09-01", **overrides: object) -> dict:
    row: dict = {
        "session_id": session_id,
        "date": date,
        "project": "/Users/x/elsewhere",
        "era": "jsonl",
        "regime": "telemetry-v1",
        "source_path": f"/tmp/{session_id}",
        "input_tokens": 500,
        "output_tokens": 200,
        "cache_read_tokens": 300,
        "cache_write_tokens": 40,
        "cost_units": 100.0,
        "compacted": False,
        "is_meta": False,
    }
    row.update(overrides)
    return row


def _in(repo: str) -> str:
    return json.dumps({repo: 5})


def _store(tmp_path: Path, rows: list[dict]) -> Path:
    store = tmp_path / "facts.db"
    upsert(rows, store)
    return store


def _status() -> dict:
    return {
        "stages": {
            "capture": {"last": "2026-09-03T08:00:00Z"},
            "insights": {
                "last": "2026-09-02",
                "next_due": "2026-09-04",
                "overdue": False,
                "last_spawn": {"ts": "2026-09-02T09:00:00Z", "outcome": "acted"},
            },
            "feedback": {"last": None, "overdue": True, "next_due": "2026-09-03"},
            "retro": {"last_report_date": "2026-08-30", "next_due": "2026-09-06"},
        },
        "proposals": {"report": "2026-08-30-retro-auto.md", "findings": 4, "decided": 3},
        "attention": ["a: 1 open sweep blocker", "hidden: 3 open sweep blockers"],
        "portfolio": {
            "repos": [
                {
                    "repo": "a",
                    "visibility": "public",
                    "cloned": True,
                    "reviewed": True,
                    "sessions_7d": 2,
                    "open_findings": 6,
                    "open_blockers": 1,
                    "open_experiments": 0,
                },
                {
                    "repo": "hidden",
                    "visibility": "private",
                    "cloned": True,
                    "reviewed": True,
                    "sessions_7d": 3,
                    "open_findings": 41,
                    "open_blockers": 3,
                    "open_experiments": 0,
                },
            ]
        },
    }


# --- labels and names --------------------------------------------------------


def test_a_private_repo_is_labelled_and_never_named() -> None:
    assert public_labels([("a", "public"), ("x", "private")]) == {"a": "a", "x": "private repo"}
    assert public_labels([("x", "private"), ("y", "private")]) == {
        "x": "private repo 1",
        "y": "private repo 2",
    }


def test_stage_and_family_come_from_the_name() -> None:
    assert stage_of("workflow-scope") == "Scope"
    assert stage_of("workflow-research") == "Scope"
    assert stage_of("proto-design") == "Plan"
    assert stage_of("workflow-refine") == "Plan"
    assert stage_of("proto-harden") == "Build"
    assert stage_of("workflow-execute") == "Build"
    assert stage_of("workflow-review") == "Review"
    assert stage_of("meta-wake") == NO_STAGE
    assert family_of("workflow-review") == "workflow"
    assert family_of("fog") == "fog"


def test_frontmatter_overrides_the_name_rule(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "a")
    folder = repo.path / ".claude" / "skills" / "fog"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: fog\nstage: Review\nfamily: review\n---\n")

    assert discover((repo,)) == (Entry("fog", SKILL, "a", False, "Review", "review"),)


def test_guardrail_skills_include_the_prototype_family_and_the_build_orchestrator() -> None:
    assert is_guardrail_skill("workflow-build")
    assert is_guardrail_skill("proto-harden")
    assert is_guardrail_skill("workflow-review")
    assert not is_guardrail_skill("meta-wake")


def test_sessions_fall_in_one_of_three_groups() -> None:
    work = _session("w")
    idle = _session("i", is_meta=True, tool_counts=json.dumps({"Read": 4}))
    config = _session("c", is_meta=True, tool_counts=json.dumps({"Edit": 2}))

    assert session_group(work) == GROUP_WORK
    assert session_group(idle) == GROUP_NO_EDITS
    assert session_group(config) == GROUP_TOOLING
    assert session_groups([work, idle, config]) == {
        GROUP_WORK: 1,
        GROUP_NO_EDITS: 1,
        GROUP_TOOLING: 1,
    }


# --- By repo card ------------------------------------------------------------


def test_by_repo_rows_add_up_and_a_private_repo_shows_its_count_only(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "a"), _repo(tmp_path, "hidden", "private"), _repo(tmp_path, "idle"))
    rows = [
        _session("s1", session_repos=_in("a"), cost_units=10.0),
        _session("s2", session_repos=_in("a"), cost_units=20.0),
        _session("s3", session_repos=_in("hidden"), cost_units=777.0),
        _session("s4", cost_units=5.0),
    ]
    cost = Column("Cost", lambda mine: f"{sum(r['cost_units'] for r in mine):.0f}")

    out = render_by_repo_card(rows, (cost,), "note", repos)

    assert "<tr><td>a</td><td>2</td><td>30</td></tr>" in out
    assert "<td>private repo</td><td>1</td>" in out
    assert "<td>Other (no registered repo)</td><td>1</td><td>782</td>" in out, "private folded in"
    assert "The figures in the Other row include the private repo sessions" in out
    assert "<td>All repos</td><td>4</td><td>812</td>" in out
    assert "hidden" not in out
    assert "777" not in out
    assert "No sessions in this window: idle." in out
    assert out.index("<td>private repo") < out.index("Other (no registered repo)")

    alone = render_by_repo_card(rows[:3], (cost,), "note", repos)
    assert "<td>All repos</td><td>3</td><td" in alone
    assert "withheld" in alone, "no Other row to fold into, so the total would give it away"
    assert "807" not in alone


# --- Overview: activity ------------------------------------------------------


def test_the_activity_region_names_the_busiest_repo_skill_and_problem(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "a"), _repo(tmp_path, "hidden", "private"))
    entries = (Entry("plan", SKILL, "a", False), Entry("secret-skill", SKILL, "hidden", True))
    store = _store(
        tmp_path,
        [
            _session("s1", session_repos=_in("a"), skill_costs=json.dumps({"plan": 1.0})),
            _session("s2", session_repos=_in("a"), skill_costs=json.dumps({"secret-skill": 9.0})),
            _session("s3", session_repos=_in("hidden"), cost_units=987654.0),
            _session("s4", skill_costs=json.dumps({"secret-skill": 9.0})),
            _session("m1", is_meta=True, skill_costs=json.dumps({"meta-wake": 1.0})),
        ],
    )
    upsert_prs(
        [
            {"repo": "a", "number": 1, "state": "OPEN"},
            {"repo": "a", "number": 2, "state": "MERGED"},
            {"repo": "hidden", "number": 3, "state": "OPEN"},
            {"repo": "unregistered-elsewhere", "number": 4, "state": "OPEN"},
        ],
        store,
    )
    actions = [
        {"action": "spawn_retro", "outcome": "failed", "ts": "2026-09-01T09:00:00Z"},
        {"action": "spawn_retro", "outcome": "failed", "ts": "2026-01-01T09:00:00Z"},
    ]

    out = render_activity_region(store, _status(), actions, TODAY, repos, entries)

    assert "busiest repo <b>a</b> (2 work sessions; 1 more ran outside" in out
    assert "Most-used skill <code>plan</code> (1 runs)" in out
    assert "First on the attention list: a: 1 open sweep blocker (2 items in all" in out
    assert "<td>6 open, 1 blocking</td>" in out
    for leak in ("hidden", "secret-skill", "unregistered-elsewhere", "987", "41 open"):
        assert leak not in out, leak
    assert "<td>private repo</td><td>1</td>" in out
    assert "Background automation" in out
    assert (
        "<td>Retro</td><td>scheduled</td><td>not yet by the scheduler</td><td>2026-08-30</td>"
        in out
    )
    assert '<td style="color:var(--bad)">1</td>' in out, "one retro failure in the last 30 days"
    assert "(overdue)" in out
    assert "<code>/meta-wake</code></td><td>in a session</td><td>2026-09-01 (1 runs" in out


def test_the_activity_region_says_when_the_loop_status_is_missing(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "a"),)
    store = _store(tmp_path, [_session("s1", session_repos=_in("a"))])

    out = render_activity_region(store, None, [], TODAY, repos, ())

    assert "loop-status.json is missing, so nothing is known" in out
    assert "no sweep record" in out


# --- Overview: skills by stage ----------------------------------------------


def test_a_stage_row_with_few_runs_shows_its_count_only(tmp_path: Path) -> None:
    entries = (
        Entry("workflow-review", SKILL, "a", False),
        Entry("workflow-plan", SKILL, "a", False),
        Entry("fog", SKILL, "a", False, "Review", "review"),
    )
    rows = [
        _session(
            f"r{n}",
            skill_costs=json.dumps({"workflow-review": 2.0, "elsewhere-skill": 1.0}),
            tool_error_count=2,
            user_interruptions=1,
        )
        for n in range(MIN_RUNS)
    ]
    rows += [_session("p1", skill_costs=json.dumps({"workflow-plan": 1.0, "fog": 1.0}))]

    out = render_skill_stages_region(_store(tmp_path, rows), entries)
    panel = out.split('class="win-panel" data-win="all" style="display:none">')[1]

    assert "<td>Review</td><td>workflow</td>" in panel
    assert f"<td>{MIN_RUNS}</td><td>" in panel
    assert f"<td>{MIN_RUNS}</td><td>2.0</td><td>1.00</td></tr>" in panel
    assert panel.count("not enough runs to compare") == 2
    assert "<td>Review</td><td>review</td>" in panel, "frontmatter stage and family win"
    assert f"{MIN_RUNS} runs of skills no public registered repo defines are left out" in panel
    assert "elsewhere-skill" not in out
    assert "1 skills declare a stage" in out
    assert panel.index("<td>Plan</td>") < panel.index("<td>Review</td>")


def test_the_stage_region_says_so_when_there_are_no_sessions(tmp_path: Path) -> None:
    assert "No session data yet." in render_skill_stages_region(_store(tmp_path, []), ())


def test_agents_are_listed_by_stage_and_an_undefined_one_is_only_counted(tmp_path: Path) -> None:
    entries = (
        Entry("review", AGENT, "a", False, "Review"),
        Entry("research-scout", AGENT, "a", False, "Scope"),
        Entry("secret-agent", AGENT, "b", True, "Build"),
    )
    spawns = [{"type": "review"}, {"type": "review"}, {"type": "research-scout"}]
    spawns += [{"type": "secret-agent"}, {"type": "Explore"}]
    rows = [
        _session(
            "s1",
            agent_spawns=json.dumps(spawns),
            subagent_costs=json.dumps({"by_agent": {"review": {"cost": 3.0}}}),
        )
    ]

    out = render_skill_stages_region(_store(tmp_path, rows), entries)
    panel = out.split('class="win-panel" data-win="all" style="display:none">')[1]

    assert "<td>Review</td><td><code>review</code></td><td>2</td>" in panel
    assert (
        "<td>Scope</td><td><code>research-scout</code></td><td>1</td><td>not attributed</td>"
        in panel
    )
    assert panel.index("research-scout") < panel.index("<code>review</code>")
    assert "2 starts of agents no public registered repo defines" in panel
    assert "secret-agent" not in out and "Explore" not in out


# --- Retro tab ---------------------------------------------------------------


def test_the_retro_loop_region_counts_the_last_decision_per_finding(tmp_path: Path) -> None:
    def decided(finding: str, outcome: str, report: str = "2026-08-30-retro-auto.md") -> dict:
        return {
            "action": "retro_proposal",
            "target": {"report": report, "finding": finding},
            "outcome": outcome,
            "reason": "free text that must not reach the page",
        }

    actions = [
        decided("F1", "deferred"),
        decided("F1", "accepted"),
        decided("F2", "rejected"),
        decided("F1", "accepted", "2026-08-23-retro-auto.md"),
        {"action": "judge_retro_proposal", "target": {"label": "evidence-ok"}, "outcome": "acted"},
        {"action": "graduate_ledger_row", "outcome": "acted"},
    ]

    out = render_retro_loop_region(_status(), actions, None)

    assert "No dated retro round in the ledger log." in out
    assert "Newest report 2026-08-30-retro-auto.md: 4 findings, 3 decided" in out
    assert "Next unattended retro is due 2026-09-06." in out
    assert "<td>2026-08-30-retro-auto.md</td><td>2</td><td>1</td><td>1</td><td>0</td>" in out
    assert "<td>2026-08-23-retro-auto.md</td><td>1</td><td>1</td><td>0</td><td>0</td>" in out
    assert "1 evidence-ok" in out
    assert "free text" not in out
    assert "No decision on a retro proposal" in render_retro_loop_region(None, [], None)


# --- wiring ------------------------------------------------------------------


def test_every_tab_opens_with_a_scope_line() -> None:
    assert tuple(SCOPE_TAILS) == SCOPED_REGIONS
    assert set(SCOPED_REGIONS) <= set(REGIONS)
    assert len(SCOPED_REGIONS) == 7, "one first region per tab"

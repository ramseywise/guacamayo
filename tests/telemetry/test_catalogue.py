"""The catalogue: skills, agents and sessions attributed to the repos in repos.toml."""

from __future__ import annotations

import json
from pathlib import Path

from telemetry.catalogue import (
    AGENT,
    OTHER,
    SKILL,
    Entry,
    agent_usage,
    build,
    discover,
    missing_clones,
    primary_repo,
    sessions_by_repo,
    skill_runs,
    skill_usage,
)
from telemetry.dashboard.scope import render_scope_line
from telemetry.dashboard.tabs.context_health import render_skill_economics_card
from telemetry.factstore import upsert
from telemetry.repos import Repo


def _repo(root: Path, name: str, visibility: str = "public", clone: bool = True) -> Repo:
    path = root / name
    if clone:
        (path / ".git").mkdir(parents=True)
    return Repo(name=name, role="platform", visibility=visibility, path=path, review=True)


def _skill(repo: Repo, name: str) -> Path:
    folder = repo.path / ".claude" / "skills" / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: x\n---\n")
    return folder


def _agent(repo: Repo, name: str) -> None:
    folder = repo.path / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text("---\nname: x\n---\n")


def _session(session_id: str, date: str = "2026-07-16", **overrides: object) -> dict:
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
        "cost_units": 1234.5,
        "compacted": False,
        "is_meta": False,
    }
    row.update(overrides)
    return row


# --- discovery ---------------------------------------------------------------


def test_discover_reads_skills_and_agents_from_each_clone(tmp_path: Path) -> None:
    a, b = _repo(tmp_path, "a"), _repo(tmp_path, "b")
    _skill(a, "plan")
    _agent(b, "scout")

    assert discover((a, b)) == (
        Entry("plan", SKILL, "a", False),
        Entry("scout", AGENT, "b", False),
    )


def test_a_symlinked_skill_belongs_to_the_repo_its_real_path_is_in(tmp_path: Path) -> None:
    a, b = _repo(tmp_path, "a"), _repo(tmp_path, "b")
    real = _skill(a, "fog")
    (b.path / ".claude" / "skills").mkdir(parents=True)
    (b.path / ".claude" / "skills" / "fog").symlink_to(real, target_is_directory=True)

    assert discover((a, b)) == (Entry("fog", SKILL, "a", False),)


def test_a_folder_without_skill_md_is_not_a_skill(tmp_path: Path) -> None:
    a = _repo(tmp_path, "a")
    (a.path / ".claude" / "skills" / "notes").mkdir(parents=True)

    assert discover((a,)) == ()


def test_a_missing_clone_is_named_not_skipped(tmp_path: Path) -> None:
    a, gone = _repo(tmp_path, "a"), _repo(tmp_path, "gone", clone=False)

    assert discover((a, gone)) == ()
    assert missing_clones((a, gone)) == ["gone"]


# --- sessions per repo ---------------------------------------------------------


def test_primary_repo_is_the_repo_with_the_most_records() -> None:
    row = {"session_repos": json.dumps({"a": 3, "b": 40}), "project": "/x/a"}

    assert primary_repo(row, {"a", "b"}) == "b"


def test_a_session_mostly_outside_the_registry_is_other() -> None:
    row = {"session_repos": json.dumps({"a": 3, "scratch": 40})}

    assert primary_repo(row, {"a"}) == OTHER


def test_a_session_with_no_breakdown_falls_back_to_its_launch_folder() -> None:
    assert primary_repo({"session_repos": "{}", "project": "/x/a"}, {"a"}) == "a"
    assert primary_repo({"session_repos": None, "project": "a"}, {"a"}) == "a"
    assert primary_repo({"session_repos": "not json", "project": "/x/y"}, {"a"}) == OTHER
    assert primary_repo({}, {"a"}) == OTHER


def test_per_repo_counts_plus_other_equal_the_total(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "a"), _repo(tmp_path, "b"))
    rows = [
        {"date": "2026-07-01", "session_repos": json.dumps({"a": 1, "b": 1})},
        {"date": "2026-07-02", "session_repos": json.dumps({"b": 9})},
        {"date": "2026-07-03", "project": "/x/elsewhere"},
        {"date": "2026-07-04", "session_repos": json.dumps({"scratch": 2, "a": 1})},
        {"date": "2026-07-05", "project": "/x/a"},
    ]

    counts = sessions_by_repo(rows, repos)

    assert counts == {"a": 2, "b": 1, OTHER: 2}
    assert sum(counts.values()) == len(rows)
    assert sessions_by_repo(rows, repos, since="2026-07-04") == {"a": 1, "b": 0, OTHER: 1}


# --- usage -------------------------------------------------------------------


def test_skill_usage_folds_aliases_and_keeps_the_last_run() -> None:
    rows = [
        {"date": "2026-07-01", "skill_costs": json.dumps({"wake": 10.0})},
        {"date": "2026-07-09", "skill_costs": json.dumps({"meta-wake": 5.0, "plan": 1.0})},
        {"date": "2026-07-03", "skill_costs": "not json"},
        {"date": "2026-07-04", "skill_costs": None},
    ]

    used = skill_usage(rows, aliases={"wake": "meta-wake"})

    assert (used["meta-wake"].runs, used["meta-wake"].cost, used["meta-wake"].last) == (
        2,
        15.0,
        "2026-07-09",
    )
    assert skill_usage(rows, since="2026-07-05")["plan"].runs == 1
    assert "wake" not in used


def test_skill_usage_counts_every_run_where_the_store_recorded_them() -> None:
    rows = [
        # Runs recorded: three review runs the model started, none with cost attributed.
        {
            "date": "2026-12-01",
            "skill_costs": "{}",
            "skill_runs": json.dumps({"proto-review": {"user": 0, "model": 3}}),
        },
        # A typed run carries cost; a built-in command has cost and no counted run.
        {
            "date": "2026-12-02",
            "skill_costs": json.dumps({"proto-review": 4.0, "model": 1.0}),
            "skill_runs": json.dumps({"proto-review": {"user": 1, "model": 1}}),
        },
        # The transcript was read and no skill ran.
        {"date": "2026-12-03", "skill_costs": "{}", "skill_runs": "{}"},
        # Runs unknown: fall back to one run per name with cost.
        {
            "date": "2026-10-01",
            "skill_costs": json.dumps({"proto-review": 2.0}),
            "skill_runs": None,
        },
    ]

    used = skill_usage(rows)

    assert (used["proto-review"].runs, used["proto-review"].cost) == (6, 6.0)
    assert (used["model"].runs, used["model"].cost) == (1, 1.0)
    assert skill_runs(rows[0]) == {"proto-review": 3}
    assert skill_runs(rows[2]) == {}
    assert skill_runs({"skill_costs": json.dumps({"plan": 1.0})}) == {"plan": 1}
    assert skill_runs({"skill_runs": "not json", "skill_costs": None}) == {}


def test_agent_usage_counts_spawns_and_takes_cost_from_child_rows_in_any_order() -> None:
    child = {
        "date": "2026-07-02",
        "subagent_costs": json.dumps({"by_agent": {"scout": {"cost": 7}}}),
    }
    parent = {
        "date": "2026-07-02",
        "agent_spawns": json.dumps([{"type": "scout"}, {"type": "scout"}]),
    }

    for rows in ([child, parent], [parent, child]):
        used = agent_usage(rows)
        assert (used["scout"].runs, used["scout"].cost, used["scout"].last) == (
            2,
            7.0,
            "2026-07-02",
        )


# --- the joined catalogue --------------------------------------------------------


def test_build_separates_public_private_and_unrecognised() -> None:
    entries = (
        Entry("plan", SKILL, "a", False),
        Entry("idle", SKILL, "a", False),
        Entry("secret", SKILL, "p", True),
        Entry("scout", AGENT, "a", False),
    )
    rows = [
        {
            "date": "2026-12-01",
            "skill_costs": json.dumps({"plan": 10.0, "secret": 4.0, "model": 6.0}),
        },
        {"date": "2026-08-01", "skill_costs": json.dumps({"idle": 2.0})},
    ]
    ever = skill_usage(rows)

    cat = build(SKILL, entries, skill_usage(rows, since="2026-11-01"), ever, "2026-12-10")

    by_name = {r.name: r for r in cat.rows}
    assert set(by_name) == {"plan", "idle"}, "private and agent names are not skill rows"
    assert by_name["plan"].usage.cost == 10.0
    assert not by_name["plan"].idle
    assert by_name["idle"].usage is None, "no run in the window"
    assert by_name["idle"].idle, "last ran more than 60 days before today"
    assert cat.private_defined == 1
    assert cat.private_usage.cost == 4.0
    assert set(cat.unrecognised) == {"model"}
    assert cat.total_cost == 20.0


def test_a_name_defined_in_two_repos_is_one_row_naming_both() -> None:
    entries = (Entry("review", AGENT, "a", False), Entry("review", AGENT, "b", False))

    cat = build(AGENT, entries, {}, {}, "2026-12-10")

    assert [(r.name, r.repos) for r in cat.rows] == [("review", ("a", "b"))]
    assert cat.rows[0].idle, "never run counts as idle"


# --- what reaches the page -------------------------------------------------------


def _store(tmp_path: Path, rows: list[dict]) -> Path:
    store = tmp_path / "facts.db"
    upsert(rows, store)
    return store


def test_the_card_lists_public_names_and_only_counts_the_rest(tmp_path: Path) -> None:
    entries = (
        Entry("plan", SKILL, "a", False),
        Entry("unused", SKILL, "a", False),
        Entry("secret-skill", SKILL, "p", True),
        Entry("scout", AGENT, "a", False),
        Entry("scout", AGENT, "b", False),
    )
    store = _store(
        tmp_path,
        [
            _session(
                "s1",
                skill_costs=json.dumps({"plan": 100.0, "secret-skill": 5.0, "client-thing": 9.0}),
                agent_spawns=json.dumps([{"type": "scout"}, {"type": "client-agent"}]),
            )
        ],
    )

    page = render_skill_economics_card(store, entries=entries)

    assert "<code>plan</code>" in page
    assert "<code>scout</code>" in page
    assert "a, b" in page, "a copied agent names both repos"
    assert "Private repos (1 defined)" in page
    assert "Unrecognised (1 names)" in page
    assert "secret-skill" not in page, "a private repo's skill name never reaches the page"
    assert "client-thing" not in page, "an unregistered name never reaches the page"
    assert "client-agent" not in page
    assert "No runs in 60 days: 1 of 2 skills defined" in page
    assert "Defined in more than one repo: 1" in page


def test_the_card_names_a_repo_that_is_not_cloned(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "a"), _repo(tmp_path, "gone", clone=False))
    store = _store(tmp_path, [_session("s1", skill_costs=json.dumps({"plan": 1.0}))])

    assert "Not cloned, so not counted: gone." in render_skill_economics_card(store, repos=repos)


def test_the_scope_line_counts_every_work_session_once(tmp_path: Path) -> None:
    repos = (_repo(tmp_path, "a"), _repo(tmp_path, "p", visibility="private"))
    store = _store(
        tmp_path,
        [
            _session("s1", "2026-07-01", session_repos=json.dumps({"a": 5})),
            _session("s2", "2026-09-01", session_repos=json.dumps({"p": 5})),
            _session("s3", "2026-09-02"),
            _session(
                "m1",
                "2026-09-02",
                is_meta=True,
                session_repos=json.dumps({"a": 5}),
                skill_runs=json.dumps({"proto-review": {"user": 0, "model": 1}}),
            ),
        ],
    )

    line = render_scope_line(store, repos)

    assert "3 work sessions from 2026-07-01 to 2026-09-02 across 2 registered repos" in line
    assert "2 in the last 30 days" in line
    assert (
        "1 with no edits (1 of them ran a skill, 1 a scope, plan, build or review skill), "
        "0 with config-only edits"
    ) in line
    assert "a 1 (0)" in line
    assert "private repo 1 (1)" in line
    assert "Other (no registered repo) 1 (1)" in line


def test_the_scope_line_is_empty_for_an_empty_store(tmp_path: Path) -> None:
    assert render_scope_line(_store(tmp_path, []), ()) == ""


def test_the_portfolio_region_lists_every_registered_repo_by_role(tmp_path: Path) -> None:
    from telemetry.dashboard.scope import render_portfolio_repos_region

    repos = (
        _repo(tmp_path, "a"),
        Repo("shop", "product", "private", tmp_path / "shop", True),
    )
    store = _store(
        tmp_path,
        [
            _session("s1", session_repos=json.dumps({"a": 5})),
            _session("s2"),
        ],
    )

    out = render_portfolio_repos_region(store, repos)

    assert "<b>a</b> &mdash; public &middot; 1 sessions, 1 in the last 30 days" in out
    assert "<b>private repo</b> &mdash; private, not cloned &middot; 0 sessions" in out
    assert "shop" not in out
    assert out.index("Platform") < out.index("Product")
    assert "1 more work sessions (1 in the last 30 days) ran outside these repos" in out


def test_the_decision_log_shows_the_newest_fifty_and_counts_them_all() -> None:
    from telemetry.dashboard.tabs.loop_health import DECISION_LOG_ROWS, render_decision_log_region

    records = [
        {
            "ts": f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}Z",
            "action": f"act-{i:03d}",
            "plane": "work",
            "outcome": "accepted",
        }
        for i in range(DECISION_LOG_ROWS + 20)
    ]

    out = render_decision_log_region(records)

    assert out.count("<tr><td>") == DECISION_LOG_ROWS
    assert "act-069" in out, "the newest decision is listed"
    assert "act-019" not in out, "the oldest twenty are not"
    assert "The table shows the newest 50 of 70" in out
    assert "<b>70</b>" in out, "the plane count covers every decision"
    assert "newest" not in render_decision_log_region(records[:3])

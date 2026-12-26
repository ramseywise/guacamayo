"""Behaviour tests for the dashboard regions, panels and cards no other test ran.

Written before `dashboard.py` is split into a package (cleanup-refactor Phase 2 ->
Phase 3): a move that changes what one of these renders has to fail here. Each test
builds a small real store or file and asserts on what the region says about it —
the counts, the fences, the empty states — not on markup.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from telemetry import dashboard
from telemetry.dashboard import (
    JULY_BOUNDARY,
    Experiment,
    GraduationRate,
    Point,
    _context_health_panel,
    _cost_efficiency_panel,
    _dual_chart_svg,
    _grad_rate_text,
    _render_eval_results,
    _render_loop,
    _repo_totals_card,
    _routing_gap_card,
    _session_health_panel,
    _session_health_viz,
    _short_model,
    _windowed_region,
    build_failure_kinds,
    parse_eval_results,
    parse_findings,
    render_context_health_kpi_region,
    render_cost_efficiency_region,
    render_eval_results_region,
    render_experiments_card,
    render_failure_kinds_card,
    render_failure_kinds_region,
    render_friction_regroup_card,
    render_hook_activity_card,
    render_input_tokens_card,
    render_insights_tab_region,
    render_loop_closure_card,
    render_loop_region,
    render_proposal_sightings_card,
    render_retro_region,
    render_session_health_region,
    render_skill_economics_card,
    render_token_grid_region,
    render_tool_trends_card,
)
from telemetry.dashboard.inject import inject_regions
from telemetry.dashboard.registry import REGIONS, RegionInputs, build_renderers
from telemetry.dashboard.tabs import cost_efficiency, loop_health
from telemetry.factstore import ALL_COLUMNS, upsert
from telemetry.gitstore import upsert_commits, upsert_prs
from telemetry.loop import PlanDoc

# --- fixtures ----------------------------------------------------------------


def _session(session_id: str, date: str, **overrides: object) -> dict[str, Any]:
    """A fact row carrying every store column; unnamed columns are null."""
    unknown = set(overrides) - set(ALL_COLUMNS)
    assert not unknown, f"not store columns: {sorted(unknown)}"
    row: dict[str, Any] = {
        "session_id": session_id,
        "date": date,
        "project": "/Users/x/workspace",
        "era": "jsonl",
        "regime": "telemetry-v1",
        "source_path": "test",
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_units": 0.0,
        "compacted": False,
        "is_meta": False,
    }
    row.update(overrides)
    return {col: row.get(col) for col in ALL_COLUMNS}


def _git_row(repo: str, date: str, commits: int, bot: int = 0, **kw: int) -> dict[str, Any]:
    return {
        "repo": repo,
        "date": date,
        "commits": commits,
        "commits_bot": bot,
        "commits_claude_trailer": 0,
        "insertions": kw.get("insertions", 0),
        "deletions": kw.get("deletions", 0),
        "files_changed": 0,
    }


def _pr(repo: str, number: int, created: str, *, merged: int = 0, is_bot: int = 0) -> dict:
    return {
        "repo": repo,
        "number": number,
        "state": "MERGED" if merged else "OPEN",
        "created_date": created,
        "closed_date": created if merged else None,
        "merged": merged,
        "additions": 1,
        "deletions": 1,
        "is_bot": is_bot,
        "title": "t",
        "body": "",
        "head_ref": "b",
    }


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "facts.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture(autouse=True)
def _no_private_repos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep these tests off the real repos.toml."""
    monkeypatch.setattr(loop_health, "_private_repos", lambda: frozenset())
    monkeypatch.setattr(cost_efficiency, "_private_repos", lambda: frozenset())


def _points(values: list[float], start_day: int = 1, month: str = "2026-08") -> list[Point]:
    return [
        Point(date=f"{month}-{start_day + i:02d}", value=v, regime="", n=1)
        for i, v in enumerate(values)
    ]


# --- graduation text ----------------------------------------------------------


def test_grad_rate_text_says_so_when_nothing_is_resolved() -> None:
    assert _grad_rate_text(GraduationRate(open_count=7)) == "no resolved experiments yet"


def test_grad_rate_text_states_the_resolved_denominator() -> None:
    """Open rows are not in the denominator: 3 of 4 resolved, whatever is still open."""
    grad = GraduationRate(confirmed=3, failed=1, open_count=40)
    assert _grad_rate_text(grad) == "75% graduation rate (3/4 resolved)"


# --- JSONL readers ------------------------------------------------------------


@pytest.mark.parametrize("reader", [parse_findings, parse_eval_results])
def test_jsonl_reader_returns_nothing_for_a_missing_file(reader, tmp_path: Path) -> None:
    assert reader(tmp_path / "absent.jsonl") == []


@pytest.mark.parametrize("reader", [parse_findings, parse_eval_results])
def test_jsonl_reader_skips_blank_and_malformed_lines(reader, tmp_path: Path) -> None:
    """One bad write must not cost the rows around it."""
    path = tmp_path / "rows.jsonl"
    path.write_text('{"id": 1}\n\n{not json\n  {"id": 2}  \n', encoding="utf-8")
    assert reader(path) == [{"id": 1}, {"id": 2}]


# --- marker regions -----------------------------------------------------------


def _page(tmp_path: Path, name: str) -> Path:
    page = tmp_path / "dashboard.html"
    page.write_text(
        f"<main>\n    <!-- {name}:START generated -->\n    OLD BODY\n"
        f"    <!-- {name}:END -->\n</main>\n",
        encoding="utf-8",
    )
    return page


def _inputs(tmp_path: Path, store: Path) -> RegionInputs:
    return RegionInputs(
        store=store,
        page=tmp_path / "dashboard.html",
        repo_root=tmp_path,
        ledger=tmp_path / "tooling-ledger.md",
        ledger_log=None,
        actions_log=tmp_path / "telemetry" / "actions.jsonl",
        hook_log=tmp_path / "events.jsonl",
        hook_pass_log=tmp_path / "passes.jsonl",
        plans_root=tmp_path,
        today="2026-12-23",
    )


@pytest.mark.parametrize(
    ("region", "render"),
    [
        ("INPUT-TOKENS", render_input_tokens_card),
        ("SKILL-ECONOMICS", render_skill_economics_card),
        ("TOOL-TRENDS", render_tool_trends_card),
        ("FRICTION-REGROUP", render_friction_regroup_card),
    ],
)
def test_store_card_regions_write_their_own_card_between_their_own_markers(
    tmp_path: Path, store: Path, region: str, render
) -> None:
    """The registry is the only way a card reaches the page."""
    upsert([_session("s1", "2026-08-01", output_tokens=10, cost_units=5.0)], store)
    page = _page(tmp_path, region)
    inject_regions(page, {region: REGIONS[region](_inputs(tmp_path, store))})
    text = page.read_text(encoding="utf-8")
    assert "OLD BODY" not in text
    assert render(store) in text
    assert text.startswith("<main>") and text.rstrip().endswith("</main>")


def test_hook_activity_is_a_live_registry_region(tmp_path: Path, store: Path) -> None:
    """It used to be written only by the --dashboard path, which no job ran."""
    inputs = _inputs(tmp_path, store)
    live = build_renderers(inputs)
    assert live["HOOK-ACTIVITY"]() == render_hook_activity_card(
        inputs.hook_log, inputs.hook_pass_log
    )
    page = _page(tmp_path, "HOOK-ACTIVITY")
    inject_regions(page, {"HOOK-ACTIVITY": live["HOOK-ACTIVITY"]()})
    assert "Hook activity" in page.read_text(encoding="utf-8")


def test_a_region_without_its_markers_leaves_the_page_alone(tmp_path: Path) -> None:
    page = _page(tmp_path, "X")
    before = page.read_text(encoding="utf-8")
    inject_regions(page, {"Y": "NEW"})
    assert page.read_text(encoding="utf-8") == before


# --- tool failures by kind ----------------------------------------------------


def _failure_store(store: Path) -> Path:
    upsert(
        [
            _session(
                "a",
                "2026-08-01",
                tool_errors=json.dumps({"command_failed": 3, "permission_denied": 1}),
                tool_counts=json.dumps({"Bash": 150, "Read": 50}),
            ),
            _session(
                "b",
                "2026-08-02",
                tool_errors=json.dumps({"command_failed": 1}),
                tool_counts=json.dumps({"Bash": 200}),
            ),
            # None of these may count: note era, meta session, unparseable, no errors.
            _session("old", "2026-06-01", tool_errors=json.dumps({"command_failed": 99})),
            _session(
                "meta", "2026-08-03", is_meta=True, tool_errors=json.dumps({"command_failed": 99})
            ),
            _session("bad", "2026-08-03", tool_errors="{not json"),
            _session("clean", "2026-08-03", tool_counts=json.dumps({"Bash": 1000})),
        ],
        store,
    )
    return store


def test_failure_kinds_tally_is_july_forward_work_sessions_only(store: Path) -> None:
    kinds, total, calls, scored = build_failure_kinds(_failure_store(store))
    assert kinds == {"command_failed": 4, "permission_denied": 1}
    assert total == 5
    assert calls == 400, "calls come only from the sessions whose errors were counted"
    assert scored == 2


def test_failure_kinds_card_normalises_per_100_calls_and_groups_by_implication(
    store: Path,
) -> None:
    card = render_failure_kinds_card(_failure_store(store))
    assert f"5 failures across 2 sessions since {JULY_BOUNDARY}" in card
    assert "<strong>1.25 per 100 calls</strong>" in card
    code_side = card[card.index("Code-side") : card.index("Harness-side")]
    assert "command failed" in code_side
    assert "80% of failures" in code_side
    assert "permission denied" not in code_side
    assert render_failure_kinds_region(store) == card


def test_failure_kinds_card_says_when_there_is_no_error_data(store: Path) -> None:
    upsert([_session("clean", "2026-08-03")], store)
    assert "No tool-error data yet" in render_failure_kinds_card(store)


# --- experiments card ---------------------------------------------------------


def test_experiments_card_empty_state() -> None:
    assert "No experiments tracked" in render_experiments_card([])
    assert "No experiments tracked" in render_experiments_card(None)


def test_experiments_card_counts_verdicts_and_keeps_open_rows_out_of_the_rate() -> None:
    exps = [
        Experiment("one", "absence: a", "**VERIFIED**", "2026-08-01"),
        Experiment("two", "count-drop: b", "failed", "2026-08-02"),
        Experiment("three", "presence: c", "hypothesis", "2026-08-03"),
    ]
    card = render_experiments_card(exps)
    assert "1 confirmed, 1 failed, 0 inconclusive" in card
    assert "50% graduation rate (1/2 resolved)" in card
    assert "1 still open" in card
    assert "Showing top 10" not in card


def test_experiments_card_caps_at_ten_and_says_how_many_there_are() -> None:
    exps = [Experiment(f"exp-{i:02d}", "m", "hypothesis", "2026-08-01") for i in range(12)]
    card = render_experiments_card(exps)
    assert "Showing top 10 of 12" in card
    assert card.count("<tr><td") == 10


def test_experiments_card_escapes_ledger_text() -> None:
    card = render_experiments_card([Experiment("<b>x</b>", "m", "hypothesis", "2026-08-01")])
    assert "<b>x</b>" not in card
    assert "&lt;b&gt;x&lt;/b&gt;" in card


def test_experiments_card_reads_the_ledger_when_given_only_a_path(tmp_path: Path) -> None:
    ledger = tmp_path / "tooling-ledger.md"
    ledger.write_text(
        "| Date | Change | Area | Metric | Status |\n"
        "|------|--------|------|--------|--------|\n"
        "| 2026-08-01 | guard the write | hooks | absence: x | verified |\n",
        encoding="utf-8",
    )
    card = render_experiments_card(None, ledger_path=ledger)
    assert "guard the write" in card
    assert "1 confirmed" in card


# --- loop closure -------------------------------------------------------------

_LEDGER_LOG = """# Tooling ledger log

## R1 — 2026-08-01

| Date | Change | Area | Verdict | Evidence |
|------|--------|------|---------|----------|
| 2026-08-01 | a | hooks | **Verified** | e |
| 2026-08-01 | b | hooks | confirmed present | e |
| 2026-08-01 | c | skills | failed | e |
| 2026-08-01 | d | skills | superseded by e | e |
| 2026-08-01 | e | skills | unclear | e |

## R2 — 2026-08-08

| Date | Change | Area | Verdict | Evidence |
|------|--------|------|---------|----------|
| 2026-08-08 | f | hooks | verified/failed mix | e |
"""


def test_loop_closure_is_silent_without_an_archive(tmp_path: Path) -> None:
    assert render_loop_closure_card(tmp_path / "absent.md") == ""
    empty = tmp_path / "empty.md"
    empty.write_text("# Tooling ledger log\n\nNothing graduated yet.\n", encoding="utf-8")
    assert render_loop_closure_card(empty) == ""


def test_loop_closure_counts_graduations_and_rates_only_the_called_ones(tmp_path: Path) -> None:
    log_path = tmp_path / "tooling-ledger-log.md"
    log_path.write_text(_LEDGER_LOG, encoding="utf-8")
    card = render_loop_closure_card(log_path)

    def stat(label: str) -> str:
        head = card[: card.index(f'<span class="label">{label}</span>')]
        return head[head.rindex(">", 0, head.rindex("</span>")) + 1 : head.rindex("</span>")]

    assert stat("graduated") == "6"
    assert stat("verified") == "2"
    assert stat("failed") == "1"
    assert stat("hit rate (of called)") == "67%", "superseded, unclear and rollup are not called"
    assert stat("retro rounds") == "2"
    assert stat("per round") == "3.0"


def test_loop_closure_counts_made_worse_as_a_failure_and_a_gone_lever_as_neither(
    tmp_path: Path,
) -> None:
    """#180: the archive can say a change made things worse, and that counts against it."""
    log_path = tmp_path / "tooling-ledger-log.md"
    rows = (
        "| 2026-12-30 | g | cost | made-worse | e |\n"
        "| 2026-12-30 | h | cost | failed-lever-gone | e |\n"
    )
    log_path.write_text(_LEDGER_LOG + rows, encoding="utf-8")
    card = render_loop_closure_card(log_path)

    def stat(label: str) -> str:
        head = card[: card.index(f'<span class="label">{label}</span>')]
        return head[head.rindex(">", 0, head.rindex("</span>")) + 1 : head.rindex("</span>")]

    assert stat("made worse") == "1"
    assert stat("failed") == "1", "a row closed because its lever went is not a failed change"
    assert stat("hit rate (of called)") == "50%"


def test_loop_closure_renders_when_the_archive_has_rows_but_no_round_headers(
    tmp_path: Path,
) -> None:
    """Graduated rows with no `## R<n>` header are still graduations."""
    log_path = tmp_path / "tooling-ledger-log.md"
    log_path.write_text(
        "| Date | Change | Area | Verdict | Evidence |\n"
        "|------|--------|------|---------|----------|\n"
        "| 2026-08-01 | a | hooks | verified | e |\n",
        encoding="utf-8",
    )
    card = render_loop_closure_card(log_path)
    assert '<span class="value">1</span><span class="label">graduated</span>' in card


# --- proposal sightings -------------------------------------------------------


def test_proposal_sightings_card_is_silent_without_sightings(tmp_path: Path) -> None:
    assert render_proposal_sightings_card(tmp_path / "absent.jsonl") == ""


def test_proposal_sightings_card_counts_distinct_days_per_proposal(tmp_path: Path) -> None:
    path = tmp_path / "sightings.jsonl"
    rows = [
        {"proposal_id": "aaaaaaaa1111", "date": f"2026-08-0{d}", "action": "triage"}
        for d in (1, 2, 3, 4)
    ]
    rows.append({"proposal_id": "aaaaaaaa1111", "date": "2026-08-04", "action": "triage"})
    rows.append({"proposal_id": "bbbbbbbb2222", "date": "2026-08-04", "action": "fix_label"})
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    card = render_proposal_sightings_card(path)
    assert '<span class="value">2</span><span class="label">unique proposals seen</span>' in card
    assert "4d (triage aaaaaaaa)" in card
    assert 'color:var(--bad)">1</span>' in card, "one proposal is past the stale threshold"


# --- skill evals --------------------------------------------------------------


def test_eval_results_empty_state() -> None:
    assert "No eval results yet" in _render_eval_results([])
    assert "No eval results yet" in render_eval_results_region(None)


def _cells(html_text: str, heading: str) -> list[list[str]]:
    """Body rows of the table under `heading`, as cell text."""
    import re

    table = html_text[html_text.index(heading) :]
    body = table[table.index("<tbody>") + 7 : table.index("</tbody>")]
    return [re.findall(r"<td[^>]*>(.*?)</td>", row) for row in body.split("</tr>") if row]


def test_eval_results_aggregate_by_repo_and_rank_skills_by_failures() -> None:
    results = [
        {"date": "2026-08-01T10:00", "repo": "librarian", "skill": "query", "status": "pass"},
        {"date": "2026-08-01T10:00", "repo": "librarian", "skill": "query", "status": "fail"},
        {"date": "2026-08-01T10:00", "repo": "galactus", "skill": "decide", "status": "pass"},
        {"date": "2026-08-01T10:00", "repo": "galactus", "skill": "decide", "status": "skip"},
        {"date": "2026-08-01T10:00", "repo": "galactus", "skill": "zeta", "status": "error"},
    ]
    card = render_eval_results_region(results)
    assert "5 cases: 2 pass, 1 fail, 1 skip" in card
    assert _cells(card, "By repo") == [["galactus", "1", "0", "1"], ["librarian", "1", "1", "0"]]
    assert [row[0] for row in _cells(card, "By skill")] == ["query", "decide", "zeta"]
    assert "Run dates: 2026-08-01." in card
    assert "requires &ge;2 distinct run dates" in card


def test_eval_results_stop_asking_for_a_second_run_once_there_is_one() -> None:
    results = [
        {"date": "2026-08-01", "repo": "r", "skill": "s", "status": "pass"},
        {"date": "2026-08-03", "repo": "r", "skill": "s", "status": "pass"},
    ]
    card = _render_eval_results(results)
    assert "Run dates (2): 2026-08-01, 2026-08-03." in card
    assert "requires" not in card


# --- workflow loop ------------------------------------------------------------


def _doc(name: str, status: str, issue: int | None, **kw: Any) -> PlanDoc:
    return PlanDoc(
        path=f"/w/guacamayo/.claude/docs/plans/{name}.md",
        repo="guacamayo",
        status=status,
        suffix=kw.get("suffix", ""),
        issue=issue,
        has_status=True,
    )


def test_loop_region_empty_state() -> None:
    assert "No plan docs or issues collected" in _render_loop([], [])
    assert "No plan docs or issues collected" in render_loop_region(None, None)


def test_loop_region_reports_coverage_and_drift_on_the_joinable_subset() -> None:
    docs = [
        _doc("done", "EXECUTED", 5),
        _doc("unjoined-a", "PLANNED", None),
        _doc("unjoined-b", "PLANNED", None),
        _doc("unjoined-c", "PLANNED", None),
    ]
    issues = [{"repo": "guacamayo", "number": 5, "state": "OPEN", "labels": "in-progress"}]
    card = render_loop_region(docs, issues)
    assert "4 plan docs, 1 carrying an issue reference (25% joinable); 1 issues collected" in card
    assert "<h4>Drift (1)</h4>" in card
    assert "<td>guacamayo</td><td>#5</td><td>EXECUTED</td>" in card
    assert "<tr><td>in-progress</td><td>1</td></tr>" in card
    assert "<tr><td>PLANNED</td><td>3</td></tr>" in card
    assert "Non-conforming Status" not in card


def test_loop_region_says_zero_drift_only_about_the_joinable_docs() -> None:
    card = _render_loop([_doc("a", "PLANNED", None)], [])
    assert "<h4>Drift (0)</h4>" in card
    assert "the rest are unreported, not clean" in card


def test_loop_region_lists_docs_the_status_hook_would_reject() -> None:
    card = _render_loop([_doc("old", "EXECUTED", None, suffix="(mostly)")], [])
    assert "<h4>Non-conforming Status (1)</h4>" in card
    assert "<td>old.md</td>" in card


# --- insights tab slices ------------------------------------------------------

_REPORT = """<html><head><style>.chart { color: red; }</style></head><body>
<section id="section-economics"><h2>Economics</h2><script>alert(1)</script></section>
<section id="section-ce"><h2>Context</h2></section>
</body></html>"""


def test_insights_tab_region_without_a_report(tmp_path: Path) -> None:
    for path in (None, tmp_path / "absent.html"):
        out = render_insights_tab_region(path, "cost")
        assert "No insights report" in out
        assert "for cost charts" in out


def test_insights_tab_region_lifts_only_its_own_section_scoped_and_scriptless(
    tmp_path: Path,
) -> None:
    report = tmp_path / "report.html"
    report.write_text(_REPORT, encoding="utf-8")
    out = render_insights_tab_region(report, "cost")
    assert "<h2>Economics</h2>" in out
    assert "<h2>Context</h2>" not in out
    assert "<script" not in out and "alert(1)" not in out
    assert f'<div class="{dashboard._INSIGHTS_SCOPE}">' in out
    assert f".{dashboard._INSIGHTS_SCOPE}" in out, "the report's CSS is scoped to the embed"


def test_insights_tab_region_says_when_the_report_lacks_the_section(tmp_path: Path) -> None:
    report = tmp_path / "report.html"
    report.write_text("<html><body><p>nothing sectioned</p></body></html>", encoding="utf-8")
    assert "carries no context section" in render_insights_tab_region(report, "context")


# --- retro --------------------------------------------------------------------


def test_retro_region_with_nothing_scored() -> None:
    out = render_retro_region()
    assert "Does the loop close?" in out
    assert "No scored experiments to trend yet." in out


def test_retro_region_trends_only_experiments_that_have_a_verdict() -> None:
    exps = [
        Experiment("scored one", "absence: a", "trending", "2026-08-01"),
        Experiment("never scored", "absence: b", "hypothesis", "2026-08-01"),
    ]
    verdicts = [{"experiment": "scored one", "verdict": "trending", "run_at": "2026-08-02"}]
    out = render_retro_region(experiments=exps, verdict_rows=verdicts)
    trends = out[out.index("Scored experiments") :]
    assert "<td>scored one</td>" in trends
    assert "never scored" not in trends
    assert "No scored experiments to trend yet." not in out


# --- model names --------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "short"),
    [
        ("claude-haiku-4-5-20251001", "haiku-4.5"),
        ("claude-opus-4-6", "opus-4.6"),
        ("claude-opus-5", "opus-5"),
        ("sonnet-5-5", "sonnet-5.5"),
        ("<synthetic>", "<synthetic>"),
    ],
)
def test_short_model(name: str, short: str) -> None:
    assert _short_model(name) == short


# --- dual chart ---------------------------------------------------------------


def test_dual_chart_says_no_data_rather_than_drawing_an_empty_axis() -> None:
    assert _dual_chart_svg([], [], "a", "b") == '<p class="empty">no data</p>'


def test_dual_chart_draws_p50_solid_p90_dashed_and_labels_the_ends() -> None:
    svg = _dual_chart_svg(_points([1, 2, 3]), _points([4, 5, 6]), "c1", "c2")
    assert svg.count("<polyline") == 2
    assert svg.count('stroke-dasharray="4,3"') == 1
    assert svg.count("<circle") == 6
    assert ">08-01</text>" in svg and ">08-03</text>" in svg
    assert "2026-08-02: 2 (n=1)" in svg, "each dot carries its date, value and sample size"


def test_dual_chart_threshold_widens_the_axis_and_is_labelled() -> None:
    svg = _dual_chart_svg(
        _points([10, 20]), [], "c1", "c2", unit="pct", threshold=95.0, threshold_label="95%"
    )
    assert 'stroke-dasharray="6,4"' in svg
    assert ">95%</text>" in svg
    assert ">100%</text>" in svg, "axis top is the threshold plus headroom, not the data max"


def test_dual_chart_switches_to_month_ticks_past_two_weeks() -> None:
    pts = _points([float(i) for i in range(10)], start_day=22, month="2026-07")[:10] + _points(
        [float(i) for i in range(6)], month="2026-08"
    )
    svg = _dual_chart_svg(pts, [], "c1", "c2")
    assert ">Jul</text>" in svg and ">Aug</text>" in svg
    assert ">07-22</text>" not in svg


# --- cost & efficiency panel --------------------------------------------------


def test_cost_panel_empty_window(store: Path) -> None:
    assert (
        _cost_efficiency_panel([], store, None)
        == '<p class="empty">No sessions in this window.</p>'
    )


def test_cost_panel_headline_and_cache_breach(store: Path) -> None:
    rows = [
        _session(
            "a",
            "2026-08-01",
            cost_units=1.5e9,
            human_turns=10,
            input_tokens=500,
            cache_read_tokens=500,
            output_tokens=2000,
        ),
        _session("b", "2026-08-01", cost_units=0.5e9, human_turns=20, output_tokens=4000),
        _session("c", "2026-08-02", cost_units=1.0e9, human_turns=30, output_tokens=1000),
    ]
    out = _cost_efficiency_panel(rows, store, None)
    assert '<div class="ikpi-value">3.00B</div>' in out
    assert '<div class="ikpi-value">3</div><div class="ikpi-sub">2 active days</div>' in out
    assert '<div class="ikpi-value">30</div><div class="ikpi-sub">60 total</div>' in out
    cache = out[out.index("Cache hit rate") : out.index("Output tokens / session")]
    assert "below threshold (95%)" in cache
    # Two days is too few for a p90-day threshold on the daily charts.
    assert ">p90 day</text>" not in out
    assert "Workspace totals" not in out, "no git rows, so no totals card"


def test_cost_panel_carries_the_repo_cards_when_git_facts_exist(store: Path) -> None:
    upsert_commits([_git_row("librarian", "2026-08-01", 12)], store)
    rows = [_session("a", "2026-08-01", cost_units=1e9, output_tokens=10)]
    upsert(rows, store)
    out = _cost_efficiency_panel(rows, store, None)
    assert "Workspace totals (all time)" in out
    assert "Repo effort &amp; outcome" in out


# --- session health panel -----------------------------------------------------


def test_session_health_panel_empty_window(store: Path) -> None:
    assert "No sessions in this window." in _session_health_panel([], store, None)


def test_session_health_headline_states_each_denominator(store: Path) -> None:
    rows = [
        _session("a", "2026-08-01", human_turns=1, user_interruptions=2, tool_error_count=4),
        _session("b", "2026-08-01", human_turns=9, bash_antipatterns=6, tool_error_count=2),
    ]
    out = _session_health_panel(rows, store, None)
    assert "10 turns over 2 sessions · 50% single-turn" in out
    assert "1.00 per session" in out  # interruptions
    assert "3.0 per session" in out  # tool failures
    assert "6.0 per session · 1 of 2 scored" in out
    assert "Antipattern counts computed over 1 of 2 sessions" in out


def test_session_health_does_not_show_zero_for_an_absent_antipattern_column(store: Path) -> None:
    out = _session_health_panel([_session("a", "2026-08-01", human_turns=3)], store, None)
    assert "column absent in this window" in out


# --- workspace totals ---------------------------------------------------------


def test_repo_totals_card_is_silent_without_git_facts(store: Path) -> None:
    assert _repo_totals_card(store, None) == ""


def _stat(card: str, label: str) -> str:
    head = card[: card.index(f'<span class="label">{label}</span>')]
    return head[head.rindex('<span class="value">') + len('<span class="value">') : -len("</span>")]


def test_repo_totals_split_bots_from_humans_and_respect_the_cutoff(store: Path) -> None:
    upsert_commits(
        [
            _git_row("librarian", "2026-08-10", 10, bot=3, insertions=1200, deletions=40),
            _git_row("galactus", "2026-08-11", 5),
            _git_row("galactus", "2026-07-01", 100, insertions=9999),
        ],
        store,
    )
    upsert_prs(
        [
            _pr("librarian", 1, "2026-08-10", merged=1),
            _pr("librarian", 2, "2026-08-11"),
            _pr("librarian", 3, "2026-08-11", merged=1, is_bot=1),
            _pr("librarian", 4, "2026-07-01", merged=1),
        ],
        store,
    )
    card = _repo_totals_card(store, "2026-08-01")
    assert "Workspace totals (since 2026-08-01)" in card
    assert _stat(card, "human commits") == "12"
    assert _stat(card, "bot commits") == "3"
    assert _stat(card, "lines added") == "+1,200"
    assert _stat(card, "lines removed") == "-40"
    assert _stat(card, "human PRs") == "2"
    assert _stat(card, "PRs merged") == "1"
    assert _stat(card, "active repos") == "2"

    assert _stat(_repo_totals_card(store, None), "human commits") == "112"


# --- session profile ----------------------------------------------------------


def _spawns(*models: str | None) -> str:
    return json.dumps(
        [{"type": "Explore", "model": m} if m else {"type": "Explore"} for m in models]
    )


def test_session_profile_buckets_context_and_flags_a_heavy_tail() -> None:
    rows = [
        _session("a", "2026-08-01", max_context=10_000, duration_min=0.5, active_min=0.5),
        _session(
            "b",
            "2026-08-01",
            max_context=120_000,
            duration_min=305.0,
            active_min=35.0,
            agent_spawns=_spawns("haiku"),
        ),
        _session(
            "c",
            "2026-08-01",
            max_context=150_000,
            agent_spawns=_spawns("haiku", "haiku", "sonnet", None),
            models=json.dumps({"claude-opus-5": 30, "claude-haiku-4-5-20251001": 10}),
        ),
        _session("d", "2026-08-01", models="{broken"),
    ]
    out = _session_health_viz(rows, len(rows))
    assert "<b>25%</b> of sessions exceed 150k" in out
    assert "Solo 50%" in out and "2\u20133 25%" in out and "4+ 25%" in out
    assert "Active time, 2 sessions" in out, "buckets read active time (#212)"
    assert "Wall clock median" in out and "over 2." in out
    assert "40 turns · 2 models" in out
    assert "opus-5" in out and "haiku-4.5" in out
    assert out.index("opus-5") < out.index("haiku-4.5"), "models rank by turns"


def test_session_profile_without_a_heavy_tail_or_model_data() -> None:
    rows = [_session(f"s{i}", "2026-08-01", max_context=10_000) for i in range(10)]
    out = _session_health_viz(rows, len(rows))
    assert "exceed 150k" not in out
    assert "No model data in this window." in out
    assert "Solo 100%" in out


# --- routing gap --------------------------------------------------------------


def test_routing_gap_empty_state() -> None:
    assert "No dispatch or subagent-spend data" in _routing_gap_card(
        [_session("a", "2026-08-01")], {}
    )


def test_routing_gap_flags_dispatches_that_name_no_model() -> None:
    rows = [_session("a", "2026-08-01", agent_spawns=_spawns("haiku", None, None, "sonnet"))]
    by_model = {
        "claude-haiku-4-5-20251001": {"cost": 1_000_000.0, "n": 1},
        "claude-opus-5": {"cost": 3_000_000.0, "n": 2},
    }
    out = _routing_gap_card(rows, by_model)
    assert "50% of dispatches name no model" in out
    assert "4 dispatches · 4.0M subagent spend" in out
    for tier in ("haiku", "sonnet", "opus"):
        assert f'<div class="hb-label">{tier}</div>' in out
    assert '<div class="hb-label">fable</div>' not in out, "a tier with neither is not a row"


def test_routing_gap_stays_quiet_when_most_dispatches_name_a_model() -> None:
    rows = [
        _session("a", "2026-08-01", agent_spawns=_spawns("haiku", "haiku", "haiku", "haiku", None))
    ]
    assert "name no model" not in _routing_gap_card(rows, {})


# --- context health panel -----------------------------------------------------


def test_context_health_panel_empty_window(store: Path) -> None:
    assert "No sessions in this window." in _context_health_panel([], store, None)


def test_context_health_measures_auto_compaction_over_compacted_sessions_only(
    store: Path,
) -> None:
    rows = [
        _session(
            "a", "2026-08-01", cost_units=100.0, compact_trigger="auto", turns_since_last_compact=40
        ),
        _session(
            "b", "2026-08-01", cost_units=100.0, compact_trigger="auto", turns_since_last_compact=60
        ),
        _session(
            "c",
            "2026-08-01",
            cost_units=100.0,
            compact_trigger="manual",
            turns_since_last_compact=20,
        ),
        _session(
            "d",
            "2026-08-01",
            cost_units=700.0,
            max_context=160_000,
            agent_spawns=json.dumps([{"type": "review"}, {"type": "review"}, {"type": "Explore"}]),
            subagent_costs=json.dumps(
                {
                    "by_agent": {"review": {"cost": 200.0, "output_tokens": 5, "n": 2}},
                    "by_model": {"claude-haiku-4-5-20251001": {"cost": 200.0, "n": 2}},
                }
            ),
        ),
    ]
    upsert(rows, store)
    out = _context_health_panel(rows, store, None)
    assert '<div class="ikpi-value">67% auto</div>' in out
    assert "2 of 3 compactions" in out
    assert "Auto-rescued" in out
    assert "p50 over 3 compacted sessions" in out
    assert '<div class="ikpi-sub">17% of usage \u00b7 1 heavy</div>' in out
    assert "70% usage in heavy sessions" in out
    assert "2 transcripts \u00b7 3 agents" in out
    assert "haiku-4.5" in out


def test_context_health_does_not_score_discipline_without_compactions(store: Path) -> None:
    rows = [_session("a", "2026-08-01", cost_units=10.0)]
    upsert(rows, store)
    out = _context_health_panel(rows, store, None)
    assert "no compactions in window" in out
    assert "% auto" not in out
    assert "Mostly proactive" not in out
    assert "No agent spawns recorded." in out
    assert "No subagent spend." in out


def test_compacted_sessions_without_a_trigger_are_named_not_called_proactive(store: Path) -> None:
    rows = [_session("a", "2026-08-01", cost_units=10.0, turns_since_last_compact=12)]
    upsert(rows, store)
    out = _context_health_panel(rows, store, None)
    assert "trigger not recorded for 1 compacted sessions" in out
    assert "Mostly proactive" not in out


def test_subagent_share_is_of_parent_and_subagent_cost_together(store: Path) -> None:
    costs = {"by_agent": {"review": {"cost": 300.0, "output_tokens": 5, "n": 1}}, "by_model": {}}
    rows = [_session("a", "2026-08-01", cost_units=100.0, subagent_costs=json.dumps(costs))]
    upsert(rows, store)
    assert "75% of usage" in _context_health_panel(rows, store, None)


# --- windowed regions ---------------------------------------------------------


@pytest.mark.parametrize(
    "region",
    [
        render_session_health_region,
        render_cost_efficiency_region,
        render_context_health_kpi_region,
        render_token_grid_region,
    ],
)
def test_store_regions_say_when_the_store_has_no_sessions(region, store: Path) -> None:
    assert region(store) == '<p class="empty">No session data yet.</p>'


def test_windowed_region_anchors_every_window_to_the_newest_observation(store: Path) -> None:
    """Windows count back from the newest data, not from today — a stale store still renders."""
    upsert(
        [
            _session("new", "2026-08-31"),
            _session("mid", "2026-08-10"),
            _session("old", "2026-05-01"),
            _session("meta", "2026-08-31", is_meta=True),
        ],
        store,
    )
    seen: dict[str | None, list[str]] = {}

    def panel(rows: list[dict[str, Any]], _store: Path, cutoff: str | None) -> str:
        seen[cutoff] = sorted(r["session_id"] for r in rows)
        return f"[{len(rows)}]"

    out = _windowed_region(store, panel)
    assert seen == {
        "2026-08-24": ["new"],
        "2026-08-01": ["mid", "new"],
        "2026-06-02": ["mid", "new"],
        None: ["mid", "new", "old"],
    }
    assert "newest observation 2026-08-31" in out
    assert 'class="win-btn active" data-win="30d"' in out
    assert out.count('style="display:none"') == 3, "only the default window is visible"
    assert '<div class="win-panel" data-win="30d">[2]</div>' in out


@pytest.mark.parametrize(
    ("region", "marker"),
    [
        (render_session_health_region, "Session Profile"),
        (render_cost_efficiency_region, "Cost per session"),
        (render_context_health_kpi_region, "Subagent Activity"),
    ],
)
def test_each_windowed_region_renders_its_own_panel_once_per_window(
    region, marker: str, store: Path
) -> None:
    upsert([_session("a", "2026-08-31", cost_units=10.0, human_turns=2, output_tokens=5)], store)
    out = region(store)
    assert out.count(marker) == len(dashboard.INSIGHTS_WINDOWS)


# --- token grid ---------------------------------------------------------------


def test_token_grid_separates_per_session_from_per_day(store: Path) -> None:
    upsert(
        [
            _session(
                "a", "2026-08-01", input_tokens=1000, cache_read_tokens=1000, output_tokens=3000
            ),
            _session("b", "2026-08-01", input_tokens=4000, output_tokens=5000),
            _session("c", "2026-08-02", input_tokens=6000, output_tokens=1000),
            _session("d", "2026-08-03", output_tokens=2000),
        ],
        store,
    )
    out = render_token_grid_region(store)

    def p50(title: str) -> str:
        panel = out[out.index(title) :]
        return panel[panel.index("<b>") + 3 : panel.index("</b>")]

    assert p50("Input tokens per session") == "4k"
    assert p50("Input tokens per day") == "6k"
    assert p50("Output tokens per session") == "3k"
    assert p50("Output tokens per day") == "2k"

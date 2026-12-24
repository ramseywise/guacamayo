"""Unit tests for LIB #75: wiring the four card renderers into region injection.

INPUT-TOKENS, SKILL-ECONOMICS, TOOL-TRENDS, and FRICTION-REGROUP are rendered
by existing `render_*_card(store)` functions in telemetry/dashboard.py
(authored for the `patch_*_card` in-place path). This issue wires those same
functions into `inject_regions()` via telemetry/__main__.py — no new
renderer code, since each already returns a self-contained HTML fragment.

Covers:
- Each renderer: non-empty output with data, graceful (non-empty) output with
  no data.
- Round-trip: each renderer's output injects cleanly into a marker pair.
- A copy of the real dashboard.html: injecting all four regions
  changes only those four regions; the hand-written HOOK-ACTIVITY card and
  all other bytes are preserved exactly.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from telemetry.catalogue import Entry
from telemetry.dashboard import (
    inject_regions,
    render_friction_regroup_card,
    render_input_tokens_card,
    render_pipeline_health_region,
    render_skill_economics_card,
    render_tool_trends_card,
)
from telemetry.factstore import upsert

JULY_DATE = "2026-07-18"
REGIME = "session-hygiene-v1"


def _row(session_id: str, date: str = JULY_DATE, regime: str = REGIME, **overrides: object) -> dict:
    """A fact row shaped like factstore.FACT_COLUMNS requires (July-era defaults)."""
    row: dict = {
        "session_id": session_id,
        "date": date,
        "project": "/Users/x/repo",
        "era": "jsonl",
        "regime": regime,
        "source_path": f"/tmp/{session_id}",
        "input_tokens": 500,
        "output_tokens": 200,
        "cache_read_tokens": 300,
        "cache_write_tokens": 40,
        "cost_units": 1234.5,
        "compacted": True,
        "is_meta": False,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# render_input_tokens_card
# ---------------------------------------------------------------------------


def test_render_input_tokens_card_with_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert([_row("j1", input_tokens=1000), _row("j2", input_tokens=3000)], store)
    result = render_input_tokens_card(store)
    assert result
    assert "Input tokens" in result
    assert "<svg" in result


def test_render_input_tokens_card_no_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert([], store)
    result = render_input_tokens_card(store)
    assert result
    assert "No data yet" in result


# ---------------------------------------------------------------------------
# render_skill_economics_card
# ---------------------------------------------------------------------------


def test_render_skill_economics_card_with_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert(
        [_row("j1", skill_costs=json.dumps({"wake": 500.0, "grow": 200.0}))],
        store,
    )
    entries = (
        Entry("meta-wake", "skill", "guacamayo", False),
        Entry("meta-grow", "skill", "guacamayo", False),
    )
    result = render_skill_economics_card(store, entries=entries)
    assert result
    assert "agent economics" in result
    assert "<code>meta-wake</code>" in result, "the pre-rename name folds into the current one"
    assert "<code>meta-grow</code>" in result


def test_render_skill_economics_card_no_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert([], store)
    result = render_skill_economics_card(store)
    assert result
    assert "No cost data" in result


# ---------------------------------------------------------------------------
# render_tool_trends_card
# ---------------------------------------------------------------------------


def test_render_tool_trends_card_with_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert(
        [_row("j1", tool_counts=json.dumps({"Bash": 10, "Read": 5}))],
        store,
    )
    result = render_tool_trends_card(store)
    assert result
    assert "Tool calls by volume" in result
    assert "Bash" in result


def test_render_tool_trends_card_no_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert([], store)
    result = render_tool_trends_card(store)
    assert result
    assert "No tool-count data" in result


# ---------------------------------------------------------------------------
# render_friction_regroup_card
# ---------------------------------------------------------------------------


def test_render_friction_regroup_card_with_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert(
        [
            _row(
                "j1",
                human_turns=5,
                user_interruptions=1,
                skill_costs='{"wake":100}',
                session_intent="execution",
                tool_counts='{"Bash":10}',
                tool_error_count=1,
                friction_label_count=0,
            ),
        ],
        store,
    )
    result = render_friction_regroup_card(store)
    assert result
    assert "Prompt-eng" in result
    assert "Loop-eng" in result
    assert "Harness-eng" in result


def test_render_friction_regroup_card_no_data(tmp_path: Path) -> None:
    store = tmp_path / "facts.db"
    upsert([], store)
    result = render_friction_regroup_card(store)
    assert result
    assert "Prompt-eng" in result
    assert "no data" in result.lower()


# ---------------------------------------------------------------------------
# Round-trip: injects cleanly into a marker pair
# ---------------------------------------------------------------------------

_BEFORE = "SENTINEL_BEFORE\n"
_AFTER = "\nSENTINEL_AFTER"


def _make_html(name: str, inner: str = "<p>old content</p>") -> str:
    return (
        f"{_BEFORE}"
        f"<!-- {name}:START (regenerated by cartographer --facts; do not hand-edit) -->\n"
        f"{inner}\n"
        f"<!-- {name}:END -->"
        f"{_AFTER}"
    )


@pytest.mark.parametrize(
    "region_name,renderer_name",
    [
        ("INPUT-TOKENS", "render_input_tokens_card"),
        ("SKILL-ECONOMICS", "render_skill_economics_card"),
        ("TOOL-TRENDS", "render_tool_trends_card"),
        ("FRICTION-REGROUP", "render_friction_regroup_card"),
    ],
)
def test_roundtrip_inject_card_renderers(
    tmp_path: Path, region_name: str, renderer_name: str
) -> None:
    """Each of the four card renderers' output injects cleanly via inject_regions."""
    import telemetry.dashboard as dashboard_mod

    store = tmp_path / "facts.db"
    upsert(
        [
            _row(
                "j1",
                input_tokens=1000,
                skill_costs=json.dumps({"wake": 500.0}),
                tool_counts=json.dumps({"Bash": 10}),
            )
        ],
        store,
    )
    renderer = getattr(dashboard_mod, renderer_name)
    fragment = renderer(store)

    p = tmp_path / "dashboard.html"
    p.write_text(_make_html(region_name), encoding="utf-8")
    inject_regions(p, {region_name: fragment})

    result = p.read_text(encoding="utf-8")
    assert fragment in result
    assert "<p>old content</p>" not in result
    assert _BEFORE in result
    assert _AFTER in result


# ---------------------------------------------------------------------------
# Real-dashboard fixture: injecting the four regions is a near-no-op and does
# not disturb HOOK-ACTIVITY or any other content.
# ---------------------------------------------------------------------------

_REAL_DASHBOARD = Path("~/workspace/guacamayo/docs/dashboard.html").expanduser()


@pytest.mark.skipif(not _REAL_DASHBOARD.exists(), reason="guacamayo dashboard.html not present")
def test_inject_four_regions_preserves_hook_activity_and_other_bytes(tmp_path: Path) -> None:
    """Injecting the four wired regions into a COPY of the real dashboard changes only
    those four regions; HOOK-ACTIVITY and everything else is preserved byte-for-byte.

    Never writes to the live guacamayo file — operates on a copy in tmp_path.
    """
    copy_path = tmp_path / "dashboard.html"
    shutil.copy(_REAL_DASHBOARD, copy_path)
    original = copy_path.read_text(encoding="utf-8")

    def _region_slice(text: str, name: str) -> tuple[int, int, str]:
        start_tag = f"<!-- {name}:START"
        end_tag = f"<!-- {name}:END -->"
        start_idx = text.index(start_tag)
        comment_end = text.index("-->", start_idx) + 3
        end_idx = text.index(end_tag, comment_end)
        return comment_end, end_idx, text[comment_end:end_idx]

    # Capture HOOK-ACTIVITY (untouched region) and full-file byte count before.
    _, _, hook_before = _region_slice(original, "HOOK-ACTIVITY")

    store = tmp_path / "facts.db"
    upsert(
        [
            _row(
                "j1",
                input_tokens=1000,
                skill_costs=json.dumps({"wake": 500.0}),
                tool_counts=json.dumps({"Bash": 10}),
                human_turns=5,
                user_interruptions=0,
                session_intent="execution",
                tool_error_count=0,
                friction_label_count=0,
            )
        ],
        store,
    )

    regions = {
        "INPUT-TOKENS": render_input_tokens_card(store),
        "SKILL-ECONOMICS": render_skill_economics_card(store),
        "TOOL-TRENDS": render_tool_trends_card(store),
        "FRICTION-REGROUP": render_friction_regroup_card(store),
    }
    inject_regions(copy_path, regions)
    result = copy_path.read_text(encoding="utf-8")

    # HOOK-ACTIVITY region body is byte-for-byte identical.
    _, _, hook_after = _region_slice(result, "HOOK-ACTIVITY")
    assert hook_after == hook_before

    # Everything before the first wired region's start and after the last
    # wired region's end that isn't itself a wired region should be
    # unaffected. Cheaper check: bytes outside all four wired regions are
    # unchanged by comparing the file with each wired region's content
    # blanked out on both sides.
    def _strip_regions(text: str, names: list[str]) -> str:
        for name in names:
            start_tag = f"<!-- {name}:START"
            end_tag = f"<!-- {name}:END -->"
            start_idx = text.index(start_tag)
            comment_end = text.index("-->", start_idx) + 3
            end_idx = text.index(end_tag, comment_end)
            text = text[:comment_end] + "\n<STRIPPED>\n" + text[end_idx:]
        return text

    wired = ["INPUT-TOKENS", "SKILL-ECONOMICS", "TOOL-TRENDS", "FRICTION-REGROUP"]
    assert _strip_regions(original, wired) == _strip_regions(result, wired)

    # Each wired region actually changed content (not a coincidental match)
    # or at minimum contains the freshly rendered fragment.
    for name, fragment in regions.items():
        _, _, injected = _region_slice(result, name)
        assert fragment.strip() == injected.strip()


# ---------------------------------------------------------------------------
# render_pipeline_health_region (GUA-138)
# ---------------------------------------------------------------------------


def test_render_pipeline_health_region_no_data(tmp_path: Path) -> None:
    """render_pipeline_health_region returns non-empty HTML even with no files present."""
    store = tmp_path / "data" / "sessions.db"
    # Do NOT create the store — tests the absent-file paths.
    result = render_pipeline_health_region(store)
    assert result
    assert "Pipeline health" in result
    assert "Capture" in result
    assert "Insights" in result
    assert "Feedback" in result
    assert "Retro" in result
    assert "Config" in result


def test_render_pipeline_health_region_with_store(tmp_path: Path) -> None:
    """render_pipeline_health_region reads sessions.db and reflects its row count."""
    store = tmp_path / "data" / "sessions.db"
    store.parent.mkdir(parents=True)
    upsert([_row("s1"), _row("s2")], store)

    result = render_pipeline_health_region(store)
    assert result
    assert "Pipeline health" in result
    # Capture cell should show recency (store just written — less than 24 h)
    assert "✓" in result
    # Should mention row count somewhere
    assert "2 rows" in result


def test_render_pipeline_health_region_with_insights_log(tmp_path: Path) -> None:
    """render_pipeline_health_region reads insights-log.md for the Insights stage."""
    store = tmp_path / "data" / "sessions.db"
    store.parent.mkdir(parents=True)

    # Fake sounding structure: store is …/data/sessions.db so root is tmp_path
    insights_dir = tmp_path / ".sounding" / "insights"
    insights_dir.mkdir(parents=True)
    (insights_dir / "insights-log.md").write_text(
        "## 2026-08-19\n\nSome insight.\n", encoding="utf-8"
    )

    result = render_pipeline_health_region(store)
    assert result
    assert "Pipeline health" in result
    assert "Insights" in result


def _utc_today() -> date:
    """UTC today, matching the renderer's clock (DTZ011: no naive date.today())."""
    return datetime.now(UTC).date()


def _write_feedback_log(tmp_path: Path, body: str) -> None:
    """Write a feedback-log.md under the fake sounding root (store is …/data/…)."""
    log_dir = tmp_path / ".sounding" / "telemetry"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "feedback-log.md").write_text(body, encoding="utf-8")


def _pipeline_store(tmp_path: Path) -> Path:
    store = tmp_path / "data" / "sessions.db"
    store.parent.mkdir(parents=True, exist_ok=True)
    return store


def _feedback_cell(fragment: str) -> str:
    """Isolate the Feedback cell so other stages' glyphs cannot satisfy an assert."""
    cells = fragment.split('<div class="ph-cell"')
    matches = [c for c in cells if ">Feedback<" in c]
    assert len(matches) == 1, "expected exactly one Feedback cell"
    return matches[0]


def test_pipeline_health_feedback_never_run_is_grey_not_red(tmp_path: Path) -> None:
    """No feedback-log.md: the gate reads as awaiting its first run, not as failing.

    This is the GUA-144 defect — the stage used to be a hardcoded literal that
    could never change, so a skipped verification gate looked healthy.
    """
    fragment = render_pipeline_health_region(_pipeline_store(tmp_path))

    cell = _feedback_cell(fragment)
    assert "never run" in cell
    assert "not yet run" in cell
    assert "var(--text-3)" in cell
    assert "✗" not in cell


def test_pipeline_health_feedback_fresh_run_is_green(tmp_path: Path) -> None:
    """A run dated today ages green through the shared ladder."""
    _write_feedback_log(tmp_path, f"# Feedback Run — {_utc_today().isoformat()}\n")

    cell = _feedback_cell(render_pipeline_health_region(_pipeline_store(tmp_path)))
    assert "✓" in cell
    assert "covers the newest insights run" in cell
    assert "never run" not in cell


def test_pipeline_health_feedback_behind_insights_is_yellow(tmp_path: Path) -> None:
    """A run from today is not green while a newer insights section is unchecked."""
    _write_feedback_log(tmp_path, f"# Feedback Run — {_utc_today().isoformat()}\n")
    insights = tmp_path / ".sounding" / "insights" / "insights-log.md"
    insights.parent.mkdir(parents=True, exist_ok=True)
    insights.write_text("## 2099-01-01\n")

    cell = _feedback_cell(render_pipeline_health_region(_pipeline_store(tmp_path)))
    assert "⚠" in cell
    assert "insights 2099-01-01 not yet checked" in cell


def test_pipeline_health_feedback_failed_spawn_is_red(tmp_path: Path) -> None:
    """A failed unattended run shows red even beside a fresh hand-written record."""
    _write_feedback_log(tmp_path, f"# Feedback Run — {_utc_today().isoformat()}\n")
    actions = tmp_path / ".sounding" / "telemetry" / "actions.jsonl"
    actions.write_text(
        '{"action": "spawn_feedback", "outcome": "failed", "reason": "claude exited 1"}\n'
    )

    cell = _feedback_cell(render_pipeline_health_region(_pipeline_store(tmp_path)))
    assert "✗" in cell
    assert "last auto-run failed: claude exited 1" in cell


def test_pipeline_health_feedback_stale_run_is_red(tmp_path: Path) -> None:
    """A run ten days back is past the 7 d threshold — red, and aged in the label."""
    stale = _utc_today() - timedelta(days=10)
    _write_feedback_log(tmp_path, f"# Feedback Run — {stale.isoformat()}\n")

    cell = _feedback_cell(render_pipeline_health_region(_pipeline_store(tmp_path)))
    assert "✗" in cell
    assert "10d ago" in cell
    assert "never run" not in cell


def test_pipeline_health_feedback_newest_header_wins(tmp_path: Path) -> None:
    """Multiple runs age from the newest, regardless of position in the file."""
    _write_feedback_log(
        tmp_path,
        f"# Feedback Run — {(_utc_today() - timedelta(days=40)).isoformat()}\n\n"
        f"# Feedback Run — {_utc_today().isoformat()}\n",
    )

    cell = _feedback_cell(render_pipeline_health_region(_pipeline_store(tmp_path)))
    assert "✓" in cell


def test_render_pipeline_health_region_roundtrip(tmp_path: Path) -> None:
    """render_pipeline_health_region output injects cleanly into a marker pair."""
    store = tmp_path / "data" / "sessions.db"
    store.parent.mkdir(parents=True)
    upsert([_row("s1")], store)

    fragment = render_pipeline_health_region(store)

    p = tmp_path / "dashboard.html"
    p.write_text(_make_html("PIPELINE-HEALTH"), encoding="utf-8")
    inject_regions(p, {"PIPELINE-HEALTH": fragment})

    result = p.read_text(encoding="utf-8")
    assert fragment in result
    assert "<p>old content</p>" not in result
    assert _BEFORE in result
    assert _AFTER in result


def test_pipeline_health_reads_sounding_root_not_store_parent(tmp_path: Path) -> None:
    """Stages read the passed sounding root, not a path derived from the store.

    Production diverges from the co-located test layout: per D1 the store lives in
    librarian while .sounding/ lives in guacamayo. Deriving the root from the store
    sent Insights and Retro at librarian, so both rendered "never" while their logs
    existed — a live loop displayed as dead.
    """
    store = tmp_path / "librarian" / "data" / "sessions.db"
    store.parent.mkdir(parents=True)
    upsert([_row("s1")], store)

    sounding = tmp_path / "guacamayo" / ".sounding"
    (sounding / "insights").mkdir(parents=True)
    (sounding / "insights" / "insights-log.md").write_text(
        f"## {_utc_today().isoformat()}\n\nSome insight.\n", encoding="utf-8"
    )
    (sounding / "tooling-ledger-log.md").write_text(
        f"## R12 — {_utc_today().isoformat()}\n\nA retro round.\n", encoding="utf-8"
    )

    fragment = render_pipeline_health_region(store, sounding_root=sounding)

    def cell(name: str) -> str:
        matches = [c for c in fragment.split('<div class="ph-cell"') if f">{name}<" in c]
        assert len(matches) == 1, f"expected exactly one {name} cell"
        return matches[0]

    assert "never" not in cell("Insights")
    assert "R12" in cell("Retro")
    assert "never" not in cell("Retro")


def _write_actions(tmp_path: Path, *rows: tuple[str, str, str]) -> None:
    path = tmp_path / ".sounding" / "telemetry" / "actions.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(
            json.dumps({"action": action, "outcome": outcome, "reason": reason}) + "\n"
            for action, outcome, reason in rows
        ),
        encoding="utf-8",
    )


def test_pipeline_health_failed_spawn_is_red_despite_fresh_output(tmp_path: Path) -> None:
    """A log written by hand today must not hide that the scheduled run is broken.

    The 2026-12-17 defect: a month of failed spawns behind a green Insights cell.
    """
    store = _pipeline_store(tmp_path)
    log = tmp_path / ".sounding" / "insights" / "insights-log.md"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"## {_utc_today().isoformat()}\n", encoding="utf-8")
    failure = ("spawn_insights", "failed", "claude CLI not found")
    assert "last auto-run failed" not in render_pipeline_health_region(store)

    # A later decline is not evidence of recovery.
    _write_actions(tmp_path, failure, ("spawn_insights", "declined", "already_ran_today"))
    assert "last auto-run failed: claude CLI not found" in render_pipeline_health_region(store)

    _write_actions(tmp_path, failure, ("spawn_insights", "acted", "stale"))
    assert "last auto-run failed" not in render_pipeline_health_region(store)

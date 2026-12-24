"""The two repo hooks, run as Claude Code runs them: JSON on stdin, no CLAUDE_TOOL_INPUT."""

from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[2] / ".claude" / "hooks"

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="the hooks need jq")


def _run(hook: Path, payload: dict, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in {"CLAUDE_TOOL_INPUT", "GUACAMAYO_SKIP_LEDGER_GATE"}
    }
    return subprocess.run(
        ["bash", str(hook)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={**clean, **env},
        check=False,
    )


@pytest.fixture
def growth(tmp_path: Path) -> Path:
    path = tmp_path / ".sounding" / "growth" / "growth.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Growth\n")
    return path


def _edit(path: Path) -> dict:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path)}}


GATE = HOOKS / "dream-ledger-gate.sh"


def test_gate_speaks_up_when_growth_is_cleared_without_a_ledger_row(growth: Path) -> None:
    (growth.parent / "growth-log.md").write_text("| 2020-01-01 | old | kept |\n")
    result = _run(GATE, _edit(growth))
    assert result.returncode == 2, result.stderr
    assert "growth-log.md has 0 rows dated" in result.stderr


def test_gate_speaks_up_when_there_is_no_ledger(growth: Path) -> None:
    assert _run(GATE, _edit(growth)).returncode == 2


def test_gate_passes_when_the_ledger_has_a_row_for_today(growth: Path) -> None:
    today = datetime.datetime.now().astimezone().date().isoformat()
    (growth.parent / "growth-log.md").write_text(f"| {today} | entry | synthesized |\n")
    assert _run(GATE, _edit(growth)).returncode == 0


def test_gate_passes_while_entries_remain(growth: Path) -> None:
    growth.write_text("# Growth\n2026-12-17 [discovered] something\n")
    assert _run(GATE, _edit(growth)).returncode == 0


def test_gate_ignores_other_files_and_honours_the_bypass(growth: Path, tmp_path: Path) -> None:
    assert _run(GATE, _edit(tmp_path / "README.md")).returncode == 0
    assert _run(GATE, _edit(growth), GUACAMAYO_SKIP_LEDGER_GATE="1").returncode == 0


def test_wake_nudge_uses_the_documented_session_start_shape() -> None:
    result = _run(HOOKS / "session-wake-nudge.sh", {"hook_event_name": "SessionStart"})
    assert result.returncode == 0
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "SessionStart"
    assert "/meta-wake" in output["additionalContext"]


def _nudge_context(repo: Path) -> str:
    result = _run(
        HOOKS / "session-wake-nudge.sh",
        {"hook_event_name": "SessionStart"},
        WAKE_NUDGE_REPO_DIR=str(repo),
    )
    assert result.returncode == 0
    return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]


def _loop_line(context: str) -> str:
    return next(line for line in context.splitlines() if line.startswith("loop:"))


@pytest.mark.skipif(shutil.which("jq") is None, reason="the nudge reads the status file with jq")
def test_wake_nudge_prints_the_loop_status_file(tmp_path: Path) -> None:
    from telemetry import loop_status

    sounding = tmp_path / ".sounding"
    (sounding / "insights").mkdir(parents=True)
    (sounding / "insights" / "insights-log.md").write_text("## 2026-12-20, run\n")
    (sounding / "insights" / "2026-12-20-retro-auto.md").write_text("### F1: a\n### F2: b\n")
    (sounding / "tooling-ledger-log.md").write_text("## R16 — 2026-12-24\n")
    loop_status.write(sounding)

    context = _nudge_context(tmp_path)
    line = _loop_line(context)
    assert "insights 2026-12-20" in line
    assert "feedback never" in line
    assert "retro R16 2026-12-24" in line
    assert "undecided retro proposals: 2" in line
    assert "compacts=" not in context


@pytest.mark.skipif(shutil.which("jq") is None, reason="the nudge reads the status file with jq")
def test_wake_nudge_names_an_overdue_stage(tmp_path: Path) -> None:
    status = tmp_path / ".sounding" / "telemetry" / "loop-status.json"
    status.parent.mkdir(parents=True)
    status.write_text(json.dumps({"stages": {"retro": {"overdue": True}}, "proposals": {}}))
    assert "OVERDUE: retro" in _loop_line(_nudge_context(tmp_path))


def test_wake_nudge_says_so_when_the_status_file_is_missing(tmp_path: Path) -> None:
    assert "status file missing" in _loop_line(_nudge_context(tmp_path))

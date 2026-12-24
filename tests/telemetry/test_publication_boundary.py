"""What crosses from local data onto the published page, proved by planted markers.

A unique marker string is written into every non-public source the pipeline could read:
transcripts, identity files, logs, ledgers. The real `telemetry --facts` pipeline then
builds a page in a sandbox (`src/tools/make_demo.py --pipeline-only`), and the page is
searched for each marker.

`telemetry.datasets` says, per source, whether the page takes text from it. These tests
hold that declaration to what the pipeline does, in both directions: a source declared
count-only or measures-only shows no marker, and a marker that does show belongs to a
source declared `Release.TEXT`.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from telemetry.datasets import DATASETS, Classification, Release, get

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "src" / "tools" / "make_demo.py"
TODAY = datetime.now(UTC)
DAY = TODAY.strftime("%Y-%m-%d")


def _marker(label: str) -> str:
    return f"zqmark-{label}-7f3a"


@dataclass(frozen=True)
class Plant:
    """One marker written into one file of one dataset."""

    dataset: str
    label: str
    path: str  # relative to the sandbox root
    content: str  # the file's text, holding the marker
    published: bool = False  # the page is expected to show this marker

    @property
    def marker(self) -> str:
        return _marker(self.label)


def _jsonl(**fields: object) -> str:
    return json.dumps(fields) + "\n"


def _text(label: str) -> str:
    return f"# Notes\n\nA private sentence. {_marker(label)}\n"


PLANTS: tuple[Plant, ...] = (
    # Sensitive: identity files. The page may take a count, never text.
    Plant("identity-seeds", "seed", ".sounding/sounding.md", _text("seed")),
    Plant("user-seed", "user", ".sounding/user.md", _text("user")),
    Plant("portfolio-seed", "portfolio", ".sounding/portfolio.md", _text("portfolio")),
    Plant("growth", "growth", ".sounding/growth/growth.md", _text("growth")),
    Plant("growth", "growthlog", ".sounding/growth/growth-log.md", _text("growthlog")),
    Plant(
        "reflections", "reflection", f".sounding/reflections/{DAY}_10-00.md", _text("reflection")
    ),
    # Private: work state.
    Plant("handover", "handover", ".sounding/notes/handover.md", _text("handover")),
    Plant(
        "insights-log",
        "insightslog",
        ".sounding/insights/insights-log.md",
        f"## {DAY}\n\n{_marker('insightslog')}\n",
    ),
    Plant(
        "insights-log",
        "insightsreport",
        ".sounding/insights/insights-report.html",
        f"<html><body><p>{_marker('insightsreport')}</p></body></html>",
    ),
    Plant(
        "plans",
        "plan",
        "workspace/orders-api/.claude/docs/plans/2026-12-01-sample.md",
        f"# Plan {_marker('plan')}\n\nStatus: PLANNED\n",
    ),
    Plant("logs", "log", "logs/telemetry.log", f"{DAY} run ok {_marker('log')}\n"),
    Plant(
        "review-findings",
        "finding",
        ".claude/docs/review-findings.jsonl",
        _jsonl(
            id="CR-900",
            source="correctness",
            date=DAY,
            repo="orders-api",
            file=f"src/{_marker('findingfile')}.py",
            title=f"Title {_marker('finding')}",
            category="correctness",
            merge_impact="blocker",
            evidence_state="confirmed",
            review_type="diff",
        ),
    ),
    Plant(
        "sweeps",
        "sweep",
        ".sounding/sweeps/review-findings.jsonl",
        _jsonl(
            id="SF-900",
            source="safety",
            date=DAY,
            repo="web-checkout",
            file="src/a.py",
            title=f"Title {_marker('sweep')}",
            category="safety",
            merge_impact="important",
            evidence_state="confirmed",
            review_type="sweep",
        ),
    ),
    Plant(
        "eval-results",
        "eval",
        ".sounding/eval-results.jsonl",
        _jsonl(
            date=f"{DAY}T10:00:00",
            repo="orders-api",
            skill="sample-skill",
            eval_id="case_1",
            status="pass",
            score=1.0,
            notes=_marker("eval"),
        ),
    ),
    Plant(
        "telemetry-state",
        "hookcontext",
        ".sounding/telemetry/.hook-log.jsonl",
        _jsonl(
            ts=f"{DAY}T10:00:00Z",
            hook="risky_git_guard",
            exit_code=2,
            repo="orders-api",
            context=f"git push --force {_marker('hookcontext')}",
        ),
    ),
    Plant(
        "telemetry-state",
        "feedback",
        ".sounding/telemetry/feedback-log.md",
        f"## {DAY}\n\nVerified by hand. {_marker('feedback')}\n",
    ),
    Plant(
        "telemetry-state",
        "decision",
        ".sounding/telemetry/actions.jsonl",
        _jsonl(
            ts=f"{DAY}T10:00:00Z",
            action="spawn_insights",
            outcome="acted",
            reason=f"reason {_marker('decision')}",
        ),
        published=True,
    ),
    Plant(
        "tooling-ledger",
        "experiment",
        ".sounding/tooling-ledger.md",
        "| Date | Change | Area | Metric | Status |\n|---|---|---|---|---|\n"
        f"| {DAY} | Change {_marker('experiment')} | cost | `ratio:agent-calls-model-set` "
        f"| hypothesis, due {DAY} |\n",
        published=True,
    ),
)

# Markers inside one made-up transcript: every place a session holds free text.
TRANSCRIPT_LABELS = ("prompt", "reply", "command", "filepath", "toolerror", "agentprompt")


def _load_demo():
    spec = importlib.util.spec_from_file_location("make_demo", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_demo"] = module
    spec.loader.exec_module(module)
    return module


def _marked_transcript(demo) -> list[dict]:
    sid = "marked-session-0001"
    cwd = f"{demo.SAMPLE_WORKSPACE}/orders-api"
    usage = {
        "input_tokens": 900,
        "output_tokens": 400,
        "cache_read_input_tokens": 30_000,
        "cache_creation_input_tokens": 2_000,
    }
    calls = (
        ("Bash", {"command": f"echo {_marker('command')}"}),
        ("Edit", {"file_path": f"{cwd}/src/{_marker('filepath')}.py"}),
        (
            "Agent",
            {
                "subagent_type": "Explore",
                "description": "look around",
                "prompt": _marker("agentprompt"),
            },
        ),
    )
    records = [demo._user(TODAY, cwd, sid, f"please fix this {_marker('prompt')}")]
    for n, (name, inputs) in enumerate(calls):
        call_id = f"toolu_marked_{n}"
        blocks = [
            {"type": "text", "text": f"Looking. {_marker('reply')}"},
            {"type": "tool_use", "id": call_id, "name": name, "input": inputs},
        ]
        records.append(demo._assistant(TODAY, cwd, sid, blocks, usage, "claude-sonnet-5-5"))
        result = {
            "type": "tool_result",
            "tool_use_id": call_id,
            "content": f"No such file or directory: {_marker('toolerror')}",
            "is_error": True,
        }
        records.append(demo._user(TODAY, cwd, sid, [result]))
    return records


@pytest.fixture(scope="module")
def page(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The page built from a sandbox holding every marker."""
    demo = _load_demo()
    out = tmp_path_factory.mktemp("boundary")
    (out / ".demo").write_text("test sandbox\n")
    demo.write_sample_sessions(out / "projects", TODAY)
    demo.write_sample_state(out, TODAY)

    transcript = out / "projects" / "-home-dev-workspace-orders-api" / "marked-session-0001.jsonl"
    transcript.write_text("\n".join(json.dumps(r) for r in _marked_transcript(demo)) + "\n")
    for plant in PLANTS:
        target = out / plant.path
        target.parent.mkdir(parents=True, exist_ok=True)
        # Append: several plants share a file with the sample rows already there.
        with target.open("a", encoding="utf-8") as fh:
            fh.write(plant.content)

    home = tmp_path_factory.mktemp("home")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out), "--pipeline-only"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "HOME": str(home)},
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    return (out / "docs" / "dashboard.html").read_text(encoding="utf-8")


def _dashboard_release(dataset: str) -> Release | None:
    for source in get("dashboard").sources:
        if source.name == dataset:
            return source.release
    return None


def test_every_non_public_dataset_in_the_repo_has_a_marker() -> None:
    planted = {p.dataset for p in PLANTS}
    expected = {
        d.name
        for d in DATASETS
        if d.in_repo
        and d.classification is not Classification.PUBLIC
        # The page is what the markers are searched for in, not a source of them.
        and d.name != "dashboard"
    }
    assert expected - planted == set(), "add a Plant for each new non-public dataset"


def test_the_sandbox_page_was_built_from_the_marked_data(page: str) -> None:
    # Guards the tests below against passing on a page the pipeline never filled.
    assert "risky_git_guard" in page
    assert "Sample data" in page


@pytest.mark.parametrize("label", TRANSCRIPT_LABELS)
def test_no_transcript_text_reaches_the_page(page: str, label: str) -> None:
    assert get("dashboard").sources, "the dashboard declares its sources"
    assert _dashboard_release("sessions-store") is Release.MEASURES
    assert _marker(label) not in page


@pytest.mark.parametrize("plant", PLANTS, ids=lambda p: f"{p.dataset}:{p.label}")
def test_marker_is_published_only_as_declared(page: str, plant: Plant) -> None:
    shown = plant.marker in page
    assert shown == plant.published, (
        f"{plant.path}: marker {'reached' if shown else 'did not reach'} the page"
    )
    if shown:
        assert _dashboard_release(plant.dataset) is Release.TEXT, (
            f"{plant.dataset} text is on the page but the registry does not declare it"
        )


def test_finding_file_paths_stay_off_the_page(page: str) -> None:
    assert _marker("findingfile") not in page


def test_a_source_declared_as_text_shows_text(page: str) -> None:
    # The other direction: a TEXT declaration nothing backs is a stale contract.
    declared = {s.name for s in get("dashboard").sources if s.release is Release.TEXT}
    shown = {p.dataset for p in PLANTS if p.published and p.marker in page}
    assert declared == shown


def test_no_sensitive_dataset_is_declared_as_text() -> None:
    for source in get("dashboard").sources:
        if get(source.name).classification is Classification.SENSITIVE:
            assert source.release is Release.COUNT, source.name

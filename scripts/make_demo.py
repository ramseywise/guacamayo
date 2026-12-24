"""Build a sample dashboard from made-up sessions: `make demo`.

Needs no API key, no librarian clone, no `gh` and nothing in `~/.claude`. It writes
made-up Claude Code transcripts for three invented repos, then runs the same
`telemetry --facts` pipeline the daily job runs, inside a sandbox folder:

    data/demo/
      projects/            made-up transcripts (the input)
      .sounding/, .claude/ made-up loop state: findings, hook events, decisions, experiments
      repos.toml           the made-up repo list; workspace/ holds their skills and agents
      sessions.db          the fact table built from them
      docs/dashboard.html  the page: open this

Nothing outside `data/demo/` is read except the page layout (`docs/dashboard.html`),
whose computed regions are emptied before the sample numbers are written in. The run
uses no git history, so the per-repo effort table stays empty.

The sessions are generated from a fixed seed, dated relative to today, so two runs on
the same day give the same page.

Exit codes: 0 = page written; 1 = the pipeline failed or a region could not be computed.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "data" / "demo"

# The transcripts say they ran here. sessions.py reads WORKSPACE_ROOT at import, so it
# is set before telemetry is imported (see run_pipeline).
SAMPLE_WORKSPACE = "/home/dev/workspace"
SAMPLE_REPOS = ("orders-api", "web-checkout", "data-pipeline")
SEED = 20261223
DAYS = 28

_PROMPTS = (
    "the nightly export drops rows when the batch is empty, find out why",
    "add retry with backoff to the payment client",
    "/workflow-review the diff before I commit",
    "rename OrderState to OrderStatus everywhere",
    "why is the checkout page test flaky on CI?",
    "write tests for the currency rounding helper",
    "/workflow-plan split the ingest job into two stages",
    "profile the slow query on the orders list endpoint",
    "update the README for the new env vars",
    "/code-review the parser change",
)
_FOLLOW_UPS = (
    "ok, and add a test for that",
    "that broke the lint step, fix it",
    "good. now do the same for the refunds module",
    "FRICTION: had to tell it twice not to edit generated files",
    "show me the diff",
    "run the tests again",
)
_FILES = ("src/orders/service.py", "src/orders/models.py", "tests/test_service.py", "README.md")
_BASH = ("uv run pytest -q", "git status", "cat src/orders/service.py", "grep -rn retry src")
_BANNER = (
    '<div style="background:#fff3cd;color:#5c4400;padding:10px 16px;font:600 14px system-ui;'
    'text-align:center;border-bottom:1px solid #e6d28a">'
    "Sample data. Every session and repo on this page is made up by "
    "<code>scripts/make_demo.py</code>; the layout and the calculations are the real ones."
    "</div>"
)


def _ts(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _user(moment: datetime, cwd: str, sid: str, content: Any, **extra: Any) -> dict[str, Any]:
    return {
        "type": "user",
        "timestamp": _ts(moment),
        "cwd": cwd,
        "sessionId": sid,
        "entrypoint": "claude-vscode",
        "message": {"role": "user", "content": content},
        **extra,
    }


def _assistant(
    moment: datetime,
    cwd: str,
    sid: str,
    blocks: list[dict[str, Any]],
    usage: dict[str, int],
    model: str,
) -> dict[str, Any]:
    return {
        "type": "assistant",
        "timestamp": _ts(moment),
        "cwd": cwd,
        "sessionId": sid,
        "message": {"role": "assistant", "model": model, "content": blocks, "usage": usage},
    }


def _tool_call(rng: random.Random, call_id: str) -> dict[str, Any]:
    name = rng.choices(
        ("Read", "Edit", "Bash", "Grep", "Write", "TodoWrite", "Agent"),
        weights=(30, 22, 25, 10, 5, 4, 4),
    )[0]
    inputs: dict[str, Any]
    if name in ("Read", "Edit", "Write"):
        inputs = {"file_path": f"{SAMPLE_WORKSPACE}/orders-api/{rng.choice(_FILES)}"}
    elif name == "Bash":
        inputs = {"command": rng.choice(_BASH)}
    elif name == "Grep":
        inputs = {"pattern": "retry", "path": "src"}
    elif name == "Agent":
        inputs = {
            "subagent_type": rng.choice(("Explore", "review", "general-purpose")),
            "description": "look through the callers",
            **({"model": "haiku"} if rng.random() < 0.6 else {}),
        }
    else:
        inputs = {"todos": []}
    return {"type": "tool_use", "id": call_id, "name": name, "input": inputs}


def _session_records(rng: random.Random, sid: str, start: datetime) -> list[dict[str, Any]]:
    """One made-up session: human turns, each followed by a few assistant tool rounds."""
    repo = rng.choice(SAMPLE_REPOS)
    cwd = f"{SAMPLE_WORKSPACE}/{repo}"
    model = rng.choices(("claude-sonnet-5-5", "claude-opus-5-5"), weights=(3, 1))[0]
    turns = rng.randint(2, 14)
    context = rng.randint(18_000, 40_000)
    moment = start
    records: list[dict[str, Any]] = []
    for turn in range(turns):
        prompt = rng.choice(_PROMPTS) if turn == 0 else rng.choice(_FOLLOW_UPS)
        records.append(_user(moment, cwd, sid, prompt))
        for round_no in range(rng.randint(1, 6)):
            moment += timedelta(seconds=rng.randint(4, 40))
            fresh = rng.randint(200, 2_500)
            written = rng.randint(500, 6_000)
            call_id = f"toolu_{sid[:8]}_{turn}_{round_no}"
            call = _tool_call(rng, call_id)
            usage = {
                "input_tokens": fresh,
                "output_tokens": rng.randint(80, 1_400),
                "cache_read_input_tokens": context,
                "cache_creation_input_tokens": written,
            }
            records.append(
                _assistant(
                    moment,
                    cwd,
                    sid,
                    [{"type": "text", "text": "Working on it."}, call],
                    usage,
                    model,
                )
            )
            context += fresh + written
            failed = rng.random() < 0.07
            result = {
                "type": "tool_result",
                "tool_use_id": call_id,
                "content": "file not found" if failed else "ok",
                "is_error": failed,
            }
            moment += timedelta(seconds=rng.randint(1, 20))
            records.append(_user(moment, cwd, sid, [result]))
            if call["name"] in ("Edit", "Write"):
                records.append(
                    {"type": "file-history-snapshot", "fileId": call["input"]["file_path"]}
                )
        if context > 150_000:
            trigger = rng.choice(("auto", "manual"))
            records.append(
                {
                    "type": "system",
                    "subtype": "compact_boundary",
                    "timestamp": _ts(moment),
                    "cwd": cwd,
                    "compactMetadata": {"trigger": trigger},
                }
            )
            records.append(
                _user(moment, cwd, sid, "Summary of the session so far.", isCompactSummary=True)
            )
            context = rng.randint(20_000, 35_000)
        moment += timedelta(seconds=rng.randint(30, 600))
    return records


def write_sample_sessions(projects_dir: Path, today: datetime) -> int:
    """Write the made-up transcripts. Returns how many sessions were written."""
    rng = random.Random(SEED)
    written = 0
    for days_ago in range(DAYS, -1, -1):
        day = (today - timedelta(days=days_ago)).replace(hour=8, minute=0, second=0, microsecond=0)
        weekend = day.weekday() >= 5
        for n in range(rng.randint(0, 1) if weekend else rng.randint(1, 4)):
            sid = f"demo-{days_ago:02d}-{n}-{rng.getrandbits(32):08x}"
            start = day + timedelta(minutes=rng.randint(0, 540))
            records = _session_records(rng, sid, start)
            repo = records[0]["cwd"].rsplit("/", 1)[1]
            path = projects_dir / f"-home-dev-workspace-{repo}" / f"{sid}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
            written += 1
    return written


_FINDING_TITLES = (
    ("CR", "correctness", "Empty batch returns None where callers expect a list", "blocker"),
    ("SI", "silent-failure", "Retry loop swallows the final timeout", "important"),
    ("TE", "testing", "Rounding helper has no test for negative amounts", "important"),
    ("PF", "performance", "Orders list runs one query per row", "important"),
    ("AR", "architecture", "Checkout page imports the payments client directly", "nit"),
    ("SF", "safety", "Export path is built from an unchecked request field", "blocker"),
)
_HOOKS = ("risky_git_guard", "branch_guard", "secrets_scan", "task_complete_check", "pip_guard")
_LEDGER = """# Tooling ledger (sample)

| Date | Change | Area | Metric | Status |
|------|--------|------|--------|--------|
| {d1} | Glob before Read when the path is a guess | friction | `count-drop:file-not-found-errors` | hypothesis, due {due1} |
| {d2} | Haiku as the default model for search agents | cost | `ratio:agent-calls-model-set` | hypothesis, due {due2} |
| {d3} | Dedicated tools before the shell | friction | `count-drop:bash-antipatterns` | hypothesis, due {due3} |
"""


def write_sample_state(out: Path, today: datetime) -> None:
    """Made-up review findings, hook events, loop decisions and experiments.

    These are the files the real pipeline reads beside the transcripts. Without them
    the Loop Health and Experiments tabs would show only their "no data" state.
    """
    rng = random.Random(SEED + 1)

    def day(days_ago: int) -> str:
        return (today - timedelta(days=days_ago)).strftime("%Y-%m-%d")

    findings = out / ".claude" / "docs" / "review-findings.jsonl"
    findings.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for n in range(24):
        prefix, category, title, impact = rng.choice(_FINDING_TITLES)
        rows.append(
            {
                "id": f"{prefix}-{n + 1:03d}",
                "source": category,
                "date": day(rng.randint(0, DAYS)),
                "repo": rng.choice(SAMPLE_REPOS),
                "file": rng.choice(_FILES),
                "title": title,
                "category": category,
                "merge_impact": impact,
                "evidence_state": rng.choice(("confirmed", "confirmed", "plausible")),
                "review_type": "diff",
            }
        )
    findings.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    telemetry = out / ".sounding" / "telemetry"
    telemetry.mkdir(parents=True, exist_ok=True)
    events = [
        {
            "ts": f"{day(rng.randint(0, DAYS))}T{rng.randint(8, 17):02d}:00:00Z",
            "hook": rng.choice(_HOOKS),
            "exit_code": rng.choice((0, 0, 2)),
            "repo": rng.choice(SAMPLE_REPOS),
            "context": "sample event",
        }
        for _ in range(60)
    ]
    (telemetry / ".hook-log.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    decisions = [
        {
            "ts": f"{day(days_ago)}T09:00:00Z",
            "action": action,
            "outcome": outcome,
            "reason": reason,
        }
        for days_ago, action, outcome, reason in (
            (9, "spawn_insights", "acted", "three new notes since the last report"),
            (7, "spawn_retro", "declined", "earlier proposals still waiting for an answer"),
            (2, "spawn_insights", "acted", "three new notes since the last report"),
            (1, "spawn_retro", "failed", "the command line tool was not found"),
        )
    ]
    (telemetry / "actions.jsonl").write_text("\n".join(json.dumps(d) for d in decisions) + "\n")

    (out / ".sounding" / "tooling-ledger.md").write_text(
        _LEDGER.format(d1=day(20), d2=day(12), d3=day(5), due1=day(3), due2=day(-6), due3=day(-14))
    )


# What each made-up repo defines. `release-notes` and `triage` never run in the sample
# sessions, so the catalogue's "no runs in 60 days" line has something to show.
_SAMPLE_SKILLS = {
    "orders-api": ("workflow-review", "workflow-plan", "code-review"),
    "web-checkout": ("release-notes",),
    "data-pipeline": (),
}
_SAMPLE_AGENTS = {"orders-api": ("review", "triage")}


def write_sample_registry(out: Path) -> Path:
    """A `repos.toml` for the made-up repos, and the folders it points at.

    The pipeline reads its repo list, skills and agents from here (`TELEMETRY_REPOS_TOML`),
    so the page names no real repo and nothing a real repo defines.
    """
    lines = []
    for name in SAMPLE_REPOS:
        root = out / "workspace" / name
        (root / ".git").mkdir(parents=True, exist_ok=True)
        for skill in _SAMPLE_SKILLS.get(name, ()):
            folder = root / ".claude" / "skills" / skill
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "SKILL.md").write_text(f"---\nname: {skill}\n---\nSample skill.\n")
        for agent in _SAMPLE_AGENTS.get(name, ()):
            folder = root / ".claude" / "agents"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{agent}.md").write_text(f"---\nname: {agent}\n---\nSample agent.\n")
        role = "platform" if name == "data-pipeline" else "product"
        lines.append(
            f'[repos.{name}]\nrole = "{role}"\nvisibility = "public"\n'
            f'path = "{root}"\nreview = true\n'
        )
    registry = out / "repos.toml"
    # `owner` first: a top-level key after a table would belong to that table.
    registry.write_text('owner = "example"\n\n' + "\n".join(lines))
    return registry


# What the pipeline writes into a region whose renderer raised.
_FAILED_REGION = "could not be computed"
_REGION = re.compile(r"(<!-- ([A-Z0-9-]+):START[^>]*-->).*?(<!-- \2:END -->)", re.DOTALL)


def blank_page(layout: Path, page: Path) -> int:
    """Copy the page layout with every computed region emptied, and add the banner.

    Emptying first means a region the sandbox cannot compute shows nothing, never the
    numbers the real page held. Returns how many regions were emptied.
    """
    text, emptied = _REGION.subn(r"\1\n\3", layout.read_text(encoding="utf-8"))
    # The page has no <body> tag; its content starts at the first .dash container.
    anchor = '<div class="dash">'
    if anchor not in text:
        raise ValueError(f"no {anchor} in {layout}")
    text = text.replace(anchor, _BANNER + "\n" + anchor, 1)
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(text, encoding="utf-8")
    return emptied


def run_pipeline(out: Path) -> None:
    """Run `telemetry --facts` with `out` as its root. Raises SystemExit on failure."""
    os.environ["WORKSPACE_ROOT"] = SAMPLE_WORKSPACE
    os.environ["TELEMETRY_REPOS_TOML"] = str(write_sample_registry(out))
    from telemetry import __main__ as cli
    from telemetry.log_config import configure_logging

    configure_logging()
    cli._facts_pipeline(
        out,
        [
            "--store", str(out / "sessions.db"),
            "--projects-dir", str(out / "projects"),
            "--notes-dir", str(out / "notes"),
            "--workspace", str(out / "workspace"),
            "--plans-root", str(out / "workspace"),
            "--no-git",
        ],
    )  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Sandbox folder (replaced)")
    parser.add_argument(
        "--pipeline-only",
        action="store_true",
        help="Keep the files already in the sandbox and only rebuild the store and the page",
    )
    args = parser.parse_args()
    out: Path = args.out.resolve()
    page = out / "docs" / "dashboard.html"

    if args.pipeline_only:
        if not (out / ".demo").exists():
            print(f"demo: {out} is not a sandbox made by this script", file=sys.stderr)
            return 1
        (out / "sessions.db").unlink(missing_ok=True)
    else:
        if out.exists():
            if not (out / ".demo").exists() and any(out.iterdir()):
                print(
                    f"demo: {out} exists and was not made by this script; not replacing it",
                    file=sys.stderr,
                )
                return 1
            shutil.rmtree(out)
        out.mkdir(parents=True)
        (out / ".demo").write_text("made by scripts/make_demo.py; safe to delete\n")
        now = datetime.now(UTC)
        sessions = write_sample_sessions(out / "projects", now)
        write_sample_state(out, now)
        print(f"demo: {sessions} made-up sessions")

    regions = blank_page(REPO_ROOT / "docs" / "dashboard.html", page)
    print(f"demo: {regions} regions emptied")

    try:
        run_pipeline(out)
    except SystemExit as exc:
        if exc.code not in (0, None):
            print(f"demo: the pipeline failed (exit {exc.code})", file=sys.stderr)
            return 1

    if _FAILED_REGION in page.read_text(encoding="utf-8"):
        print(f"demo: a region could not be computed; see {page}", file=sys.stderr)
        return 1

    print(f"demo: open {page}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The functions that compute each registered signal from a `SignalSources`.

Split from `telemetry/signals.py`, which holds the registry that names them. A resolver
returns None when its input is missing, never a zero that could read as a result.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from datetime import date as _date
from datetime import datetime as _datetime
from pathlib import Path
from typing import Any

from telemetry.catalogue import is_guardrail_skill, skill_runs
from telemetry.pricing import COVERAGE_PRICED, buckets_of, load_prices, price_buckets
from telemetry.signal_types import (
    Reading,
    SignalSources,
    normalize,
)
from telemetry.skill_candidates import detect_skill_candidates, top_candidates

# ---------------------------------------------------------------------------
# Session-fact resolvers (moved from verdicts._SIGNAL_METRICS, unchanged)
# ---------------------------------------------------------------------------


def _bash_antipatterns_p50(src: SignalSources) -> float | None:
    values = [
        float(r["bash_antipatterns"])
        for r in src.sessions
        if r.get("bash_antipatterns") is not None
    ]
    if not values:
        return None
    ordered = sorted(values)
    return float(ordered[len(ordered) // 2])


def _output_tokens_p90(src: SignalSources) -> float | None:
    values = [float(r.get("output_tokens") or 0) for r in src.sessions]
    if not values:
        return None
    ordered = sorted(values)
    idx = min(round(0.9 * (len(ordered) - 1)), len(ordered) - 1)
    return float(ordered[idx])


def _bash_antipatterns_mean(src: SignalSources) -> float | None:
    """Mean Bash anti-patterns per session (retro R16, successor to the p50 row).

    The median reached 0 while the mean stayed at 25.7 (2026-12-24): more than half the
    sessions are short and clean, and the long ones carry all of it. A target on the
    median was met without the total moving.
    """
    values = [
        float(r["bash_antipatterns"])
        for r in src.sessions
        if r.get("bash_antipatterns") is not None
    ]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def _execution_skill_compliance_pct(src: SignalSources) -> float | None:
    exec_rows = [r for r in src.sessions if r.get("session_intent") == "execution"]
    if not exec_rows:
        return None
    with_skills = sum(1 for r in exec_rows if any(is_guardrail_skill(n) for n in skill_runs(r)))
    return Reading(round(100 * with_skills / len(exec_rows), 2), len(exec_rows))


def _cost_over_150k_share_pct(src: SignalSources) -> float | None:
    scored = [r for r in src.sessions if r.get("max_context") is not None]
    if not scored:
        return None
    total_cost = sum(float(r.get("cost_units") or 0) for r in scored)
    if not total_cost:
        return None
    over_cost = sum(
        float(r.get("cost_units") or 0) for r in scored if (r.get("max_context") or 0) >= 150_000
    )
    return Reading(round(100 * over_cost / total_cost, 2), len(scored))


def _fable_share_of_cost_pct(src: SignalSources) -> float | None:
    """Fable's share of USD cost, over sessions whose every model is priced (#211).

    Until v3 this read the `models` column, which holds request counts per model, not cost,
    so the value was a share of requests. Rows without `model_tokens_buckets` (stored before
    2026-12-26) and rows with an unpriced model are left out of both sides.
    """
    prices = load_prices()
    total = 0.0
    fable = 0.0
    scored = 0
    for r in src.sessions:
        buckets = buckets_of(r)
        if buckets is None:
            continue
        priced = price_buckets(buckets, prices)
        if priced.coverage != COVERAGE_PRICED:
            continue
        scored += 1
        for model, usd in priced.by_model.items():
            total += usd
            if "fable" in model.lower():
                fable += usd
    if not scored or not total:
        return None
    return Reading(round(100 * fable / total, 2), scored)


# ---------------------------------------------------------------------------
# Class A resolvers -- store-backed, verified against the live store 2026-08-19
# ---------------------------------------------------------------------------


def _file_not_found_errors(src: SignalSources) -> float | None:
    """Total `file_not_found` tool errors across scored sessions (measured: 192)."""
    total = 0.0
    seen = False
    for r in src.sessions:
        raw = r.get("tool_errors")
        if not raw:
            continue
        try:
            errors: dict[str, Any] = json.loads(raw)
        except (TypeError, ValueError):
            continue
        seen = True
        for kind, count in errors.items():
            if "file_not_found" in kind:
                total += float(count or 0)
    return total if seen else None


def _file_not_found_per_100_sessions(src: SignalSources) -> float | None:
    """`file_not_found` tool errors per 100 scored sessions (retro R14, F3).

    The absolute count (`file-not-found-errors`) cannot be compared across
    windows of different length -- a 3-day target of "<120" scored FAILED against
    a 50-day window of 337. Normalising by session count makes the target
    window-independent. Baseline 2026-11-20: 63.5 (dry-run), 72.9 (factstore).
    """
    sessions = [r for r in src.sessions if r.get("tool_errors")]
    if not sessions:
        return None
    total = _file_not_found_errors(src)
    if total is None:
        return None
    return Reading(round(100.0 * total / len(sessions), 1), len(sessions))


def _tool_calls(row: dict[str, Any]) -> float:
    """Total tool calls in one session row; 0 when `tool_counts` is absent or unreadable."""
    try:
        counts: dict[str, Any] = json.loads(row.get("tool_counts") or "{}")
    except (TypeError, ValueError):
        return 0.0
    if not isinstance(counts, dict):
        return 0.0
    return sum(float(v or 0) for v in counts.values() if isinstance(v, int | float))


def _file_not_found_per_100_tool_calls(src: SignalSources) -> float | None:
    """`file_not_found` tool errors per 100 tool calls (retro R15 P6, R16 F5).

    Sessions got longer, so the per-100-sessions rate rose (63.5 to 96.6) with no proof
    that paths were guessed more often. Tool calls are the opportunities to guess a path.
    Only sessions that made a tool call count; one with no recorded errors counts as zero
    errors. None when no session in the window has tool counts.
    """
    calls = 0.0
    errors = 0.0
    for r in src.sessions:
        n = _tool_calls(r)
        if not n:
            continue
        calls += n
        try:
            kinds: dict[str, Any] = json.loads(r.get("tool_errors") or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(kinds, dict):
            continue
        errors += sum(float(c or 0) for kind, c in kinds.items() if "file_not_found" in kind)
    if not calls:
        return None
    return Reading(round(100.0 * errors / calls, 2), int(calls))


_FRONTMATTER_MODEL = re.compile(r"^model:[ \t]*[\"']?([^\s\"'#]+)", re.MULTILINE)

_NO_MODEL_CHOICE_AGENTS = frozenset({"fork"})
"""Agent types whose model cannot be set: a fork always runs on the parent's model."""


def _agent_file_model(agent_type: str, dirs: list[Path], cache: dict[Path, str | None]) -> bool:
    """True when an agent file for `agent_type` in `dirs` pins a model in its frontmatter.

    `model: inherit` is not a pin: it names the session's model. A type name that is not
    a plain file name (a plugin's `plugin:agent`, a path) is never looked up.
    """
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", agent_type or ""):
        return False
    for directory in dirs:
        path = directory / f"{agent_type}.md"
        if path not in cache:
            model: str | None = None
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if text.startswith("---"):
                m = _FRONTMATTER_MODEL.search(text.split("\n---", 1)[0])
                model = m.group(1).lower() if m else None
            cache[path] = model
        if cache[path] and cache[path] != "inherit":
            return True
    return False


def _agent_spawns(row: dict[str, Any]) -> list[dict[str, Any]]:
    """One session's `Agent` calls that had a model to choose: forks are left out."""
    try:
        spawns = json.loads(row.get("agent_spawns") or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(spawns, list):
        return []
    return [
        s
        for s in spawns
        if isinstance(s, dict) and str(s.get("type") or "") not in _NO_MODEL_CHOICE_AGENTS
    ]


def _agent_calls_on_session_default_pct(src: SignalSources) -> float | None:
    """Percent of `Agent` calls that ran on the session's model (retro R16 F1).

    Successor to `agent-calls-model-set`, which counts only `model:` on the call and so
    reads 3% while most calls name a typed agent whose file pins the model. Here a call
    has a chosen model when it passes `model:`, or when its `subagent_type` has an agent
    file with `model:` in the frontmatter: the session project's `.claude/agents/`, then
    `~/.claude/agents/`. Every other call falls back to the session default.

    Two limits. The agent files are read as they are today, so a pin added later counts
    for earlier calls. A call with no `model:` whose project directory is gone cannot be
    resolved and is left out of both sides. Forks are left out: their model is not a choice.
    Reads the `agent_spawns` column; None when no call in the window can be resolved.
    """
    cache: dict[Path, str | None] = {}
    home_dirs = [src.home / ".claude" / "agents"] if src.home else []
    resolved = 0
    on_default = 0
    for r in src.sessions:
        project = Path(str(r.get("project") or ""))
        project_known = project.is_absolute() and project.is_dir()
        dirs = ([project / ".claude" / "agents"] if project_known else []) + home_dirs
        for spawn in _agent_spawns(r):
            if spawn.get("model"):
                resolved += 1
            elif project_known:
                resolved += 1
                if not _agent_file_model(str(spawn.get("type") or ""), dirs, cache):
                    on_default += 1
    if not resolved:
        return None
    return Reading(round(100.0 * on_default / resolved, 1), resolved)


def _non_event_action_rows_per_day(src: SignalSources) -> float | None:
    """`declined` rows in `actions.jsonl` per day that has any row (retro R16 F4).

    A declined row records a job that looked and did nothing. On 2026-12-24 they were
    5,388 of the file's rows against 18 retro spawns that acted, which buried every rate
    read from it. Days with no rows at all are not counted, so a stopped scheduler does
    not read as an improvement. None when the window has no action rows.
    """
    days: set[str] = set()
    declined = 0
    for row in src.actions:
        day = str(row.get("ts") or "")[:10]
        if not day:
            continue
        days.add(day)
        if row.get("outcome") == "declined":
            declined += 1
    if not days:
        return None
    return round(declined / len(days), 1)


def _agent_calls_model_set_pct(src: SignalSources) -> float | None:
    """Percent of `Agent` tool calls that set `model:` explicitly (retro R14, F1).

    Reads the per-session `agent_calls` / `agent_calls_model_set` columns, written
    by both this repo's parser and librarian's. Sessions whose transcript rotated
    away before the columns existed carry NULL and are skipped. Returns None until
    at least one session with an Agent call has them. Baseline at registration:
    2.6% (feedback-log 2026-11-20, C2).
    """
    calls = 0
    with_model = 0
    for r in src.sessions:
        n = r.get("agent_calls")
        if n is None:
            continue
        calls += int(n or 0)
        with_model += int(r.get("agent_calls_model_set") or 0)
    if calls == 0:
        return None
    return Reading(round(100.0 * with_model / calls, 1), calls)


def _unique_hooks_in_pass_log(src: SignalSources) -> float | None:
    """Distinct hooks that ever call `log_pass` (measured: 2).

    The ledger hypothesis is that the pass-log logger exists but hooks do not
    call it. This counts the distinct callers, which is the claim's own metric.
    DEAD LOGGER since 2026-09-01 -- no hook has written to the pass log; use
    `_unique_hooks_in_hook_log` for breadth (retro R14, F2).
    """
    if not src.hook_pass_log:
        return None
    return float(len({d.get("hook") for d in src.hook_pass_log if d.get("hook")}))


def _unique_hooks_in_hook_log(src: SignalSources) -> float | None:
    """Distinct hooks writing to `.hook-log.jsonl` via `log_event` (retro R14, F2).

    This is the live stream: 2,424 rows / 10 hooks between 2026-10-02 and
    2026-11-20, while the pass log received 0. Measures hook breadth where the
    hooks actually log.
    """
    if not src.hook_log:
        return None
    return float(len({d.get("hook") for d in src.hook_log if d.get("hook")}))


def _co_authored_by_in_drafted_commits(src: SignalSources) -> float | None:
    """Commits carrying a Claude co-author trailer (measured: 14).

    Ramsey's standing rule is that no drafted commit names Claude as co-author,
    so this is an absence claim over `git_activity.commits_claude_trailer`.
    """
    values = [
        r.get("commits_claude_trailer")
        for r in src.git_activity
        if r.get("commits_claude_trailer") is not None
    ]
    if not values:
        return None
    return float(sum(values))


_SILENT_SWALLOW_RE = re.compile(r"silent|swallow", re.IGNORECASE)


def _silent_swallow_findings(src: SignalSources) -> float | None:
    """Review findings about silently-swallowed errors (measured: 88)."""
    if not src.findings:
        return None
    return float(
        sum(
            1
            for f in src.findings
            if _SILENT_SWALLOW_RE.search(f"{f.get('title') or ''} {f.get('category') or ''}")
        )
    )


def _hook_blocks(hook_name: str) -> Callable[[SignalSources], float | None]:
    """Build a resolver counting exit_code=2 (block) events for one hook.

    Returns None when this hook wrote no rows, even if others did: a hook that is
    unregistered or crashing is silent in the same way as one with nothing to block.
    """

    def _resolve(src: SignalSources) -> float | None:
        rows = [d for d in src.hook_log if d.get("hook") == hook_name]
        if not rows:
            return None
        return float(sum(1 for d in rows if d.get("exit_code") == 2))

    return _resolve


# ---------------------------------------------------------------------------
# Class B: repo-file content
# ---------------------------------------------------------------------------
#
# Declared as explicit (repo, path-glob, pattern) triples rather than free-text
# grep, so an unregistered claim cannot become "scorable" by accident just
# because some file happens to contain a matching word.


@dataclass(frozen=True)
class FileClaim:
    repo: str
    glob: str
    pattern: str


def _repofile_resolver(claim: FileClaim) -> Callable[[SignalSources], float | None]:
    """Count files under `repo`/`glob` whose text matches `pattern`.

    Returns None (no data) when the workspace or repo is absent, or when no file
    matches the glob -- a missing checkout or a moved file must never read as a
    confirmed absence.
    """
    regex = re.compile(claim.pattern, re.IGNORECASE | re.MULTILINE)

    def _resolve(src: SignalSources) -> float | None:
        if src.workspace is None:
            return None
        repo_root = src.workspace / claim.repo
        if not repo_root.is_dir():
            return None
        matches = 0
        read = 0
        for path in repo_root.glob(claim.glob):
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            read += 1
            if regex.search(text):
                matches += 1
        return float(matches) if read else None

    return _resolve


_HEAVY_SESSION_TOOL_CALLS = 100
"""What "heavy" means for `todowrite-in-heavy-sessions`.

The predecessor hypothesis was unobservable *only* because this number lived in
prose and differed per row. Pinning it here is what makes the claim scorable --
change it deliberately, never to make a metric pass.
"""


def _todowrite_in_heavy_sessions(src: SignalSources) -> float | None:
    """Heavy sessions with no TodoWrite call (the failure the hook should prevent)."""
    missing = 0
    seen = False
    for r in src.sessions:
        try:
            counts: dict[str, Any] = json.loads(r.get("tool_counts") or "{}")
        except (TypeError, ValueError):
            continue
        if not counts:
            continue
        if sum(float(v or 0) for v in counts.values()) < _HEAVY_SESSION_TOOL_CALLS:
            continue
        seen = True
        if not float(counts.get("TodoWrite") or 0):
            missing += 1
    return float(missing) if seen else None


def _heavy_sessions_without_todowrite_pct(src: SignalSources) -> float | None:
    """Percent of heavy sessions with no TodoWrite call (retro R16, successor to the count).

    The count had a target of 1 against a reading of 367, and it grows with the window.
    None when no session in the window calls TodoWrite at all: the tool is then missing
    from the harness or unused everywhere, and the store cannot tell which. On 2026-12-24
    that was the case for every month on record, so this reads None until the tool returns.
    """
    heavy = 0
    missing = 0
    any_todowrite = False
    for r in src.sessions:
        try:
            counts: dict[str, Any] = json.loads(r.get("tool_counts") or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(counts, dict) or not counts:
            continue
        used = bool(float(counts.get("TodoWrite") or 0))
        any_todowrite = any_todowrite or used
        if _tool_calls(r) < _HEAVY_SESSION_TOOL_CALLS:
            continue
        heavy += 1
        if not used:
            missing += 1
    if not heavy or not any_todowrite:
        return None
    return Reading(round(100.0 * missing / heavy, 1), heavy)


def _skill_candidate_count(src: SignalSources) -> float | None:
    """Count of skill candidates reported: ranked, overlaps merged, at most 10.

    Reads ``tool_sequence`` from ``SignalSources.sessions``.  Returns ``None``
    when every session has a NULL ``tool_sequence`` (pre-migration state) —
    distinguishes "no data yet" from a genuine zero (no candidates found).

    Detection parameters match the insights-log section: threshold=5 sessions,
    N-gram length 3–5 steps, execution-intent only, zero Skill invocations.
    A pattern must edit a file and have a step that is neither an edit nor routine.
    See ``telemetry/skill_candidates.py`` for the full logic and design notes.
    """
    if not src.sessions:
        return None
    # Check whether any session has a non-NULL tool_sequence.  A population that
    # is entirely NULL means the LIB-125 migration has not run yet; return None
    # so an absence claim is never confirmed by silence (T8).
    has_sequence_data = any(s.get("tool_sequence") for s in src.sessions)
    if not has_sequence_data:
        return None
    patterns = detect_skill_candidates(src.sessions)
    return float(len(top_candidates(patterns)))


_ACTIVE_LEDGER = Path(".sounding/tooling-ledger.md")


def _duplicate_ledger_signals(src: SignalSources) -> float | None:
    """Signals claimed by more than one active ledger row.

    Scorable from the ledger text alone -- no collector change. Guards the
    duplicate-row class the 2026-08-19 backlog audit found (#40/#41 were one
    finding written twice; two rows shared `execution-sessions-with-skills`).
    Imported lazily because `verdicts` imports this module.
    """
    if src.workspace is None:
        return None
    ledger = src.workspace / "guacamayo" / _ACTIVE_LEDGER
    if not ledger.is_file():
        return None
    from telemetry.verdicts import parse_metric

    counts: dict[str, int] = {}
    for line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("|"):
            continue
        for clause in parse_metric(line):
            key = normalize(clause.signal)
            counts[key] = counts.get(key, 0) + 1
    return float(sum(1 for n in counts.values() if n > 1))


_FEEDBACK_LOG = Path(".sounding/telemetry/feedback-log.md")
_FEEDBACK_RUN_HEADER = re.compile(r"^# Feedback Run\s*[—-]\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)


def _feedback_run_age_days(src: SignalSources) -> float | None:
    """Days since the last /meta-feedback run.

    None when the workspace, repo or log is absent -- the gate is manual, so an
    unfired gate must read as "no data", never as a fresh zero.
    """
    if src.workspace is None:
        return None
    log = src.workspace / "guacamayo" / _FEEDBACK_LOG
    if not log.is_file():
        return None
    dates = _FEEDBACK_RUN_HEADER.findall(log.read_text(encoding="utf-8", errors="replace"))
    if not dates:
        return None
    try:
        newest = _date.fromisoformat(max(dates))
    except ValueError:
        return None
    # UTC, matching the dashboard's ageing ladder -- a local-time `today()` would
    # make the same log read one day older or younger than the rendered cell.
    return float((_datetime.now(UTC).date() - newest).days)


# ---------------------------------------------------------------------------
# Git-store resolvers: PR title/body + branch-level signals (GUA-163)
# ---------------------------------------------------------------------------

_SLUG_DERIVED_TITLE_RE = re.compile(r"^[A-Z]+-\d+ [A-Z]")
"""A PR title that is a branch slug: prefix-number then a capitalised word.

e.g. "GUA-163 Add branches table" is slug-derived; "Add branches table" is not.
The pattern requires at least one capital letter after the space so that
"GUA-163" alone (no description) is not a false positive.
"""


def _slug_derived_pr_titles(src: SignalSources) -> float | None:
    """Open PRs whose title appears to be derived from the branch slug."""
    open_prs = [p for p in src.prs if p.get("state") == "OPEN"]
    if not open_prs:
        return None
    return float(sum(1 for p in open_prs if _SLUG_DERIVED_TITLE_RE.match(p.get("title") or "")))


_CLOSING_LINK_RE = re.compile(r"(?i)(closes|fixes)\s+#\d+")


def _merged_prs_without_closing_links(src: SignalSources) -> float | None:
    """Merged PRs whose body carries no Closes #N or Fixes #N link."""
    merged = [p for p in src.prs if p.get("merged") == 1]
    if not merged:
        return None
    return float(sum(1 for p in merged if not _CLOSING_LINK_RE.search(p.get("body") or "")))


def _human_merged_prs_without_closing_links(src: SignalSources) -> float | None:
    """The same count over human-authored PRs; bot PRs never carry a link."""
    merged = [p for p in src.prs if p.get("merged") == 1 and not p.get("is_bot")]
    if not merged:
        return None
    return float(sum(1 for p in merged if not _CLOSING_LINK_RE.search(p.get("body") or "")))


# Repo-name → expected branch prefix. Defined inline per plan refinement note
# (no REPO_PREFIX_MAP exists in this module). Add repos as needed.
_REPO_PREFIX_MAP: dict[str, str] = {
    "guacamayo": "GUA",
    "galactus": "GAL",
    "librarian": "LIB",
    "atlas": "ATL",
    "listen-wiseer": "LIS",
    "ai-project-template": "AIT",
    "playground": "PLG",
    "lebanese-blonde": "LEB",
    "sisyphus": "SIS",
    "job-system": "JOB",
    "dssg": "DSG",
}

_BRANCH_PREFIX_RE = re.compile(r"^([A-Z]+)-\d+")


def _cross_repo_prefix_mismatch_branches(src: SignalSources) -> float | None:
    """Branches whose prefix (e.g. GUA-) does not match their repo."""
    if not src.branches:
        return None
    count = 0
    for branch in src.branches:
        name = branch.get("name") or ""
        repo = branch.get("repo") or ""
        m = _BRANCH_PREFIX_RE.match(name)
        if not m:
            continue  # unformatted branch (main, develop, etc.) — skip
        prefix = m.group(1)
        expected = _REPO_PREFIX_MAP.get(repo)
        if expected is not None and prefix != expected:
            count += 1
    return float(count)


def _stale_merged_branches(src: SignalSources) -> float | None:
    """Merged branches that still have a remote ref (not yet deleted)."""
    if not src.branches:
        return None
    # A branch in the table means its remote ref existed at last collection.
    # merged=1 means a PR for it was merged. Together: stale merged branch.
    return float(sum(1 for b in src.branches if b.get("merged") == 1))

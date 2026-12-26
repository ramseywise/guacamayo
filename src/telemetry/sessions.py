"""Claude Code session JSONL parser — session-parsing subset vendored from librarian.

Provenance: ramseywise/librarian shared/parser.py @ aa3166e (LIB-110 layout;
pre-110 home tools/cartographer/parser.py). Copied for GUA-93: the ten-symbol
surface factstore needs (cost constants → parse_session + note-frontmatter
helpers), without librarian's aggregate/LLM-report path.

Drift guard: both repos parse the same ~/.claude/projects/ JSONL daily, so a
format change breaks loudly in both the same day. Librarian's copy carries the
matching pointer back to this file.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol

import structlog

from telemetry.pricing import add_usage

log = structlog.get_logger(__name__)

# Relative cost weights: multiples of the input-token price (Anthropic cache pricing).
# "cost units" throughout = token counts weighted by these, the same for every model, so a
# share of cost units is closer to a share of tokens than of spend. Dollars per model come
# from `model_tokens_buckets` and `telemetry.pricing` (#211); these weights stay for the
# series that started before the buckets existed.
COST_INPUT = 1.0
COST_CACHE_WRITE = 1.25
COST_CACHE_READ = 0.1
COST_OUTPUT = 5.0

# Effective request context = input + cache_read + cache_creation tokens
_CONTEXT_BUCKETS = ("<50k", "50-100k", "100-150k", ">150k")


def _context_bucket(context_tokens: int) -> str:
    if context_tokens < 50_000:
        return "<50k"
    if context_tokens < 100_000:
        return "50-100k"
    if context_tokens < 150_000:
        return "100-150k"
    return ">150k"


def _usage_cost(usage: dict[str, Any]) -> float:
    """Cost of one request in input-price-relative units."""
    return (
        usage.get("input_tokens", 0) * COST_INPUT
        + usage.get("cache_creation_input_tokens", 0) * COST_CACHE_WRITE
        + usage.get("cache_read_input_tokens", 0) * COST_CACHE_READ
        + usage.get("output_tokens", 0) * COST_OUTPUT
    )


# ---------------------------------------------------------------------------
# JSONL parsing
# ---------------------------------------------------------------------------


def iter_sessions(projects_dir: Path) -> list[dict[str, Any]]:
    """Return one dict of stats per .jsonl session file."""
    sessions: list[dict[str, Any]] = []
    for jsonl in sorted(projects_dir.rglob("*.jsonl")):
        if "/subagents/" in str(jsonl):
            continue
        session = parse_session(jsonl)
        if session:
            sessions.append(session)
    return sessions


def iter_subagent_sessions(projects_dir: Path) -> list[dict[str, Any]]:
    """Parse subagent transcripts, each attributed to its parent session.

    Layout: <projects>/<project>/<session-id>/subagents/agent-*.jsonl
    """
    subs: list[dict[str, Any]] = []
    for jsonl in sorted(projects_dir.rglob("*/subagents/*.jsonl")):
        session = parse_session(jsonl)
        if session:
            session["is_subagent"] = True
            session["parent_session_id"] = jsonl.parent.parent.name
            subs.append(session)
    return subs


def _text(content: object) -> str:
    """Extract plain text from a message content field."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return " ".join(parts)
    return ""


def _parse_timestamp(record: dict[str, Any]) -> datetime | None:
    """Extract a datetime from a record's timestamp field."""
    raw = record.get("timestamp", "")
    if raw:
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            pass
    return None


def _is_human_turn(record: dict[str, Any]) -> bool:
    """True when a user-role record is a real human turn, not a tool result.

    Tool results are delivered as user-role messages, so any timing or counting
    over raw type=="user" records is dominated by machine traffic.
    """
    content = record.get("message", {}).get("content", [])
    if isinstance(content, str):
        return bool(content.strip())
    if not isinstance(content, list):
        return False
    return not any(
        isinstance(block, dict) and block.get("type") == "tool_result" for block in content
    )


WORKSPACE_ROOT = os.getenv("WORKSPACE_ROOT", str(Path.home() / "workspace"))


def _session_repos(records: list[dict[str, Any]]) -> dict[str, int]:
    """Repos this session actually worked in, by record count under each.

    `records[0]["cwd"]` is the *launch* directory, which is the workspace root for
    86% of July sessions (measured 2026-07-20) -- Ramsey drives many repos from
    the root, so the launch dir names no repo at all. But `cwd` is emitted on
    every record and follows the session into subdirectories, so scanning all of
    them resolves a repo for 87% of transcripts instead of 14%.

    Returns {repo_name: record_count}, empty when a session never left the root.
    Callers decide how to attribute a multi-repo session -- this deliberately
    returns the whole distribution rather than picking a winner, because 22% of
    sessions touch more than one repo and the median dominant share is only 57%.
    """
    counts: dict[str, int] = {}
    prefix = WORKSPACE_ROOT + "/"
    for record in records:
        cwd = record.get("cwd")
        if not isinstance(cwd, str) or not cwd.startswith(prefix):
            continue
        repo = cwd[len(prefix) :].split("/", 1)[0]
        if repo:
            counts[repo] = counts.get(repo, 0) + 1
    return counts


def _human_turn_times(user_msgs: list[dict[str, Any]]) -> list[datetime]:
    """Timestamps of genuine human turns, in record order."""
    return [t for r in user_msgs if _is_human_turn(r) and (t := _parse_timestamp(r)) is not None]


# Language map for file extension detection
_LANG_MAP: dict[str, str] = {
    "py": "Python",
    "ts": "TypeScript",
    "tsx": "TypeScript",
    "js": "JavaScript",
    "jsx": "JavaScript",
    "md": "Markdown",
    "json": "JSON",
    "yaml": "YAML",
    "yml": "YAML",
    "sh": "Shell",
    "bash": "Shell",
    "ipynb": "Notebook",
    "sql": "SQL",
    "toml": "TOML",
    "html": "HTML",
    "css": "CSS",
}


# Commands worth naming in tool_sequence. An allowlist, not free text: anything else in a
# command line (arguments, paths, heredoc bodies) can carry secrets and never reaches the store.
_SUBCOMMAND_TOOLS = frozenset(
    {
        "git",
        "gh",
        "uv",
        "make",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "docker",
        "kubectl",
        "terraform",
        "gcloud",
        "aws",
        "brew",
        "launchctl",
        "alembic",
    }
)
_PLAIN_TOOLS = frozenset({"pytest", "ruff", "mypy", "pyright", "sqlite3", "curl", "pre-commit"})
_SHELL_KEYWORDS = frozenset({"do", "then", "else", "if", "while", "until", "time", "!", "{", "("})
_VALUE_OPTIONS = frozenset({"-C", "-c", "-R", "-f", "--repo", "--directory", "--project", "--with"})
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE)
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
_COMMAND_SPLIT = re.compile(r"&&|\|\||\$\(|[;\n|&`]")
_ASSIGNMENT = re.compile(r"^\w+=")
_SUBCOMMAND = re.compile(r"^[a-z][a-z0-9-]{0,30}$")


def _first_operand(words: list[str]) -> int | None:
    """Index of the first word that is neither an option nor an option's value."""
    i = 0
    while i < len(words):
        if words[i] in _VALUE_OPTIONS:
            i += 2
        elif words[i].startswith("-"):
            i += 1
        else:
            return i
    return None


def _command_name(words: list[str]) -> str | None:
    """Name one simple command (`git add`, `gh pr view`, `pytest`), or None if not listed."""
    while words and (words[0] in _SHELL_KEYWORDS or _ASSIGNMENT.match(words[0])):
        words = words[1:]
    if not words:
        return None
    tool, rest = words[0].rsplit("/", 1)[-1], words[1:]
    if tool in ("python", "python3") and rest[:1] == ["-m"]:
        return _command_name(rest[1:])
    if tool in _PLAIN_TOOLS:
        return tool
    if tool not in _SUBCOMMAND_TOOLS:
        return None
    at = _first_operand(rest)
    if at is None or not _SUBCOMMAND.match(rest[at]):
        return tool
    if tool == "uv" and rest[at] == "run":
        run = rest[at + 1 :]
        start = _first_operand(run)
        return (_command_name(run[start:]) if start is not None else None) or "uv run"
    name = f"{tool} {rest[at]}"
    # `gh pr` and `npm run` say little without the next word.
    if (tool == "gh" or rest[at] == "run") and _SUBCOMMAND.match((rest[at + 1 :] or [""])[0]):
        name += f" {rest[at + 1]}"
    return name


def _sequence_tokens(name: str, tool_input: object) -> list[str]:
    """Tokens one tool call adds to tool_sequence.

    Bash calls expand to one `Bash:<command>` per recognised command, because the bare name
    covers everything from git to tests. A call with none stays `Bash`.
    """
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if name != "Bash" or not isinstance(command, str):
        return [name]
    text = _QUOTED.sub("Q", _HEREDOC.sub("", command))
    names = (_command_name(part.split()) for part in _COMMAND_SPLIT.split(text))
    return [f"Bash:{n}" for n in names if n] or ["Bash"]


# Tool result errors from user messages.
# Ordered most-specific-first so narrow patterns are not swallowed by broad ones.
# Each entry is (substring_to_match, category).  First match wins.
# Kept identical to librarian's cartographer parser: both write the same store.
_ERROR_PATTERNS: list[tuple[str, str]] = [
    # --- harness / platform transients ---
    ("auto mode classifier gave no verdict", "transient_classifier"),
    ("concurrent subagent limit", "subagent_limit"),
    ("could not set lock", "lock_contention"),
    ("no such tool available", "tool_unavailable"),
    ("is not installed", "missing_binary"),
    ("unknown skill", "skill_not_found"),
    ("does not match required schema", "invalid_tool_output"),
    ("interrupted by user", "user_rejected"),
    ("api error", "api_error"),
    # --- agent-side malformed calls (before any "failed" broad match) ---
    ("inputvalidationerror", "invalid_tool_input"),
    ("replace_all is false", "edit_failed"),
    # --- edit-tool failures (before generic "not found") ---
    ("string to replace not found", "edit_failed"),
    # --- write-before-read / stale-read (before generic "file" patterns) ---
    ("has not been read yet", "read_before_write"),
    ("modified since read", "stale_read"),
    # --- filesystem shape errors ---
    ("eisdir", "is_a_directory"),
    ("is a directory", "is_a_directory"),
    # --- skill invocation blocked by settings ---
    ("disable-model-invocation", "skill_not_invocable"),
    # --- parallel tool cancellation ---
    ("cancelled", "cancelled"),
    ("canceled", "cancelled"),
    # --- hook-level blocks (PreToolUse errors and explicit "Blocked:" messages) ---
    ("pretooluse", "blocked_by_hook"),
    ("blocked:", "blocked_by_hook"),
    # --- file-not-found (broad; must come after edit/hook patterns) ---
    ("no such file", "file_not_found"),
    ("not found", "file_not_found"),
    ("does not exist", "file_not_found"),
    ("path does not exist", "file_not_found"),
    # --- ACL / user action ---
    ("permission", "permission_denied"),
    ("rejected", "user_rejected"),
    # --- oversized content ---
    ("too large", "file_too_large"),
    ("too long", "file_too_large"),
    ("exceeds maximum", "file_too_large"),
    # --- real shell command failures: exit code present = environment-side ---
    ("exit code", "command_failed"),
    # --- remaining edit failures ---
    ("edit", "edit_failed"),
    # --- any other 'failed' substring (HTTP errors, misc) ---
    ("failed", "command_failed"),
]

# Bash antipatterns: shell used where a dedicated tool exists
_SHELL_ANTIPATTERNS = re.compile(
    r"\bcat\s+\S|\bhead\s|\btail\s|\bsed\s|\bawk\s"
    r"|\bgrep\s|\brg\s|\bfind\s+\.|\bls\s|\bwc\s"
)

_TAGGED_SPAN = re.compile(r"<[^>]+>.*?</[^>]+>", re.DOTALL)


def _main_branch_of_work(asst_msgs: list[dict[str, Any]]) -> str | None:
    """The git branch most of the session's assistant turns ran on; None when none is recorded.

    One value, because the cost join gives a session's cost to one PR. A session that worked
    on several branches is therefore counted whole on the largest: 48 of 324 transcripts read
    on 2026-12-26 used more than one, and in 21 of those none had 80% of the turns.
    """
    turns = Counter(str(b) for r in asst_msgs if (b := r.get("gitBranch")))
    return turns.most_common(1)[0][0] if turns else None


def _load_records(path: Path) -> list[dict[str, Any]]:
    """Every parseable JSONL line of a transcript; blank and malformed lines are skipped."""
    records: list[dict[str, Any]] = []
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def _first_value(records: list[dict[str, Any]], key: str) -> str | None:
    """The first truthy value of a per-record field, or None when no record carries it."""
    return next((str(v) for r in records if (v := r.get(key))), None)


def _blocks(msgs: list[dict[str, Any]], block_type: str) -> Iterator[dict[str, Any]]:
    """Content blocks of one type across messages, in record order."""
    for record in msgs:
        for block in record.get("message", {}).get("content", []):
            if isinstance(block, dict) and block.get("type") == block_type:
                yield block


def _user_text(record: dict[str, Any]) -> str:
    return _text(record.get("message", {}).get("content", ""))


def _first_prompt(user_msgs: list[dict[str, Any]]) -> str:
    """First real user prompt (skips ide_opened_file and other tagged injections)."""
    for record in user_msgs:
        txt = _TAGGED_SPAN.sub("", _user_text(record)).strip()
        if txt:
            return txt[:200]
    return ""


def _tool_usage(asst_msgs: list[dict[str, Any]]) -> tuple[dict[str, int], list[str]]:
    """Tool call counts and the ordered tool sequence."""
    tool_counts: dict[str, int] = defaultdict(int)
    tool_sequence: list[str] = []
    for block in _blocks(asst_msgs, "tool_use"):
        name = block.get("name", "unknown")
        tool_counts[name] += 1
        tool_sequence.extend(_sequence_tokens(name, block.get("input")))
    return tool_counts, tool_sequence


def _agent_spawns(asst_msgs: list[dict[str, Any]]) -> list[dict[str, str | None]]:
    """Agent spawn metadata from parent sessions."""
    spawns: list[dict[str, str | None]] = []
    for block in _blocks(asst_msgs, "tool_use"):
        if block.get("name") != "Agent":
            continue
        inp = block.get("input", {})
        spawns.append(
            {
                "type": inp.get("subagent_type", "general-purpose"),
                "description": inp.get("description"),
                "model": inp.get("model"),
            }
        )
    return spawns


def _error_category(content_text: str) -> str:
    return next((cat for pattern, cat in _ERROR_PATTERNS if pattern in content_text), "other")


def _tool_error_counts(user_msgs: list[dict[str, Any]]) -> dict[str, int]:
    tool_errors: dict[str, int] = defaultdict(int)
    for block in _blocks(user_msgs, "tool_result"):
        if block.get("is_error"):
            tool_errors[_error_category(_text(block.get("content", "")).lower())] += 1
    return tool_errors


@dataclass
class _Usage:
    """Token usage, model tracking and per-request cost/context for one session."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_units: float = 0.0
    max_context: int = 0
    context_bucket_cost: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys(_CONTEXT_BUCKETS, 0.0)
    )
    cost_events: list[tuple[str, float]] = field(default_factory=list)
    model_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    model_costs: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    model_tokens: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    # {model: {input, output, cache_read, cache_write_5m, cache_write_1h}}, for USD pricing.
    model_buckets: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, record: dict[str, Any]) -> None:
        msg = record.get("message", {})
        usage = msg.get("usage", {})
        fresh = usage.get("input_tokens", 0)
        written = usage.get("cache_creation_input_tokens", 0)
        read = usage.get("cache_read_input_tokens", 0)
        self.input_tokens += fresh
        self.output_tokens += usage.get("output_tokens", 0)
        self.cache_write_tokens += written
        self.cache_read_tokens += read
        cost = _usage_cost(usage)
        self.cost_units += cost
        context = fresh + written + read
        if context:
            self.max_context = max(self.max_context, context)
            self.context_bucket_cost[_context_bucket(context)] += cost
        event_ts = _parse_timestamp(record)
        if event_ts is not None and cost:
            self.cost_events.append((event_ts.isoformat(), cost))
        model_id = msg.get("model", "")
        if model_id:
            self.model_counts[model_id] += 1
            self.model_costs[model_id] += cost
            self.model_tokens[model_id] += usage.get("output_tokens", 0)
            add_usage(self.model_buckets, model_id, usage)

    @property
    def primary_model(self) -> str:
        counts = self.model_counts
        return max(counts, key=lambda k: counts[k]) if counts else "unknown"


def _usage_totals(asst_msgs: list[dict[str, Any]]) -> _Usage:
    usage = _Usage()
    for record in asst_msgs:
        usage.add(record)
    return usage


def _is_compact_boundary(record: dict[str, Any]) -> bool:
    return record.get("type") == "system" and record.get("subtype") == "compact_boundary"


def _compact_count(records: list[dict[str, Any]]) -> int:
    """Compaction events (system compact_boundary records; older format flags the
    summary message instead — take the max to avoid double-counting pairs)."""
    return max(
        sum(1 for r in records if _is_compact_boundary(r)),
        sum(1 for r in records if r.get("isCompactSummary")),
    )


def _last_compaction(records: list[dict[str, Any]]) -> tuple[int | None, str | None]:
    """Index of the last compaction record and its trigger ("auto" | "manual" | None).

    Format pairing: modern transcripts emit compact_boundary (with
    compactMetadata.trigger) immediately followed by an isCompactSummary user
    record. The isCompactSummary record is how the parser detects compaction when
    compact_boundary is absent (older transcript format, which carries no trigger).
    When both are present, compact_boundary is authoritative; the paired
    isCompactSummary is skipped so it cannot overwrite a good trigger value.
    """
    last_idx: int | None = None
    trigger: str | None = None
    prev_was_boundary = False
    for idx, rec in enumerate(records):
        if _is_compact_boundary(rec):
            meta = rec.get("compactMetadata") or {}
            last_idx, trigger = idx, (str(meta["trigger"]) if "trigger" in meta else None)
            prev_was_boundary = True
            continue
        if rec.get("isCompactSummary") and not prev_was_boundary:
            last_idx, trigger = idx, None
        prev_was_boundary = False
    return last_idx, trigger


def _compaction_signals(records: list[dict[str, Any]]) -> tuple[int | None, str | None]:
    """Human turns strictly after the last compaction (None if never compacted), and its trigger."""
    last_idx, trigger = _last_compaction(records)
    if last_idx is None:
        return None, trigger
    turns = sum(
        1 for rec in records[last_idx + 1 :] if rec.get("type") == "user" and _is_human_turn(rec)
    )
    return turns, trigger


def _files_modified(records: list[dict[str, Any]]) -> set[str]:
    """Files modified, via file-history-snapshots."""
    return {
        file_id
        for record in records
        if record.get("type") == "file-history-snapshot" and (file_id := record.get("fileId", ""))
    }


def _languages(asst_msgs: list[dict[str, Any]]) -> dict[str, int]:
    """Languages from file extensions in tool_use Read/Write/Edit."""
    langs: dict[str, int] = defaultdict(int)
    for block in _blocks(asst_msgs, "tool_use"):
        inp = block.get("input", {})
        fpath = inp.get("file_path", inp.get("path", ""))
        if not fpath:
            continue
        lang = _LANG_MAP.get(Path(fpath).suffix.lstrip(".").lower())
        if lang:
            langs[lang] += 1
    return langs


def _response_times(user_msgs: list[dict[str, Any]]) -> list[float]:
    """Gaps in seconds between consecutive *human* turns.

    `user_msgs` is every type=="user" record, but ~90% of those are synthetic:
    a tool_result is delivered as a user-role message. Timing those measured
    tool latency, not the human, and inflated the interruption count roughly
    10x (verified 2026-07-20 over 6 transcripts). Human turns only.
    """
    times = sorted(_human_turn_times(user_msgs))
    deltas = ((later - earlier).total_seconds() for earlier, later in pairwise(times))
    return [delta for delta in deltas if 1 < delta < 7200]  # ignore tiny/huge gaps


def _bash_antipatterns(asst_msgs: list[dict[str, Any]]) -> int:
    return sum(
        1
        for block in _blocks(asst_msgs, "tool_use")
        if block.get("name") == "Bash"
        and _SHELL_ANTIPATTERNS.search(block.get("input", {}).get("command", ""))
    )


def _skill_invocations(
    user_msgs: list[dict[str, Any]], asst_msgs: list[dict[str, Any]]
) -> list[str]:
    """Skills invoked: typed `/skill-name` text first, then Skill tool calls.

    The regex only sees typed /slash text, so skills invoked through the Skill
    tool (including auto-triggered ones) are picked up from the tool calls.
    """
    invocations: list[str] = []
    for record in user_msgs:
        txt = _TAGGED_SPAN.sub("", _user_text(record))
        invocations.extend(re.findall(r"(?:^|\s)/([a-z][a-z0-9-]+)", txt))
    for block in _blocks(asst_msgs, "tool_use"):
        if block.get("name") == "Skill" and (name := block.get("input", {}).get("skill")):
            invocations.append(name)
    return invocations


def _friction_labels(user_msgs: list[dict[str, Any]]) -> list[str]:
    return [
        match.strip()[:200]
        for record in user_msgs
        for match in re.findall(r"FRICTION:\s*(.+?)(?:\n|$)", _user_text(record))
    ]


class _SkillTurns:
    """Which skill, if any, the current turn belongs to.

    The invocation record is followed by a user message carrying the expanded
    skill prompt — that is consumed as part of the same turn rather than
    resetting. Tool results (blank text) continue the turn.
    """

    def __init__(self) -> None:
        self.current: str | None = None
        self._expansion_pending = False

    def see_user(self, txt: str) -> None:
        if not txt.strip():
            return  # tool results — same turn continues
        cmd = re.search(r"<command-name>/([\w-]+)</command-name>", txt)
        if cmd:
            self.current = cmd.group(1)
            self._expansion_pending = True
            return
        stripped = _TAGGED_SPAN.sub("", txt).strip()
        if not stripped:
            return
        if self._expansion_pending:
            self._expansion_pending = False
            return
        slash = re.match(r"/([a-z][a-z0-9_-]+)", stripped)
        self.current = slash.group(1) if slash else None


# Skill runs. The same rules as librarian's session parser, split up here for the
# complexity gate. Both write `skill_runs` to the one store, and a writer that lacked
# it would blank the column (INSERT OR REPLACE).
_SKILL_EXPANSION = "Base directory for this skill"
_SLASH_COMMAND = re.compile(r"<command-name>/([\w:.-]+)</command-name>")

SKILL_ORIGIN_USER = "user"
SKILL_ORIGIN_MODEL = "model"


def _names_skill(prompt: str, skill: str) -> bool:
    """True when a prompt names the skill as a slash command (`/name` or `/plugin:name`)."""
    short = re.escape(skill.rsplit(":", 1)[-1])
    return bool(re.search(rf"(?:^|\s)/(?:[\w-]+:)?{short}(?![\w-])", prompt))


def _failed_tool_calls(records: list[dict[str, Any]]) -> set[str]:
    """Ids of the tool calls whose result came back as an error."""
    failed: set[str] = set()
    for record in records:
        content = record.get("message", {}).get("content")
        if record.get("type") != "user" or not isinstance(content, list):
            continue
        failed.update(
            block["tool_use_id"]
            for block in content
            if isinstance(block, dict)
            and block.get("type") == "tool_result"
            and block.get("is_error")
            and block.get("tool_use_id")
        )
    return failed


def _skill_calls(content: object) -> Iterator[tuple[str | None, str]]:
    """(call id, skill name) for each `Skill` tool call in an assistant message."""
    if not isinstance(content, list):
        return
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            name = block.get("input", {}).get("skill")
            if block.get("name") == "Skill" and name:
                yield block.get("id"), name


@dataclass
class _SkillRunCounter:
    """Walks a transcript in order and counts skill runs by who started them."""

    failed: set[str]
    runs: dict[str, dict[str, int]] = field(default_factory=dict)
    typed: str | None = None  # a slash command still waiting for its expansion
    prompt: str = ""  # the human turn being answered
    seen: set[str] = field(default_factory=set)

    def add(self, name: str, origin: str) -> None:
        counts = self.runs.setdefault(name, {SKILL_ORIGIN_USER: 0, SKILL_ORIGIN_MODEL: 0})
        counts[origin] += 1

    def human_turn(self, record: dict[str, Any]) -> None:
        txt = _text(record.get("message", {}).get("content"))
        if record.get("invokedSkill") or txt.lstrip().startswith(_SKILL_EXPANSION):
            # A Skill tool call's expansion names the call it belongs to; that run is
            # counted from the tool call itself.
            if self.typed and not record.get("sourceToolUseID"):
                self.add(self.typed, SKILL_ORIGIN_USER)
            self.typed = None
            return
        command = _SLASH_COMMAND.search(txt)
        if command:
            self.typed = command.group(1)
            return
        if record.get("isMeta") or record.get("isCompactSummary"):
            return
        stripped = _TAGGED_SPAN.sub("", txt).strip()
        if stripped:
            self.prompt = stripped
            self.typed = None

    def assistant_turn(self, content: object) -> None:
        for call_id, name in _skill_calls(content):
            if call_id in self.seen or call_id in self.failed:
                continue
            if call_id:
                self.seen.add(call_id)
            named = _names_skill(self.prompt, name)
            self.add(name, SKILL_ORIGIN_USER if named else SKILL_ORIGIN_MODEL)


def _skill_runs(records: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Count the skills a session actually ran: {name: {"user": n, "model": n}}.

    A run is one of two things in a transcript:
      - a `Skill` tool call that did not come back as an error. It is user-started
        when the prompt it answers names the skill as `/name`, model-started otherwise.
      - a typed slash command (`<command-name>/name</command-name>`) followed by the
        skill's expanded prompt. Always user-started. The expansion is what tells a
        skill from a built-in command: `/model` and `/compact` have none.

    `skill_invocations` (below, in parse_session) is not this: it matches any `/word`
    in a prompt, so it counts file paths and skills merely mentioned.

    Text inside tagged blocks (pasted content, reminders) and compaction summaries is
    not the user's prompt, so a skill named only there counts as model-started.
    """
    counter = _SkillRunCounter(failed=_failed_tool_calls(records))
    for record in records:
        rtype = record.get("type")
        if rtype == "user" and _is_human_turn(record):
            counter.human_turn(record)
        elif rtype == "assistant":
            counter.assistant_turn(record.get("message", {}).get("content"))
    return counter.runs


def _skill_costs(records: list[dict[str, Any]]) -> dict[str, float]:
    """Assistant cost between a slash invocation and the next real user prompt,
    attributed to that skill."""
    costs: dict[str, float] = defaultdict(float)
    turns = _SkillTurns()
    for record in records:
        rtype = record.get("type")
        if rtype == "user":
            turns.see_user(_user_text(record))
        elif rtype == "assistant" and turns.current:
            costs[turns.current] += _usage_cost(record.get("message", {}).get("usage", {}))
    return costs


# A gap between two records longer than this counts as this long: the session sat idle.
# 30 minutes, as in claude-code-karma. Measured here on 2026-12-26 over 22.8k transcripts:
# 99.9% of gaps between consecutive records are under 11 minutes, 526 are over 10 minutes and
# 137 over 30, so the cap changes only the long idle stretches whichever of 10-30 is chosen.
ACTIVE_IDLE_CAP_MINUTES = 30


def _active_minutes(records: list[dict[str, Any]]) -> float | None:
    """Minutes between consecutive timestamped records, each gap capped, in file order.

    `duration_minutes` is first to last user record, so a session left open overnight reads
    as hundreds of minutes. None when fewer than two records carry a timestamp.
    """
    times = [t for r in records if (t := _parse_timestamp(r)) is not None]
    if len(times) < 2:
        return None
    cap = ACTIVE_IDLE_CAP_MINUTES * 60
    seconds = sum(min(max((b - a).total_seconds(), 0.0), cap) for a, b in pairwise(times))
    return round(seconds / 60, 1)


# check_grade values (#212). Positive proof only: a message saying the tests pass never
# raises a session above `claimed`. `externally_verified` (CI passed on the session's PR) is
# set when reading, by joining the PR (telemetry.check_grade), not here.
CHECK_SELF = "self_checked"
CHECK_CLAIMED = "claimed"
CHECK_NONE = "none"
CHECK_NO_EDITS = "n/a"

# Commands that count as a check. A check run through a subagent, or a target not listed
# (`make all`), is not recognised. A recognised check shows that one ran and passed, not
# that it covered the change.
_CHECK_COMMANDS = frozenset(
    {
        "pytest",
        "ruff",
        "mypy",
        "pyright",
        "pre-commit",
        "make test",
        "make lint",
        "make check",
        "make gate",
        "npm test",
        "npm run test",
        "pnpm test",
        "yarn test",
    }
)
_PASS_CLAIM = re.compile(
    r"\b(tests?|checks?|lint|ruff|mypy|pytest|suite)\b[^.\n]{0,40}"
    r"\b(pass|passes|passed|passing|green|clean)\b",
    re.IGNORECASE,
)


def _is_check(tool_input: object) -> bool:
    tokens = _sequence_tokens("Bash", tool_input)
    return any(t.removeprefix("Bash:") in _CHECK_COMMANDS for t in tokens)


def _check_grade(records: list[dict[str, Any]]) -> str:
    """Did a check run and pass after the session's last edit?

    `self_checked`: a check command (`_CHECK_COMMANDS`) ran after the last edit and its
    result was not an error. `claimed`: no such check, but an assistant message after the
    last edit says tests or checks pass. `none`: edits and neither. `n/a`: no edits.
    """
    last_edit: int | None = None
    for idx, record in enumerate(records):
        if record.get("type") == "assistant" and any(
            b.get("name") in _EDIT_TOOLS for b in _blocks([record], "tool_use")
        ):
            last_edit = idx
    if last_edit is None:
        return CHECK_NO_EDITS
    after = records[last_edit:]
    checks = {
        b.get("id")
        for b in _blocks([r for r in after if r.get("type") == "assistant"], "tool_use")
        if b.get("name") == "Bash" and _is_check(b.get("input"))
    }
    checks.discard(None)
    for block in _blocks([r for r in after if r.get("type") == "user"], "tool_result"):
        if block.get("tool_use_id") in checks and not block.get("is_error"):
            return CHECK_SELF
    claimed = any(
        _PASS_CLAIM.search(_text(r.get("message", {}).get("content")))
        for r in after
        if r.get("type") == "assistant"
    )
    return CHECK_CLAIMED if claimed else CHECK_NONE


def _read_edit_ratio(tool_counts: dict[str, int]) -> float | None:
    """Reads per edit; should be > 1 (understand before changing). None with no edits."""
    edit_calls = sum(tool_counts.get(name, 0) for name in ("Edit", "Write", "MultiEdit"))
    return round(tool_counts.get("Read", 0) / edit_calls, 2) if edit_calls > 0 else None


def parse_session(path: Path) -> dict[str, Any] | None:
    """Parse a single JSONL session file into a stats dict."""
    records = _load_records(path)
    user_msgs = [r for r in records if r.get("type") == "user"]
    asst_msgs = [r for r in records if r.get("type") == "assistant"]
    user_times = [t for r in user_msgs if (t := _parse_timestamp(r)) is not None]
    if not user_times:
        return None

    start, end = min(user_times), max(user_times)
    tool_counts, tool_sequence = _tool_usage(asst_msgs)
    agent_spawns = _agent_spawns(asst_msgs)
    tool_errors = _tool_error_counts(user_msgs)
    usage = _usage_totals(asst_msgs)
    turns_since_last_compact, compact_trigger = _compaction_signals(records)
    response_times = _response_times(user_msgs)
    friction_labels = _friction_labels(user_msgs)

    return {
        "session_id": path.stem,
        "project_path": str(records[0].get("cwd", "")) if records else "",
        # Repo attribution from every cwd, not just the launch dir -- see
        # _session_repos. JSON {repo: record_count}; {} when the session never
        # left the workspace root.
        "session_repos": _session_repos(records),
        "branch": _main_branch_of_work(asst_msgs),
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "duration_minutes": round((end - start).total_seconds() / 60, 1),
        "active_minutes": _active_minutes(records),
        "check_grade": _check_grade(records),
        # Human turns only. `user_msgs` is ~92% tool_result records (measured
        # 2026-07-20, n=3869 over 60 transcripts), so len(user_msgs) reported
        # roughly 12x the real prompt count and made msgs_per_day meaningless.
        "user_message_count": sum(1 for r in user_msgs if _is_human_turn(r)),
        "assistant_message_count": len(asst_msgs),
        "tool_counts": dict(tool_counts),
        "tool_errors": dict(tool_errors),
        "languages": dict(_languages(asst_msgs)),
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
        "cost_units": round(usage.cost_units, 1),
        "max_context": usage.max_context,
        "context_bucket_cost": {k: round(v, 1) for k, v in usage.context_bucket_cost.items()},
        "cost_events": usage.cost_events,
        "compact_count": _compact_count(records),
        "skill_costs": {k: round(v, 1) for k, v in _skill_costs(records).items()},
        "is_subagent": False,
        "parent_session_id": None,
        # Subagent type name, e.g. "Explore" / "akira-scan". Emitted per-record by CLI
        # 2.1.201+; transcripts written by older builds carry no attribution at all and
        # leave this None (see SUBAGENT_ATTRIBUTION_CLI in factstore).
        "attribution_agent": _first_value(records, "attributionAgent"),
        "models": dict(usage.model_counts),
        "model_costs": {k: round(v, 1) for k, v in usage.model_costs.items()},
        "model_output_tokens": dict(usage.model_tokens),
        "model_tokens_buckets": usage.model_buckets,
        "primary_model": usage.primary_model,
        "files_modified": len(_files_modified(records)),
        "first_prompt": _first_prompt(user_msgs),
        "user_response_times": response_times,
        # A human turn arriving <5s after the previous one, i.e. too fast to be a
        # considered reply. Still a heuristic, but calibrated -- over human-only turns
        # the gap median is ~226s and only 3.8% fall under 5s (measured 2026-07-20,
        # n=157), so the threshold isolates a real tail rather than splitting the bulk
        # of the distribution.
        "user_interruptions": sum(1 for t in response_times if t < 5),
        "message_hours": [t.hour for t in user_times],  # UTC
        "uses_task_agent": tool_counts.get("Task", 0) > 0,
        # CE / PE signals
        "bash_antipatterns": _bash_antipatterns(asst_msgs),
        "skill_invocations": _skill_invocations(user_msgs, asst_msgs),
        # Verbosity signal.
        "output_tokens_per_msg": (
            round(usage.output_tokens / len(asst_msgs), 1) if asst_msgs else 0.0
        ),
        "read_edit_ratio": _read_edit_ratio(tool_counts),
        # user_rejected errors on Bash (hook-triggered rejections)
        "hook_blocks": tool_errors.get("user_rejected", 0),
        # Long session without TodoWrite (planning discipline)
        "has_todo_write": tool_counts.get("TodoWrite", 0) > 0,
        "agent_spawns": agent_spawns,
        "agent_calls": len(agent_spawns),
        "agent_calls_model_set": sum(1 for a in agent_spawns if a.get("model")),
        "tool_sequence": tool_sequence,
        "skill_runs": _skill_runs(records),
        "friction_labels": friction_labels,
        "friction_label_count": len(friction_labels),
        # Surface the session ran on (e.g. "claude-vscode"). Constant per session/CLI
        # launch. None on transcripts predating this field — see factstore.NULLABLE_COLUMNS.
        "entrypoint": _first_value(records, "entrypoint"),
        "turns_since_last_compact": turns_since_last_compact,
        "compact_trigger": compact_trigger,
    }


# ---------------------------------------------------------------------------
# Session notes parsing (cord / no-JSONL environments)
# ---------------------------------------------------------------------------


def split_sections(text: str) -> dict[str, str]:
    """Split markdown into a dict of {section_title: body} by ## headers."""
    sections: dict[str, str] = {}
    current_key: str | None = None
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current_key is not None:
                sections[current_key] = "\n".join(lines).strip()
            current_key = line[3:].strip()
            lines = []
        else:
            lines.append(line)
    if current_key is not None:
        sections[current_key] = "\n".join(lines).strip()
    return sections


def extract_field(text: str, field: str) -> str:
    """Extract value from '- **Field**: value' markdown format."""
    for line in text.splitlines():
        if f"**{field}**:" in line:
            parts = line.split(":", 1)
            if len(parts) > 1:
                return parts[1].strip()
    return ""


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split YAML front-matter from markdown body.

    Returns (frontmatter_dict, body_text). If no front-matter, returns ({}, text).
    """
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    fm_raw = text[3:end].strip()
    body = text[end + 4 :].lstrip("\n")
    fm: dict[str, Any] = {}
    for line in fm_raw.splitlines():
        if ":" in line:
            key, _, val = line.partition(":")
            key = key.strip()
            val = val.strip()
            # Parse simple lists: [a, b, c]
            if val.startswith("[") and val.endswith("]"):
                inner = val[1:-1].strip()
                fm[key] = [v.strip().strip("'\"") for v in inner.split(",")] if inner else []
            elif val in ("true", "false"):
                fm[key] = val == "true"
            elif val.lstrip("-").isdigit():
                fm[key] = int(val)
            elif val == "~" or val == "":
                fm[key] = None
            else:
                fm[key] = val
    return fm, body


# ---------------------------------------------------------------------------
# Raw-file scan: working directory and edited files per session
# ---------------------------------------------------------------------------

_EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def scan_session_files(projects_dir: Path) -> dict[str, dict[str, Any]]:
    """Per session, recover the working directory and the files it actually edited.

    A second pass over the raw files, because `parse_session` misses two things:
      - `project_path` reads `records[0]["cwd"]`, but the opening record usually
        omits `cwd`, so it comes back empty for most sessions.
      - `files_modified` counts `record["fileId"]` on file-history-snapshot records,
        but current transcripts nest paths under `snapshot.trackedFileBackups`, so
        it is 0 for every session.
    """
    found: dict[str, dict[str, Any]] = {}
    for jsonl in projects_dir.rglob("*.jsonl"):
        if "/subagents/" in str(jsonl):
            continue
        cwd = ""
        repos: dict[str, int] = {}
        edited: list[str] = []
        for line in jsonl.read_text(errors="replace").splitlines():
            if '"cwd"' not in line and '"tool_use"' not in line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("cwd"):
                if not cwd:
                    cwd = str(record["cwd"])
                repo_prefix = WORKSPACE_ROOT + "/"
                value = str(record["cwd"])
                if value.startswith(repo_prefix):
                    name = value[len(repo_prefix) :].split("/", 1)[0]
                    if name:
                        repos[name] = repos.get(name, 0) + 1
            for block in record.get("message", {}).get("content", []) or []:
                if (
                    isinstance(block, dict)
                    and block.get("type") == "tool_use"
                    and block.get("name") in _EDIT_TOOLS
                ):
                    path = block.get("input", {}).get("file_path", "")
                    if path:
                        edited.append(str(path))
        found[jsonl.stem] = {"cwd": cwd, "repos": repos, "edited_paths": edited}
    return found


# ---------------------------------------------------------------------------
# The ingestion boundary
# ---------------------------------------------------------------------------

# One parsed transcript: the keys `parse_session` returns. Ingestion reads these by
# name and treats every one as optional, so a trimmed dict is a valid SessionFacts.
SessionFacts = dict[str, Any]


class Transcripts(Protocol):
    """Where session transcripts come from. Ingestion depends on this, not on a format."""

    def sessions(self, root: Path) -> list[SessionFacts]:
        """One SessionFacts per top-level session under `root`."""
        ...

    def subagent_sessions(self, root: Path) -> list[SessionFacts]:
        """One SessionFacts per subagent transcript, with `parent_session_id` set."""
        ...

    def parse(self, path: Path) -> SessionFacts | None:
        """Parse one transcript file, or None when it holds no user turn."""
        ...

    def edited_files(self, root: Path) -> dict[str, dict[str, Any]]:
        """Per session id: `cwd`, `repos` and `edited_paths`."""
        ...


class ClaudeCodeTranscripts:
    """Claude Code's `~/.claude/projects` JSONL layout. The one implementation."""

    def sessions(self, root: Path) -> list[SessionFacts]:
        return iter_sessions(root)

    def subagent_sessions(self, root: Path) -> list[SessionFacts]:
        return iter_subagent_sessions(root)

    def parse(self, path: Path) -> SessionFacts | None:
        return parse_session(path)

    def edited_files(self, root: Path) -> dict[str, dict[str, Any]]:
        return scan_session_files(root)

"""Session fact table: one row per Claude Code session, replaced in place on re-ingest.

This is a projection, not an event log. `upsert()` is `INSERT OR REPLACE` on
`session_id`, so re-parsing a transcript overwrites the stored row and the earlier
value is not kept. The store accumulates sessions; it does not version them.

Two adapters feed it — `from_jsonl()` for the July-forward telemetry era and
`from_notes()` for the Apr-Jun session-note archive — so trend charts are
recomputed from stored history rather than re-derived from an ever-shrinking
JSONL scan (local retention is ~5 days).

Costs are recorded as `cost_units` (input-price-relative, per `sessions._usage_cost`):
the weights are model-blind, so they are not dollars. From 2026-12-26 a row also carries
per-model token buckets and `cost_usd` priced from librarian's table (`telemetry.pricing`);
rows stored before have only `cost_units`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import structlog

from telemetry.automated import automated_kind

log = structlog.get_logger(__name__)

# Cross-era columns: both adapters must fill these, and a row is rejected without
# them. Era-specific columns live in NULLABLE_COLUMNS and stay None outside their era.
FACT_COLUMNS: dict[str, type] = {
    "session_id": str,
    "date": str,
    "project": str,
    "era": str,
    "regime": str,
    "source_path": str,
    "input_tokens": int,
    "output_tokens": int,
    "cache_read_tokens": int,
    "cache_write_tokens": int,
    "cost_units": float,
    "compacted": bool,
    "is_meta": bool,
}

NULLABLE_COLUMNS: dict[str, type] = {
    "max_context": int,
    "primary_model": str,
    "duration_min": float,
    "files_modified": int,
    "skill_costs": str,  # JSON object
    "models": str,  # JSON object
    "tool_counts": str,  # JSON object
    # Friction (2026-07-20). Parsed since the JSONL era but never stored, so a
    # re-parse backfills these to 2026-07-15 -- no new regime, the measurement
    # apparatus is unchanged and only the stored projection widened.
    "tool_errors": str,  # JSON object: error-kind -> count
    "tool_error_count": int,  # total is_error tool results
    "user_interruptions": int,
    "hook_blocks": int,
    # Subagent attribution (2026-07-20). Subagent transcripts were always parsed
    # (parser.iter_subagent_sessions) but never stored, so a re-parse backfills
    # this -- no new regime, same apparatus, only the stored projection widened.
    # JSON object: {"by_agent": {name -> {cost, output_tokens, n}},
    #               "by_model": {model -> {cost, output_tokens, n}}}.
    # `by_agent` keys are subagent-type names, plus UNATTRIBUTED_AGENT for
    # transcripts predating SUBAGENT_ATTRIBUTION_CLI. NULL on parent rows.
    "subagent_costs": str,
    # Session shape (2026-07-20). Human turns per session -- the denominator for
    # "am I running one long session or ten cold starts". Backfills to the July
    # boundary from retained transcripts; same apparatus, no new regime.
    "human_turns": int,
    # Repo attribution (2026-07-20). JSON {repo: record_count} from every `cwd` in
    # the transcript, not just the launch dir -- see parser._session_repos. The
    # `project` column holds the launch dir, which is the bare workspace root for
    # 86% of July sessions and names no repo; this column resolves a repo for 87%
    # of transcripts. Backfills from retained JSONL, same apparatus, no new regime.
    # {} means the session never left the root (genuinely repo-less, not missing).
    "session_repos": str,
    # Usage observability (2026-07-24). Three new signals extracted from parent
    # sessions: friction labels (user-reported), session intent (heuristic),
    # and agent spawns (from Agent tool_use blocks). Backfills to July boundary.
    "friction_label_count": int,
    "session_intent": str,  # "scoping" | "execution" | "brief-execution" | "meta" | "unknown"
    "agent_spawns": str,  # JSON list of {type, description, model}
    # Surface/client segmentation (2026-07-28). Which Claude surface produced the
    # session (e.g. "claude-vscode"). None pre-July (no telemetry) and on any
    # transcript predating the entrypoint field. Open string, not a closed enum --
    # local data has only ever observed one value; see GUA-43 plan Open Question 1.
    "surface": str,
    # Compaction signals (2026-07-29). Deadline-bound: session JSONL rotates in
    # ~5 days so these must be extracted before rotation or history is lost.
    # turns_since_last_compact: human turns from the last compact_boundary to
    #   session end; None when the session never compacted.
    # compact_trigger: "auto" | "manual" from compactMetadata.trigger on the
    #   compact_boundary record; None when no compact or trigger field absent.
    # Backfills to July boundary on re-parse -- no new regime, same apparatus.
    "turns_since_last_compact": int,
    "compact_trigger": str,
    # Failure attribution + bash antipatterns (LIB-57, 2026-08-01). Classification
    # must happen at parse time inside _to_fact_from_jsonl(): the parser reduces
    # raw tool_result error text to an error_kind count dict and discards the raw
    # text, so attribution cannot be recovered post-hoc from an existing row.
    # Backfill therefore requires re-parsing retained JSONL, not an in-place
    # UPDATE -- same ~15-day retention ceiling as every other backfilled column.
    # errors_code/env/tool/unknown are per-session counts (sum to tool_error_count);
    # bash_antipatterns mirrors the parser's own count (session["bash_antipatterns"]).
    "errors_code": int,
    "errors_env": int,
    "errors_tool": int,
    "errors_unknown": int,
    "bash_antipatterns": int,
    # Agent fan-out, tool order and skill runs. librarian writes the same four columns to the
    # same store.
    "agent_calls": int,
    "agent_calls_model_set": int,  # of those, calls passing an explicit `model`
    "tool_sequence": str,  # JSON list of steps in call order; Bash as `Bash:git add`
    # {skill: {"user": n, "model": n}}: every run and who started it. "{}" means the
    # transcript was read and no skill ran; NULL means it was never read for this.
    # librarian writes the same column; counts are complete from catalogue.SKILL_RUNS_SINCE.
    "skill_runs": str,
    # The git branch most of the session's assistant turns ran on (2026-12-26, #207). Only
    # guacamayo writes it. NULL for the note era and for sessions whose transcript was gone
    # before the column existed; the oldest filled row is from 2026-10-02.
    "branch": str,
    # Cost per model in USD (2026-12-26, #211). Only guacamayo writes these. NULL on every row
    # stored before; transcripts are kept about 5 days, so older rows cannot be repriced and
    # keep `cost_units` only. The series breaks at the first row with buckets.
    # {model: {input, output, cache_read, cache_write_5m, cache_write_1h}} token counts.
    "model_tokens_buckets": str,
    # Priced from librarian's table at ingest (telemetry.pricing). NULL unless every model in
    # the session was priced.
    "cost_usd": float,
    "unpriced_models": str,  # JSON list of model ids the table does not list
    "cost_coverage": str,  # "priced" | "partial" | "none"
    # Minutes between consecutive records, each gap capped at ACTIVE_IDLE_CAP_MINUTES
    # (2026-12-26, #212). `duration_min` is wall clock. NULL on rows stored before.
    "active_min": float,
    # Did a check run and pass after the last edit (#212): "self_checked" | "claimed" |
    # "none" | "n/a". "externally_verified" is never stored; it is read from the PR join.
    "check_grade": str,
}

# `attributionAgent` (the subagent-type name) is emitted only by CLI 2.1.201+.
# Transcripts from older builds carry no name, so their spend is real but
# unattributable -- bucketed under UNATTRIBUTED_AGENT rather than dropped, so the
# panel's per-agent shares never silently understate total subagent cost.
SUBAGENT_ATTRIBUTION_CLI = "2.1.201"
# Approximate calendar date of the CLI 2.1.201 rollout — used by dashboard.py to
# compute a recent-window unattributed share that excludes the permanent pre-2.1.201
# historical backlog.  Pre-2.1.201 transcripts structurally cannot carry attribution
# regardless of agent naming, so measuring the GUA-45 acceptance criterion (<30%
# unattributed) against the all-time cumulative table would make the criterion
# unfalsifiable.  This date is the natural window boundary.
SUBAGENT_ATTRIBUTION_SINCE = "2026-07-15"
UNATTRIBUTED_AGENT = "unattributed"

ALL_COLUMNS = {**FACT_COLUMNS, **NULLABLE_COLUMNS}

ERA_NOTE = "note"
ERA_JSONL = "jsonl"

# Instrumentation regimes (Q0): the setup in force is the independent variable,
# not noise to normalise away. Hand-authored — Ramsey owns this table, code only
# joins on it. Dates are inclusive start, exclusive end; None = open-ended.
#
# The 2026-04-22 boundary is empirical, not a guess (verified 2026-07-19): daily
# compaction is exactly 0% every day through 04-21 and exactly 100% every day
# from 04-26, with a gap between. That is two logging mechanisms, not a change in
# how Ramsey worked —
#   migrated-jsonl: 45 of 56 rows are `claude-*` notes migrated from JSONL, which
#                   never recorded compaction at all -> structural 0%.
#   note-hook:      all 238 rows are hook-written notes, and the hook only fired
#                   ON compaction -> structural 100%.
# Merging them under one regime would have produced a 0->100% "trend" that is
# purely an artifact of the logger changing.
REGIMES: list[tuple[str, str | None, str]] = [
    ("2026-04-10", "2026-04-22", "migrated-jsonl"),
    ("2026-04-22", "2026-07-15", "note-hook"),
    ("2026-07-15", "2026-07-17", "telemetry-v1"),
    ("2026-07-17", None, "session-hygiene-v1"),
]

REGIME_UNCLASSIFIED = "unclassified"


def regime_for(date: str) -> str:
    """Look up the instrumentation regime covering `date` (YYYY-MM-DD).

    Unmapped dates return "unclassified" and are still rendered — never dropped.
    """
    for start, end, name in REGIMES:
        if date >= start and (end is None or date < end):
            return name
    return REGIME_UNCLASSIFIED


# ---------------------------------------------------------------------------
# Failure attribution (LIB-57)
# ---------------------------------------------------------------------------

# Ported from the step-9 lookup table in
# ~/.claude/skills/workflow-insights/SKILL.md (deterministic over error_kind,
# the count-dict key the parser already emits in tool_errors). `transient` vs
# `code` cannot be distinguished at the signal level -- the parser carries no
# retry-sequence data -- so both fold into `code` per the v1 note there.
# `user_rejected` is a hook block (tool-side rejection), not a code/env failure.
ERROR_CATEGORY_CODE = "code"
ERROR_CATEGORY_ENV = "env"
ERROR_CATEGORY_TOOL = "tool"
ERROR_CATEGORY_UNKNOWN = "unknown"

_ERROR_KIND_CATEGORY: dict[str, str] = {
    "user_rejected": ERROR_CATEGORY_TOOL,
    "permission_denied": ERROR_CATEGORY_ENV,
    "command_failed": ERROR_CATEGORY_CODE,
    "file_not_found": ERROR_CATEGORY_CODE,
    "file_too_large": ERROR_CATEGORY_ENV,
    "edit_failed": ERROR_CATEGORY_CODE,
    "other": ERROR_CATEGORY_UNKNOWN,
    # Table expansion: these eight kinds are emitted by the parser's
    # _ERROR_PATTERNS but had no category, so 39% of failures (571 of 1464 as of
    # 2026-08-18) fell to `unknown` -- including the two most actionable kinds.
    # A high unknown rate is the documented signal to widen this table.
    "read_before_write": ERROR_CATEGORY_CODE,
    "stale_read": ERROR_CATEGORY_CODE,
    "invalid_tool_input": ERROR_CATEGORY_CODE,
    "blocked_by_hook": ERROR_CATEGORY_TOOL,
    "cancelled": ERROR_CATEGORY_TOOL,
    "skill_not_invocable": ERROR_CATEGORY_TOOL,
    # A directory passed where a file was expected is the caller's mistake.
    "is_a_directory": ERROR_CATEGORY_CODE,
    "transient_classifier": ERROR_CATEGORY_ENV,
    "subagent_limit": ERROR_CATEGORY_ENV,
    "lock_contention": ERROR_CATEGORY_ENV,
    "tool_unavailable": ERROR_CATEGORY_ENV,
    "missing_binary": ERROR_CATEGORY_ENV,
    "skill_not_found": ERROR_CATEGORY_CODE,
    "invalid_tool_output": ERROR_CATEGORY_CODE,
    "api_error": ERROR_CATEGORY_ENV,
}


def classify_error_kind(error_kind: str) -> str:
    """Map a parser `error_kind` name to its failure-attribution category.

    Unknown/unrecognised kinds fall to `errors_unknown` -- never force-fit into
    code/env/tool. A high unknown rate is a signal the lookup table needs
    expansion, not a bug to silently paper over.
    """
    return _ERROR_KIND_CATEGORY.get(error_kind, ERROR_CATEGORY_UNKNOWN)


def attribute_errors(tool_errors: dict[str, int]) -> dict[str, int]:
    """Roll a session's `tool_errors` count dict up into the four categories."""
    totals = {
        ERROR_CATEGORY_CODE: 0,
        ERROR_CATEGORY_ENV: 0,
        ERROR_CATEGORY_TOOL: 0,
        ERROR_CATEGORY_UNKNOWN: 0,
    }
    for error_kind, count in tool_errors.items():
        totals[classify_error_kind(error_kind)] += count
    return totals


# ---------------------------------------------------------------------------
# Meta-session classification (Q4)
# ---------------------------------------------------------------------------

# Config/tooling targets: a file under one of these is meta-work, not product work.
_META_FILE_PATTERN = re.compile(r"(/\.claude/|/\.vscode/|/dotfiles/|/\.github/)", re.IGNORECASE)


_EDIT_TOOL_NAMES = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def classify_intent(session: dict[str, Any]) -> str:
    """Heuristic session intent: what the session was *doing*.

    Returns "execution", "brief-execution", "scoping", or "unknown". "meta"
    is handled by classify_meta and takes precedence in from_jsonl.

    NOTE: session["files_modified"] is always 0 due to a known parser gap
    (parse_session reads record["fileId"] from file-history-snapshot records
    but current transcripts nest paths under snapshot.trackedFileBackups).
    We derive the edit count directly from tool_counts instead, matching what
    _edit_counts() does for the factstore row.
    """
    skills = session.get("skill_invocations") or []
    human_turns = session.get("user_message_count", 0) or 0
    read_edit_ratio = session.get("read_edit_ratio")

    # Derive actual edit count from tool_counts — session["files_modified"] is
    # always 0 for JSONL-era sessions (parser reads a stale field).
    tool_counts: dict[str, int] = session.get("tool_counts") or {}
    edit_count = sum(tool_counts.get(name, 0) for name in _EDIT_TOOL_NAMES)

    # Execution: any skill invoked, or substantive edits with enough turns for
    # back-and-forth direction.
    if skills or (edit_count >= 1 and human_turns >= 3):
        return "execution"

    # Brief-execution: low turn count but real file work happened. These are
    # focused delegate sessions (e.g. "fix this one thing") — execution-shaped
    # output, not a conversation.
    if edit_count >= 2 and human_turns < 3:
        return "brief-execution"

    # Scoping: reading/discussing with minimal writes — planning or review.
    if (
        human_turns >= 2
        and not skills
        and edit_count <= 1
        and (read_edit_ratio is None or read_edit_ratio > 3)
    ):
        return "scoping"

    return "unknown"


def classify_meta(row: dict[str, Any]) -> bool:
    """Research Disconfirming section 1: meta-sessions depress median size
    independently of any hygiene rule. Separate series, never pooled.

    Classified on **what the session edited**, not where it was launched: `cwd` is
    the launch directory, and Ramsey drives many repos from `~/workspace`, so a
    path-based rule labels genuine product work (executing an `ai-project-template`
    plan from the workspace root) as meta. A 15-session hand-check put that version
    at ~8/15 against the plan's 13/15 gate.

    A session is meta when it changed nothing, or when every file it changed was
    config/tooling (`.claude/`, `.vscode/`, dotfiles).
    """
    edited: list[str] = row.get("edited_paths") or []
    if not edited:
        # No edits at all — nothing product-shaped happened.
        return row.get("files_modified", 0) == 0
    return all(_META_FILE_PATTERN.search(p) for p in edited)


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


class SchemaError(ValueError):
    """A fact row is missing a cross-era column or has a wrong-typed value."""


def validate_row(row: dict[str, Any]) -> dict[str, Any]:
    """Return a normalised row, or raise SchemaError.

    Cross-era columns must be present and non-null; nullable columns default to
    None. Unknown keys are dropped so adapters can pass through richer dicts.
    """
    out: dict[str, Any] = {}
    for col, typ in FACT_COLUMNS.items():
        if col not in row or row[col] is None:
            raise SchemaError(f"missing cross-era column: {col}")
        value = row[col]
        if typ is bool:
            value = bool(value)
        elif typ is float:
            value = float(value)
        elif typ is int:
            value = int(value)
        elif not isinstance(value, str):
            value = str(value)
        out[col] = value
    for col, typ in NULLABLE_COLUMNS.items():
        value = row.get(col)
        if value is None:
            out[col] = None
        elif typ is float:
            out[col] = float(value)
        elif typ is int:
            out[col] = int(value)
        else:
            out[col] = value if isinstance(value, str) else json.dumps(value)
    return out


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

_SQL_TYPES = {str: "TEXT", int: "INTEGER", float: "REAL", bool: "INTEGER"}


def _connect(store: Path) -> sqlite3.Connection:
    store.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(store)
    cols = ", ".join(f"{name} {_SQL_TYPES[typ]}" for name, typ in ALL_COLUMNS.items())
    conn.execute(f"CREATE TABLE IF NOT EXISTS sessions ({cols}, PRIMARY KEY (session_id))")
    _add_missing_columns(conn)
    return conn


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Widen an existing table when ALL_COLUMNS grows.

    CREATE TABLE IF NOT EXISTS is a no-op on an existing store, so a new column
    would silently never appear. Added columns are NULL for every prior row --
    re-running the adapter over retained JSONL is what fills them.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    for name, typ in ALL_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {name} {_SQL_TYPES[typ]}")
            log.info("factstore.column_added", column=name)
    conn.commit()


def upsert(rows: list[dict[str, Any]], store: Path) -> int:
    """Idempotent on session_id. Returns rows written.

    Re-running an adapter over the same corpus replaces rows in place rather than
    appending duplicates, so `--facts` is safe to schedule. Only the columns named here are
    written: librarian fills the same table, and a column of its own keeps its value.
    """
    validated = [validate_row(r) for r in rows]
    if not validated:
        return 0
    names = list(ALL_COLUMNS)
    placeholders = ", ".join("?" for _ in names)
    updates = ", ".join(f"{n} = excluded.{n}" for n in names if n != "session_id")
    sql = (
        f"INSERT INTO sessions ({', '.join(names)}) VALUES ({placeholders}) "
        f"ON CONFLICT(session_id) DO UPDATE SET {updates}"
    )
    conn = _connect(store)
    try:
        conn.executemany(sql, [tuple(r[n] for n in names) for r in validated])
        conn.commit()
    finally:
        conn.close()
    log.info("factstore.upsert", rows=len(validated), store=str(store))
    return len(validated)


def read_all(store: Path, *, include_automated: bool = False) -> list[dict[str, Any]]:
    """Read the fact rows back as a list of dicts, oldest first.

    Sessions no person ran (review driver, sweep, eval, temp directory) are left out. This
    is the one place that does it, so every signal and tile agrees. Pass
    `include_automated` only to count them or to check that capture is running.
    """
    if not store.exists():
        return []
    conn = _connect(store)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM sessions ORDER BY date, session_id").fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for row in rows:
        rec = dict(row)
        for col in ("compacted", "is_meta"):
            rec[col] = bool(rec[col])
        if include_automated or automated_kind(rec) is None:
            out.append(rec)
    return out


# ---------------------------------------------------------------------------
# Review findings (LIB-50)
# ---------------------------------------------------------------------------
#
# An additive projection of guacamayo/.claude/docs/review-findings.jsonl onto a
# queryable SQLite table. The JSONL write path is CANONICAL and is owned by the
# review orchestrators (/code-review, /workflow-review); the dashboard's
# parse_findings() reads it directly. This table is a read-side projection for
# structured queries (count by repo, category, severity) — it does NOT replace
# either path.
#
# Schema design decision (LIB-50): the table is a METRICS PROJECTION, not the
# full canonical finding. The nested fields defined in finding-schema.md
# (claim.observation, claim.failure_scenario, claim.impact,
# recommendation.action, recommendation.description, recommendation.tradeoffs)
# are the narrative substance of a finding and are NOT stored here. Reasons:
#
#   1. The 7 existing JSONL rows predate any convention to emit those fields;
#      they would all land as NULL — a wide table of nulls with no backfill path.
#   2. Populating them requires orchestrator changes outside this issue's scope.
#   3. The JSONL already carries the full narrative; storing it here would be a
#      second copy with no query benefit (free-text fields are not filterable).
#
# The flat JSONL fields map to the nested finding-schema.md structure as follows:
#
#   JSONL flat key       <- finding-schema.md nested path
#   ─────────────────────────────────────────────────────
#   id                   <- id
#   source               <- source
#   date                 <- date (emission date, not location date)
#   session_id           <- (flat, optional FK to sessions.session_id)
#   repo                 <- (flat, not in schema; added by orchestrator)
#   issue                <- (flat, e.g. "GUA-45"; not in schema; orchestrator)
#   file                 <- location.file
#   lines                <- location.lines
#   symbols              <- location.symbols  (JSON array → TEXT)
#   title                <- claim.title
#   category             <- (flat; reporter-native taxonomy tag)
#   merge_impact         <- severity.merge_impact
#   evidence_state       <- evidence.state
#   review_type          <- (flat; "workflow-review" | "code-review" etc.)
#
# Omitted nested fields (not in JSONL, not in this table):
#   claim.observation, claim.failure_scenario, claim.impact
#   recommendation.action, recommendation.description, recommendation.tradeoffs
#   severity.source_native, evidence.basis, communication.comment_type
#
# These live in the JSONL. Query this table for metrics; read the JSONL for narrative.

FINDING_COLUMNS: dict[str, type] = {
    "finding_uid": str,  # sha1(id|date|repo|file|title) — see _finding_uid()
    "id": str,  # e.g. "AK-001" — per-run label, NOT unique across runs
    "source": str,  # "akira-scan" | "sanyi" | "workflow-review" | ...
    "date": str,  # YYYY-MM-DD emission date
    "session_id": str,  # nullable FK → sessions.session_id (NULL for pre-GUA-63 rows)
    "repo": str,  # target repo name, e.g. "librarian"
    "issue": str,  # associated issue, e.g. "GUA-45" (empty string when absent)
    "file": str,  # location.file — path relative to repo root
    "lines": str,  # location.lines — "42" or "42-48" (text, not parsed)
    "symbols": str,  # location.symbols — JSON array, e.g. '["fn_name"]'
    "title": str,  # claim.title — one-line summary
    "category": str,  # reporter-native category tag, e.g. "resource-leak"
    "merge_impact": str,  # "blocker" | "important" | "question" | "suggestion" | "nit"
    "evidence_state": str,  # "verified" | "supported" | "hypothesis" | "question"
    "review_type": str,  # "workflow-review" | "code-review" | ...
}

_FINDING_SQL_TYPES = {str: "TEXT"}


def _finding_uid(row: dict[str, Any]) -> str:
    """Stable identity for a finding across review runs.

    `id` alone is NOT unique: reporters restart their counters every run, so
    "CR-001" names a different finding in each review. Keying the table on `id`
    made every run's findings overwrite the previous run's — 125 JSONL rows
    collapsed to 44 in the DB, silently, since GUA-63. The composite below was
    verified distinct across all 125 production rows.

    `date` and `repo` separate runs; `file` and `title` separate two findings
    that share an id within one run's reporter output.
    """
    parts = [str(row.get(k) or "") for k in ("id", "date", "repo", "file", "title")]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def _connect_findings(store: Path) -> sqlite3.Connection:
    """Open (or create) the store and ensure the findings table exists."""
    store.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(store)
    cols = ", ".join(f"{name} {_FINDING_SQL_TYPES[typ]}" for name, typ in FINDING_COLUMNS.items())
    _migrate_findings_pk(conn)
    conn.execute(f"CREATE TABLE IF NOT EXISTS findings ({cols}, PRIMARY KEY (finding_uid))")
    _add_missing_finding_columns(conn)
    return conn


def _migrate_findings_pk(conn: sqlite3.Connection) -> None:
    """Rebuild a legacy findings table keyed on `id` onto `finding_uid`.

    `CREATE TABLE IF NOT EXISTS` cannot change a primary key, and ALTER TABLE
    cannot add one, so an existing table has to be rebuilt. Rows already in the
    old table are carried over with their uid computed — that recovers nothing
    the old key destroyed (those writes are gone), but it keeps the surviving
    rows and lets the next JSONL upsert restore the full history.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    if not existing or "finding_uid" in existing:
        return  # no table yet, or already migrated

    conn.row_factory = sqlite3.Row
    carried = [dict(r) for r in conn.execute("SELECT * FROM findings")]
    conn.row_factory = None

    conn.execute("ALTER TABLE findings RENAME TO findings_old")
    cols = ", ".join(f"{name} {_FINDING_SQL_TYPES[typ]}" for name, typ in FINDING_COLUMNS.items())
    conn.execute(f"CREATE TABLE findings ({cols}, PRIMARY KEY (finding_uid))")

    if carried:
        names = list(FINDING_COLUMNS)
        placeholders = ", ".join("?" for _ in names)
        for row in carried:
            row["finding_uid"] = _finding_uid(row)
        conn.executemany(
            f"INSERT OR REPLACE INTO findings ({', '.join(names)}) VALUES ({placeholders})",
            [tuple(row.get(n) for n in names) for row in carried],
        )

    conn.execute("DROP TABLE findings_old")
    conn.commit()
    log.info("factstore.findings_pk_migrated", carried_rows=len(carried))


def _add_missing_finding_columns(conn: sqlite3.Connection) -> None:
    """Widen an existing findings table when FINDING_COLUMNS grows."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    for name, typ in FINDING_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {name} {_FINDING_SQL_TYPES[typ]}")
            log.info("factstore.finding_column_added", column=name)
    conn.commit()


def upsert_findings(rows: list[dict[str, Any]], store: Path) -> int:
    """Idempotent on finding_uid. Returns rows written.

    Re-running over the same JSONL replaces rows in place rather than
    appending duplicates, so this is safe to schedule alongside --facts.

    Keyed on finding_uid, not id: see _finding_uid() for why id collapses runs.
    """
    if not rows:
        return 0
    names = list(FINDING_COLUMNS)
    rows = [r if r.get("finding_uid") else {**r, "finding_uid": _finding_uid(r)} for r in rows]
    placeholders = ", ".join("?" for _ in names)
    sql = f"INSERT OR REPLACE INTO findings ({', '.join(names)}) VALUES ({placeholders})"
    values = []
    for row in rows:
        values.append(tuple(row.get(n) for n in names))
    conn = _connect_findings(store)
    try:
        conn.executemany(sql, values)
        conn.commit()
    finally:
        conn.close()
    log.info("factstore.upsert_findings", rows=len(values), store=str(store))
    return len(values)


def read_findings(store: Path) -> list[dict[str, Any]]:
    """Read every findings row back as a list of dicts, ordered by date and id.

    Rows without a finding_uid are skipped. SQLite allows NULL in a text primary key, so
    a writer that does not know the column (librarian's copy, until 2026-12-17) adds a
    new copy of every finding on each run. On 2026-12-17 the live store held 196 findings
    and 3,287 such copies, every one of them also present under its uid.
    """
    if not store.exists():
        return []
    conn = _connect_findings(store)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM findings WHERE finding_uid IS NOT NULL ORDER BY date, id"
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def from_findings_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read review-findings JSONL and return a list of finding dicts for upsert.

    Maps the flat JSONL fields to FINDING_COLUMNS. Fields absent from a row
    default to None (session_id, lines, symbols) or empty string (issue).

    Nested-to-flat mapping — JSONL is already flat; this adapter documents the
    correspondence to finding-schema.md's nested structure:
      JSONL key       <- schema path
      file            <- location.file
      lines           <- location.lines
      symbols         <- location.symbols (JSON array serialised as text)
      title           <- claim.title
      merge_impact    <- severity.merge_impact
      evidence_state  <- evidence.state

    Narrative fields (claim.observation, claim.failure_scenario, claim.impact,
    recommendation.*) are absent from the JSONL and therefore absent from this
    table. This table is a metrics projection; the JSONL is the source of truth
    for finding content.

    Malformed lines are skipped with a warning, matching parse_findings() in
    dashboard.py (which owns the dashboard read path and is not touched here).
    """
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            log.warning("factstore.findings_parse_error", line=i, path=str(path))
            continue
        symbols = raw.get("symbols")
        row: dict[str, Any] = {
            "id": raw.get("id", ""),
            "source": raw.get("source", ""),
            "date": raw.get("date", ""),
            "session_id": raw.get("session_id"),  # nullable — pre-GUA-63 rows have none
            "repo": raw.get("repo", ""),
            "issue": raw.get("issue") or "",
            "file": raw.get("file", ""),
            "lines": raw.get("lines") or "",
            "symbols": json.dumps(symbols) if isinstance(symbols, list) else (symbols or "[]"),
            "title": raw.get("title", ""),
            "category": raw.get("category", ""),
            "merge_impact": raw.get("merge_impact", ""),
            "evidence_state": raw.get("evidence_state", ""),
            "review_type": raw.get("review_type", ""),
        }
        row["finding_uid"] = _finding_uid(row)
        rows.append(row)
    log.info("factstore.from_findings_jsonl", rows=len(rows), path=str(path))
    return rows


# ---------------------------------------------------------------------------
# Experiment verdicts (LIB-58)
# ---------------------------------------------------------------------------
#
# Append-only, unlike `sessions` (which is keyed and replaced on re-upsert):
# every insights run that scores an experiment appends a new row, so verdict
# *history* is queryable (LIB-58 acceptance criterion "verdict history queryable
# and rendered as a per-experiment trajectory"). There is no natural single-row
# identity to upsert against -- (experiment, date) is the ledger row's identity,
# but the verdict for that same row can legitimately change across runs as more
# session data accumulates, and overwriting would destroy the trajectory this
# table exists to capture.

EXPERIMENT_VERDICT_COLUMNS: dict[str, type] = {
    "experiment": str,  # ledger "Change" cell -- the experiment name
    "date": str,  # ledger hypothesis date (YYYY-MM-DD), NOT the run date
    "metric": str,  # raw typed-metric string, e.g. "ratio:foo above 80%"
    "verdict": str,  # confirmed | trending | inconclusive | failed
    "evidence": str,  # one-line human-readable justification
}

# Columns a row may leave empty. `versions` is the calculation version of each signal
# the metric reads, as `signals.versions_text` writes it (#195): empty for a metric with
# no scorable signal, and NULL on every row stored before 2026-12-24.
EXPERIMENT_VERDICT_OPTIONAL_COLUMNS: dict[str, type] = {
    "versions": str,
}

_VERDICT_SQL_TYPES = {str: "TEXT"}
_ALL_VERDICT_COLUMNS = {**EXPERIMENT_VERDICT_COLUMNS, **EXPERIMENT_VERDICT_OPTIONAL_COLUMNS}


def _connect_verdicts(store: Path) -> sqlite3.Connection:
    store.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(store)
    cols = ", ".join(
        f"{name} {_VERDICT_SQL_TYPES[typ]}" for name, typ in _ALL_VERDICT_COLUMNS.items()
    )
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS experiment_verdicts "
        f"({cols}, run_at TEXT NOT NULL, "
        f"PRIMARY KEY (experiment, date, run_at))"
    )
    _add_missing_verdict_columns(conn)
    return conn


def _add_missing_verdict_columns(conn: sqlite3.Connection) -> None:
    """Widen an existing experiment_verdicts table when its columns grow.

    Same rationale as `_add_missing_columns` for `sessions`: CREATE TABLE IF NOT
    EXISTS is a no-op on an existing store, so a new column would silently never
    appear otherwise.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(experiment_verdicts)")}
    for name, typ in _ALL_VERDICT_COLUMNS.items():
        if name not in existing:
            conn.execute(
                f"ALTER TABLE experiment_verdicts ADD COLUMN {name} {_VERDICT_SQL_TYPES[typ]}"
            )
            log.info("factstore.verdict_column_added", column=name)
    conn.commit()


def append_verdicts(rows: list[dict[str, Any]], store: Path, run_at: str) -> int:
    """Append one verdict row per experiment for this insights run.

    Unlike `upsert`, this never replaces prior rows -- `run_at` (an ISO timestamp
    supplied by the caller, not read from the clock here, so tests are
    deterministic) plus (experiment, date) forms the primary key, so re-running
    insights on the same day at a different time still records a distinct
    observation rather than clobbering the last one.
    """
    if not rows:
        return 0
    required = list(EXPERIMENT_VERDICT_COLUMNS)
    optional = list(EXPERIMENT_VERDICT_OPTIONAL_COLUMNS)
    names = required + optional
    values = []
    for row in rows:
        missing = [n for n in required if not row.get(n)]
        if missing:
            raise SchemaError(f"experiment verdict row missing: {', '.join(missing)}")
        values.append(
            (
                *(str(row[n]) for n in required),
                *(str(row[n]) if row.get(n) else None for n in optional),
                run_at,
            )
        )
    placeholders = ", ".join("?" for _ in names) + ", ?"
    sql = (
        f"INSERT OR REPLACE INTO experiment_verdicts ({', '.join(names)}, run_at) "
        f"VALUES ({placeholders})"
    )
    conn = _connect_verdicts(store)
    try:
        conn.executemany(sql, values)
        conn.commit()
    finally:
        conn.close()
    log.info("factstore.append_verdicts", rows=len(values), store=str(store))
    return len(values)


def read_verdicts(store: Path) -> list[dict[str, Any]]:
    """Read every verdict row back, oldest first -- the trajectory order."""
    if not store.exists():
        return []
    conn = _connect_verdicts(store)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM experiment_verdicts ORDER BY experiment, date, run_at"
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]

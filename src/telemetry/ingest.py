"""Ingestion: turn transcripts and session notes into session-fact rows.

Two adapters feed the fact table in `telemetry.factstore`: `from_jsonl()` for the
July-forward telemetry era and `from_notes()` for the Apr-Jun session-note archive.
They build rows; the store validates and writes them. Nothing here opens the database.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import structlog

from telemetry.factstore import (
    ERA_JSONL,
    ERA_NOTE,
    ERROR_CATEGORY_CODE,
    ERROR_CATEGORY_ENV,
    ERROR_CATEGORY_TOOL,
    ERROR_CATEGORY_UNKNOWN,
    UNATTRIBUTED_AGENT,
    attribute_errors,
    classify_intent,
    classify_meta,
    regime_for,
)
from telemetry.pricing import price_fact_row
from telemetry.sessions import (
    COST_CACHE_READ,
    COST_CACHE_WRITE,
    COST_INPUT,
    COST_OUTPUT,
    ClaudeCodeTranscripts,
    Transcripts,
    extract_field,
    parse_frontmatter,
    split_sections,
)

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Adapter: JSONL (July-forward)
# ---------------------------------------------------------------------------


def _edit_counts(session: dict[str, Any]) -> int:
    """Files-modified proxy from Edit/Write/MultiEdit tool calls.

    `parse_session`'s own `files_modified` reads `record["fileId"]` on
    file-history-snapshot records, but the current transcript format nests paths
    under `snapshot.trackedFileBackups`, so it returns 0 for every session. The
    parser is out of scope for this plan (consume, don't refactor), so the
    classifier derives the signal here instead of trusting that field.
    """
    counts = session.get("tool_counts", {}) or {}
    return sum(counts.get(name, 0) for name in ("Edit", "Write", "MultiEdit", "NotebookEdit"))


def _to_fact_from_jsonl(session: dict[str, Any], source_path: str) -> dict[str, Any]:
    date = str(session.get("start_time", ""))[:10]
    errors: dict[str, int] = session.get("tool_errors", {}) or {}
    # Failure attribution must happen here, at parse time: the parser reduces
    # raw tool_result error text to this error_kind count dict and discards the
    # raw text, so the mapping cannot be recovered post-hoc from a stored row.
    attributed = attribute_errors(errors)
    row: dict[str, Any] = {
        "session_id": session["session_id"],
        "date": date,
        "project": session.get("project_path") or "",
        "era": ERA_JSONL,
        "regime": regime_for(date),
        "source_path": source_path,
        "input_tokens": session.get("input_tokens", 0),
        "output_tokens": session.get("output_tokens", 0),
        "cache_read_tokens": session.get("cache_read_tokens", 0),
        "cache_write_tokens": session.get("cache_write_tokens", 0),
        "cost_units": session.get("cost_units", 0.0),
        "compacted": session.get("compact_count", 0) > 0,
        "max_context": session.get("max_context"),
        "primary_model": session.get("primary_model"),
        "duration_min": session.get("duration_minutes"),
        "files_modified": _edit_counts(session),
        "skill_costs": json.dumps(session.get("skill_costs", {})),
        "models": json.dumps(session.get("models", {})),
        "tool_counts": json.dumps(session.get("tool_counts", {})),
        "tool_errors": json.dumps(errors),
        "tool_error_count": sum(errors.values()),
        "user_interruptions": session.get("user_interruptions"),
        "human_turns": session.get("user_message_count"),
        "hook_blocks": errors.get("user_rejected", 0),
        "session_repos": json.dumps(session.get("session_repos", {})),
        "surface": session.get("entrypoint"),
        "turns_since_last_compact": session.get("turns_since_last_compact"),
        "compact_trigger": session.get("compact_trigger"),
        "errors_code": attributed[ERROR_CATEGORY_CODE],
        "errors_env": attributed[ERROR_CATEGORY_ENV],
        "errors_tool": attributed[ERROR_CATEGORY_TOOL],
        "errors_unknown": attributed[ERROR_CATEGORY_UNKNOWN],
        "bash_antipatterns": session.get("bash_antipatterns", 0),
        "agent_calls": session.get("agent_calls"),
        "agent_calls_model_set": session.get("agent_calls_model_set"),
        "tool_sequence": (
            json.dumps(session["tool_sequence"])
            if session.get("tool_sequence") is not None
            else None
        ),
        "skill_runs": json.dumps(session.get("skill_runs", {}), sort_keys=True),
        "branch": session.get("branch"),
        "active_min": session.get("active_minutes"),
        "check_grade": session.get("check_grade"),
    }
    buckets = session.get("model_tokens_buckets")
    if buckets is not None:
        row.update(price_fact_row(buckets))
    row["is_meta"] = classify_meta({**row, "edited_paths": session.get("edited_paths", [])})
    return row


def _subagent_costs_by_parent(projects_dir: Path, source: Transcripts) -> dict[str, dict[str, Any]]:
    """Roll subagent transcripts up onto the parent session that spawned them.

    Subagent spend belongs to the parent's session row: a subagent has no user
    turns of its own, so storing it as a standalone session would inflate session
    counts and halve per-session medians. Each parent gets one nested breakdown,
    by subagent-type name and by model.

    For pre-2.1.201 transcripts lacking ``attribution_agent``, a best-effort
    enrichment matches unattributed children to the parent's ``agent_spawns``
    by spawn order when the counts match exactly.
    """
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for sub in source.subagent_sessions(projects_dir):
        parent = sub.get("parent_session_id")
        if not parent:
            continue
        children_by_parent.setdefault(parent, []).append(sub)

    parent_spawns: dict[str, list[dict[str, str | None]]] = {}
    for parent_id, children in children_by_parent.items():
        has_unattributed = any(not c.get("attribution_agent") for c in children)
        if not has_unattributed:
            continue
        for project_dir in projects_dir.iterdir():
            if not project_dir.is_dir():
                continue
            parent_jsonl = project_dir / f"{parent_id}.jsonl"
            if parent_jsonl.exists():
                parent_session = source.parse(parent_jsonl)
                if parent_session:
                    parent_spawns[parent_id] = parent_session.get("agent_spawns", [])
                break

    for parent_id, children in children_by_parent.items():
        spawns = parent_spawns.get(parent_id, [])
        unattributed = [c for c in children if not c.get("attribution_agent")]
        if spawns and len(unattributed) == len(spawns):
            unattributed.sort(key=lambda c: c.get("start_time", ""))
            for child, spawn in zip(unattributed, spawns, strict=False):
                child["attribution_agent"] = spawn.get("type") or "general-purpose"

    by_parent: dict[str, dict[str, dict[str, Any]]] = {}
    for parent_id, children in children_by_parent.items():
        buckets = by_parent.setdefault(parent_id, {"by_agent": {}, "by_model": {}})
        for sub in children:
            agent = sub.get("attribution_agent") or UNATTRIBUTED_AGENT
            entry = buckets["by_agent"].setdefault(agent, {"cost": 0.0, "output_tokens": 0, "n": 0})
            entry["cost"] += sub.get("cost_units", 0.0)
            entry["output_tokens"] += sub.get("output_tokens", 0)
            entry["n"] += 1

            for model, cost in (sub.get("model_costs") or {}).items():
                slot = buckets["by_model"].setdefault(
                    model, {"cost": 0.0, "output_tokens": 0, "n": 0}
                )
                slot["cost"] += cost
                slot["output_tokens"] += (sub.get("model_output_tokens") or {}).get(model, 0)
                slot["n"] += 1

    for buckets in by_parent.values():
        for group in buckets.values():
            for slot in group.values():
                slot["cost"] = round(slot["cost"], 1)
    return by_parent


def from_jsonl(projects_dir: Path, source: Transcripts | None = None) -> list[dict[str, Any]]:
    """Map parsed sessions onto fact rows (era="jsonl").

    `source` is where transcripts come from; Claude Code's JSONL is the default and
    the only implementation.
    """
    source = source or ClaudeCodeTranscripts()
    scanned = source.edited_files(projects_dir)
    sub_costs = _subagent_costs_by_parent(projects_dir, source)
    rows: list[dict[str, Any]] = []
    for session in source.sessions(projects_dir):
        extra = scanned.get(session["session_id"], {})
        if not session.get("project_path"):
            session["project_path"] = extra.get("cwd", "")
        if not session.get("session_repos"):
            session["session_repos"] = extra.get("repos", {})
        session["edited_paths"] = extra.get("edited_paths", [])
        row = _to_fact_from_jsonl(session, str(projects_dir))
        costs = sub_costs.get(session["session_id"])
        row["subagent_costs"] = json.dumps(costs) if costs else None
        flc = session.get("friction_label_count", 0)
        row["friction_label_count"] = flc if flc else None
        intent = classify_intent(session)
        row["session_intent"] = "meta" if row["is_meta"] else intent
        spawns = session.get("agent_spawns")
        row["agent_spawns"] = json.dumps(spawns) if spawns else None
        rows.append(row)
    log.info(
        "factstore.from_jsonl",
        rows=len(rows),
        with_subagents=sum(1 for r in rows if r["subagent_costs"]),
        projects_dir=str(projects_dir),
    )
    return rows


# ---------------------------------------------------------------------------
# Adapter: session notes (Apr-Jun)
# ---------------------------------------------------------------------------

# Hook-written notes carry a prose hotspot line. Two variants exist:
#   full     — input= output= cache_read= cache_write=   (235 notes)
#   degraded — input= output= bash_antipatterns=          (17 notes, no cache data)
# Counts may include comma thousands separators.
_NUM = r"([\d,]+)"
HOTSPOT = re.compile(rf"input={_NUM}\s+output={_NUM}(?:\s+cache_read={_NUM}\s+cache_write={_NUM})?")

# NOTE: `total_tokens` frontmatter is NEVER mapped to max_context — it is not a
# context measurement. In `claude-` migrated notes it does not even equal
# input+output (13 of 45 disagree, verified 2026-07-19), so it is left unread.


def _int(raw: str | None) -> int:
    return int(raw.replace(",", "")) if raw else 0


def _cost_units(inp: int, out: int, cache_read: int, cache_write: int) -> float:
    """Same weighting July uses, so costs are methodologically identical across eras."""
    return round(
        inp * COST_INPUT
        + cache_write * COST_CACHE_WRITE
        + cache_read * COST_CACHE_READ
        + out * COST_OUTPUT,
        1,
    )


def _fm_int(fm: dict[str, Any], key: str) -> int:
    value = fm.get(key)
    return int(value) if isinstance(value, int) else 0


def _note_to_fact(path: Path) -> dict[str, Any] | None:
    """Parse one session note into a fact row via whichever path it supports.

    Path A — frontmatter-first: `claude-*.md` JSONL-migrated notes carry token
    counts, cost and model in YAML. These are the only pre-July rows with model
    attribution.
    Path B — hotspot-prose: hook-written `YYYY-MM-DDTHHMM.md` notes carry the
    counts in a body line instead.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    fm, body = parse_frontmatter(text)
    date = str(fm.get("date") or path.stem[:10])
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return None

    primary_model = None
    if fm.get("input_tokens") is not None or fm.get("output_tokens") is not None:
        # Path A — frontmatter carries the counts directly.
        inp = _fm_int(fm, "input_tokens")
        out = _fm_int(fm, "output_tokens")
        cache_read = _fm_int(fm, "cache_read_tokens")
        cache_write = _fm_int(fm, "cache_write_tokens")
        model = fm.get("primary_model") or fm.get("model")
        primary_model = str(model) if model else None
    else:
        # Path B — regex the prose hotspot line.
        match = HOTSPOT.search(body)
        if not match:
            return None
        inp = _int(match.group(1))
        out = _int(match.group(2))
        cache_read = _int(match.group(3))
        cache_write = _int(match.group(4))

    # Frontmatter `compacted:` is authoritative. The prose line is a fallback for
    # notes predating that field — and it must read the VALUE, not the label:
    # "- **Compacted**: unknown" is not evidence of a compaction.
    compacted = fm.get("compacted")
    if compacted is None:
        prose = extract_field(split_sections(body).get("Metadata", ""), "Compacted")
        compacted = prose.lower().startswith("yes")
    compacted = bool(compacted)
    files_touched = fm.get("files_touched")
    duration = fm.get("duration_min")

    row: dict[str, Any] = {
        "session_id": fm.get("session_id") or path.stem,
        "date": date,
        "project": str(fm.get("project") or ""),
        "era": ERA_NOTE,
        "regime": regime_for(date),
        "source_path": str(path),
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "cost_units": _cost_units(inp, out, cache_read, cache_write),
        "compacted": compacted,
        # max_context is unknowable for this era and must stay null.
        "max_context": None,
        "primary_model": primary_model,
        "duration_min": float(duration) if isinstance(duration, int | float) else None,
        "files_modified": files_touched if isinstance(files_touched, int) else None,
    }
    row["is_meta"] = classify_meta(row)
    return row


def from_notes(notes_dir: Path) -> list[dict[str, Any]]:
    """Map session notes onto fact rows (era="note").

    Notes carrying neither an input/output pair nor a hotspot line are skipped, not
    zero-filled. 76 `claude-*` notes have `total_tokens` + `cache_read_tokens` but no
    input/output split; since cost weights output at 5x input, splitting that total
    would fabricate the cost. The skipped count is logged so the gap stays visible.
    """
    rows: list[dict[str, Any]] = []
    skipped = 0
    for path in sorted(notes_dir.glob("*.md")):
        row = _note_to_fact(path)
        if row is None:
            skipped += 1
            continue
        rows.append(row)
    log.info("factstore.from_notes", rows=len(rows), skipped=skipped, notes_dir=str(notes_dir))
    return rows

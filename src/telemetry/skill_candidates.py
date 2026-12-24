"""Deterministic N-gram pattern detection for skill-candidate identification.

Reads ``tool_sequence`` rows from ``sessions.db`` (written by ``--facts`` here and
by librarian's cartographer) and counts how often each ordered sub-
sequence of steps appears across execution-intent sessions with no skill
invocation.  Bash steps carry the command (``Bash:git add``).

Reading, searching and unnamed shell calls are in nearly every session, so they are
dropped before counting: on 2026-12-17 bare tool names gave 874 patterns, led by
Bash→Bash→Bash.  ``top_candidates`` keeps the report short enough to act on.

A candidate must also be a procedure that changes files and does something a rule does
not already prescribe (retro 2026-12-24, F6b).  On that day 629 patterns passed, led by
``git add → git status → git diff``: the staging routine the global rules require of every
session.  So a pattern needs a Write or Edit step and one step that is neither an edit
nor a routine step (``ROUTINE_STEPS``).

The column is NULL for sessions parsed before it existed.  All such
rows are silently excluded — a resolver that returns ``None`` when the entire
population is NULL is unambiguous: it means "no data yet", not "no candidates".

Why ``tool_counts["Skill"]`` rather than ``skill_costs``
---------------------------------------------------------
Both columns record whether a skill ran, but ``tool_counts["Skill"]`` is a
raw tool-call count: zero means *no* skill was invoked at all, regardless of
which skill.  ``skill_costs`` keys are skill names — richer, but the question
here is binary (any invocation / none).  The choice is ``tool_counts`` so that
a session with skill invocations the costs dict missed still scores correctly.
(See plan refinement note §3.)
"""

from __future__ import annotations

import json
from collections import defaultdict
from itertools import groupby
from typing import Any

# Steps that say nothing about which procedure a session was following.
GENERIC_STEPS = frozenset(
    {"Bash", "Read", "Grep", "Glob", "ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate"}
)
# Steps that change a file.  A procedure with none is inspection, not work to package.
EDIT_STEPS = frozenset({"Write", "Edit", "NotebookEdit"})
# Steps the global rules prescribe for every change (stage, then show status and diff), and
# the `uv run` launcher, which names no command.  They may appear in a candidate but cannot
# be what makes it one.
ROUTINE_STEPS = frozenset({"Bash:git add", "Bash:git status", "Bash:git diff", "Bash:uv run"})
MIN_DISTINCT_STEPS = 3
# Sessions a pattern must appear in. 3 passed 179 patterns on 2026-12-24 even after the
# procedure filter; 5 passes 50. A pattern seen in fewer is not yet worth a skill.
MIN_SESSIONS = 5


def is_procedure(gram: tuple[str, ...]) -> bool:
    """True when *gram* edits a file and has a step that is neither an edit nor routine."""
    steps = set(gram)
    return bool(steps & EDIT_STEPS) and bool(steps - EDIT_STEPS - ROUTINE_STEPS)


MAX_CANDIDATES = 10


def detect_skill_candidates(
    sessions: list[dict[str, Any]],
    threshold: int = MIN_SESSIONS,
    min_n: int = 3,
    max_n: int = 5,
) -> dict[tuple[str, ...], list[str]]:
    """Return N-gram patterns appearing in at least *threshold* qualifying sessions.

    Generic steps are dropped and immediate repeats collapsed first; a pattern needs
    ``MIN_DISTINCT_STEPS`` different steps and must pass ``is_procedure``.  This is the
    full set: report ``top_candidates`` of it.

    Parameters
    ----------
    sessions:
        Rows from ``sessions.db`` as dicts.  Required keys: ``session_id``,
        ``session_intent``, ``tool_counts`` (JSON string or None),
        ``tool_sequence`` (JSON string or None).
    threshold:
        Minimum number of distinct qualifying sessions a pattern must appear in
        to be reported.  Default ``MIN_SESSIONS`` (5; it was 3 until 2026-12-24).
    min_n, max_n:
        Inclusive range of N-gram lengths to extract.  Default 3–5.

    Returns
    -------
    dict mapping (step, ...) tuples to sorted lists of session_id strings.
    Empty dict when no pattern crosses the threshold.  The caller should check
    whether *all* sessions had ``tool_sequence=NULL`` and return ``None`` from a
    signal resolver in that case (see ``_skill_candidate_count`` in signals.py).
    """
    # Filter to execution-intent sessions with tool_sequence populated and no
    # skill invocations.  Strict equality to "execution" excludes both "meta"
    # and "" / NULL (the large unlabelled bucket) — see plan R2 and test T6.
    candidates: list[dict[str, Any]] = []
    for s in sessions:
        if s.get("session_intent") != "execution":
            continue
        raw_seq = s.get("tool_sequence")
        if not raw_seq:
            # NULL or empty string — pre-migration row, silently skip (T7).
            continue
        try:
            tool_counts: dict[str, Any] = json.loads(s.get("tool_counts") or "{}")
        except (TypeError, ValueError):
            tool_counts = {}
        # Zero Skill calls means no skill was invoked in this session.
        if tool_counts.get("Skill", 0) != 0:
            continue
        candidates.append(s)

    # Accumulate N-gram → set of session IDs across all qualifying sessions.
    ngram_sessions: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for s in candidates:
        raw_seq = s["tool_sequence"]
        try:
            seq: list[str] = json.loads(raw_seq)
        except (TypeError, ValueError):
            continue
        if not isinstance(seq, list):
            continue
        # Rows written before 2026-12-17 may hold bare tool names; little of those survives.
        seq = [step for step, _ in groupby(t for t in seq if t not in GENERIC_STEPS)]
        sid = s.get("session_id", "")
        for n in range(min_n, max_n + 1):
            for i in range(len(seq) - n + 1):
                gram = tuple(seq[i : i + n])
                if len(set(gram)) >= MIN_DISTINCT_STEPS and is_procedure(gram):
                    ngram_sessions[gram].add(sid)

    # Return only patterns crossing the threshold, with sorted session lists for
    # deterministic output.
    return {gram: sorted(sids) for gram, sids in ngram_sessions.items() if len(sids) >= threshold}


def top_candidates(
    patterns: dict[tuple[str, ...], list[str]], limit: int = MAX_CANDIDATES
) -> list[tuple[tuple[str, ...], list[str]]]:
    """The *limit* most widespread patterns, one per procedure, most sessions first.

    Overlapping N-grams describe one procedure (add→status→diff, status→diff→add), so a
    pattern whose steps contain, or are contained in, those of a higher-ranked one is skipped.
    """
    ranked = sorted(patterns.items(), key=lambda kv: (-len(kv[1]), -len(kv[0]), kv[0]))
    chosen: list[tuple[tuple[str, ...], list[str]]] = []
    for gram, sids in ranked:
        if len(chosen) >= limit:
            break
        steps = set(gram)
        if not any(steps <= set(g) or steps >= set(g) for g, _ in chosen):
            chosen.append((gram, sids))
    return chosen

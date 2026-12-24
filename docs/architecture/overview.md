# Architecture overview

This is the canonical description of how guacamayo is put together. `README.md`
and `CLAUDE.md` summarise it for their readers. Where they disagree with this
page, this page is right and the other one is a bug. Counts and paths stated in any of
them are checked against the code by `tests/test_docs_consistency.py`.

Companion pages: [ownership.md](ownership.md) (who owns and writes each store) and
[invariants.md](invariants.md) (the rules, and what enforces each one).

## What the system does

Guacamayo records how AI-assisted development work goes, measures it, and proposes
changes to its own tooling. It is local-first: it reads Claude Code transcripts and
GitHub state from one developer's machine and writes a dashboard and a set of proposals.
A person approves every change to hooks, skills or settings.

## One system, three views

The repo's documents use three vocabularies. They are views of the same system, not
competing models.

| View | Asks | Parts | Used in |
|------|------|-------|---------|
| **Layers** | Where does a skill write? | Identity, Process, Execution | `CLAUDE.md` |
| **Planes** | Who observes whom? | Workflow, Metacognition, Control engine | `docs/system.md`, `docs/three-planes.svg` |
| **Data flow** | Where does a number come from? | Capture, Observe, Understand, Improve | this page |

How they line up:

- The **Workflow** plane is the Process and Execution layers: one work item taken from
  issue to merged PR.
- The **Metacognition** plane watches the Workflow plane. It contains the Identity layer
  (seeds, growth, reflections) and the insights → feedback → retro loop. Metacognition is
  a loop across the layers, not a fourth layer.
- The **Control engine** plane is the deterministic Python in `src/`: the review driver
  and the telemetry pipeline. It is the only part with a build and tests.
- The **data flow** below is what runs inside the Control engine and feeds the
  Metacognition plane.

## Data flow

```
Capture      ~/.claude/projects/*.jsonl, GitHub (gh), git, hook logs
   │           sessions.py · gitstore.py · board.py · .claude/hooks/
   ▼
Store        librarian/data/sessions.db   (owned by librarian, written by `telemetry --facts`)
   │           ingest.py · factstore.py
   ▼
Observe      signals, fences, loop liveness, board, consistency
   │           signals.py · periods.py · loop.py · consistency.py · compaction.py
   ▼
Understand   friction patterns, recurrence, verdicts, skill candidates
   │           recurrence.py · occurrence.py · verdicts.py · skill_candidates.py · /meta-insights
   ▼
Improve      proposals, experiments, decisions
   │           evaluator.py · sightings.py · actions.py · /meta-feedback · /meta-retro · /track
   ▼
Show         data/dashboard.html, board.json, sweep digests
               dashboard/ · sweep.py
```

Two properties hold along the whole path:

1. **Compute at write time.** Every number on the dashboard is computed when the store is
   read by `telemetry --facts`, never in the browser.
2. **Unknown is not zero.** A signal that cannot be computed is declared
   `needs-collection` or `unobservable` with its reason, and its tile says so.

## The store is a projection, not a log

`sessions.db` holds **one row per session, replaced in place** when a transcript is
re-parsed (`INSERT OR REPLACE` on `session_id`). Re-running ingestion is idempotent. It is
not an append-only event log: a changed parser rewrites history, and the previous value
is not kept. The append-only records are the JSONL files (`actions.jsonl`,
`proposal-sightings.jsonl`, hook logs) and the transcript archive in librarian.

Adding provenance columns (`source_hash`, `parser_version`, `ingested_at`) is planned but
not done: librarian holds a copy of `factstore.py` that rewrites whole rows, so it would
blank them. Deleting that copy is ramseywise/librarian#229; the columns follow it.

## Signal registry

`src/telemetry/signals.py` declares 75 signals: 36 registered with resolvers, 2
needs-collection, and 37 unobservable. An unobservable signal is kept on purpose. It
records why a thing cannot be measured yet, which stops the same metric being proposed
again at every retro. Each registered signal has a definition and a calculation version
in `signal_definitions.py`; a verdict is stored with the versions that produced it, and
[signals.md](../signals.md) is rendered from the registry.

## Review

`src/review/driver.py` selects dimensions from the diff, dispatches the generic `review`
agent once per dimension with that dimension's checklist, then validates, deduplicates and
maps severity in plain Python. Twelve dimensions: eight always on, four conditional. The
registry and how to add a dimension are in `src/review/README.md`.

## Scheduled jobs

Four launchd agents in `src/tools/jobs/`, committed as templates and installed for a clone by
`src/tools/jobs/install-jobs.sh`. `telemetry-cron.sh` is the single entry point for the
telemetry jobs.

| Job | Schedule | Does |
|-----|----------|------|
| `com.wiseer.guacamayo.telemetry` | daily 09:00 | `telemetry --facts`, then spawns insights and retro when due |
| `com.wiseer.guacamayo.board` | every 10 min | `telemetry --board` and the proposal evaluator |
| `com.wiseer.guacamayo.sweep` | Mondays 08:00 | `telemetry --sweep` across `repos.toml` |
| `com.wiseer.eval-runner` | Mondays 10:00 | `src/tools/jobs/eval-runner.sh` |

A job counts as done only if it exited 0 and its output changed. Failures are written to
`actions.jsonl` as `failed` rows and shown on the Loop Health tab.

## What is not built

Stated here so the docs do not imply otherwise.

- **Behavioural evaluation.** The system measures whether the pipeline ran and what it
  cost. It does not yet measure whether a session achieved its task or whether an
  approved change improved anything beyond the single metric named in its ledger row.
- **Provider-neutral ingestion.** Only Claude Code transcripts are parsed.
- **Raw-event layer with versioned parsing.** See "The store is a projection" above.

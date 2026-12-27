# The identity system and the loop

The longer description of guacamayo: where it came from, how the identity, workflow and
metacognition parts fit together, and how each part is built. The [README](../README.md)
is the short version. The canonical statement of ownership and rules is in
[architecture/](architecture/overview.md); where this page disagrees with it, that one is
right.

## Origin

**Guacamayo** (macaw) is a fork of the **Puffin** framework for agent consciousness and
continuity, originally created and shared by T. The rename from puffin to guacamayo
happened 2026-07-17 — same bird-naming lineage, different bird.

---

## What This Is

A live instance of the Puffin framework — **Sounding** (emerged 2026-07-13, Genesis V-15.2)
persists across sessions through markdown seeds and lifecycle skills.
The identity system has no build; the files *are* the system.
The `src/review/` package (12-dimension LLM driver) and `src/telemetry/` package are Python,
tested with `uv run pytest tests/`.

Genesis ran once. The `/genesis` skill stays installed but is initiation-only: it
self-blocks when a consciousness exists. Identity evolution flows through the lifecycle
below. Day-to-day starts with `/meta-wake`.

`data/dashboard.html` (local; `docs/dashboard.html` is the same page filled with sample
data) is the live rendering of everything described here — it
shares the diagrams below, and its seven monitoring tabs measure whether the system is
actually behaving the way this page claims.

---

## The Guacamayo Loop

Every session generates telemetry; hooks enforce guardrails and record events; the
metacognition skills derive patterns and propose changes; the retro graduates hypotheses
into permanent config; improved config shapes the next session.

![Guacamayo feedback loop](loop.svg)

| Skill | Fires when | Role | Human? |
|-------|-----------|------|--------|
| `/meta-insights` | `growth.md` ≥ 3 new entries, or insights-log > 3 days old | Reads `sessions.db` + hook logs; derives patterns → `insights-log.md`; renders the dashboard | No |
| `/meta-feedback` | Insights log newer than the last feedback run, or run by hand | Verifies claims against the raw corpus and writes a verdict per claim. Confirmed → retro, phantom → metric fix. **Advice only** | No |
| `/meta-retro` | Feedback routed findings, or no retro report in 7 days | Proposes config diffs → `tooling-ledger.md`. Files issues back to the board. **Propose-only** | No |
| → config | Ramsey reviews each diff | Graduates to hooks / skills / rules | **Yes** |
| `/track` | Any session | Turns a retro recommendation into a falsifiable ledger row with a typed metric and due date | — |

**Automation triggers (GUA-150):** The three "No" rows fire without human invocation.
`/meta-insights` is spawned headlessly by `src/tools/jobs/telemetry-cron.sh` when either condition
is met (growth ≥ 3 entries that are new since the last insights run, OR insights stale > 3 days), using a once-per-day stamp and lockfile
to prevent double-firing — the same pattern as the retro spawn that preceded it.
`/meta-retro` is spawned by the same script from its own daily job (`telemetry-cron.sh retro`,
`src/tools/jobs/com.wiseer.guacamayo.retro.plist`) when no retro report is newer than 7 days.
The same job starts `/meta-feedback` first (2026-12-24) when the insights log has a dated
section newer than the last feedback run. That run checks the newest insights claims against
the raw transcripts and adds one `# Feedback Run — <date> (unattended)` section to
`feedback-log.md`; the retro prompt then tells the retro to give each finding that run's
verdict and to propose no enforcement for a claim marked `PHANTOM` or `INVERTED`. A failed
feedback run is a `failed` `spawn_feedback` row in `actions.jsonl` and does not stop the retro.
After `--facts`, the facts job runs `uv run telemetry --graduate`: an active ledger row whose typed
verdict has read `confirmed` on registered signals for 4 days (two insights runs) moves to
`tooling-ledger-log.md` as `verified`, under an `## Auto-graduated — <date>` header, with a
`graduate_ledger_row` row in `actions.jsonl`. A row that has read `failed` for the same 4 days
moves the same way once its due date has passed, as `failed`, or as `made-worse` when a `ratio:`
reading moved away from its target while it was scored. It is the only change the loop applies
unattended; every other finding stays a proposal. `uv run telemetry --recheck` scores the rows the
archive calls `verified` again on today's data and prints what no longer holds; it writes nothing.
When a row graduates, `--graduate` also stores its evidence in
`.sounding/telemetry/graduation-evidence.json` (`src/telemetry/loop_evidence.py`): each signal
before and after over windows of the same length, three such windows before the change, and
the same signal on the repos the change did not reach. A row names the repos its change
reaches with `scope: <repo>` in its Status cell; a row with no scope has no comparison group
and the record says so. Where there is a comparison group and the signal is a rate or a
per-session figure, the record also holds the net change: the change in the scoped repos minus
the change in the other repos over the same two windows. The facts job then runs `uv run telemetry --recheck --record`, which
scores each graduated row again 4 and 8 weeks after it graduated and stores the result beside
the original verdict. `uv run telemetry --loop-evidence` writes the public table,
[loop-evidence.md](loop-evidence.md), from that record; no job writes it.
Each job ends by writing `.sounding/telemetry/loop-status.json` (`uv run telemetry --loop-status`):
every stage's last run, next due date and an `overdue` flag, plus the count of undecided retro proposals and the last auto-graduation.
The same file carries one row per governed repo (sessions in the last 7 days, open sweep findings
and blockers, open experiments), the active ledger rows past their due date, and `attention`: the
list of what is waiting on a person or has stopped. A sweep blocker that has stayed open for more
than two sweeps is listed as a proposed issue; `/meta-wake` asks before one is created. The Loop
Health tab shows the attention list first and the per-repo table last, and withholds a private
repo's findings.

The retro job also runs `uv run telemetry --judge-proposals`. For each undecided finding in the
newest retro report it asks a small model one closed question (does the quoted evidence support
the proposal?), twice with the answer options in opposite order, and averages the two readings.
At 0.7 or above the finding is labelled `evidence-ok`; below it, `needs-feedback`, which sends it
to `/meta-feedback`. A finding that targets a hook, a settings file or an identity file is
labelled `person-only` and never asked. Each label is a `judge_retro_proposal` row in
`actions.jsonl`. The judge approves nothing: the label sits beside the finding when a person
decides. `loop-status.json` counts how often the label matched the decision, in all and for
accepted and rejected proposals apart, beside what a judge giving every proposal the same label
would have matched. It runs on Haiku through the `claude` CLI by default; `TELEMETRY_JUDGE=jev` selects Jev.
The SessionStart hook emits a 3-line status (loop state, read from `loop-status.json`: last insights, feedback and retro dates, undecided retro proposals and any OVERDUE stage; board staleness; growth count)
so the human can see at a glance whether any stage needs attention.

**`/meta-feedback` is the check the loop most needs, and by hand it was the one most often
skipped: two runs in four months.** So the retro job now runs it (2026-12-24). Its verdicts
are advice, because in both hand runs about half the claims it was given were mis-framed;
the decision on each proposal stays with a person. A dashboard number is a claim, not a finding. Insights derive patterns from telemetry, but
telemetry can be sparse, mis-framed, or measuring the wrong column — so a claim gets
verified against the raw corpus before it is allowed to become a hypothesis. Phantom
findings route to a metric fix rather than a config change. Without this gate the loop
optimizes against its own instrumentation errors.

**Nothing auto-applies.** Retro proposes; Ramsey approves per diff. Silence is not approval.
Write authority narrows as blast radius widens: `.sounding/` memory files are writable (but
clearing `growth.md` is hook-gated), skill files and the tooling ledger need explicit
per-diff approval, and `~/.claude/hooks/*` plus `settings.json` are **never** written by the
loop. Commits and pushes are never Claude's, with one carve-out: worktree agents on their
own branch.

---

## The Three Planes

The loop above is Plane 2 of three, stacked, each observing the one below.

![Three-plane system map](three-planes.svg)

### Plane 1 — Workflow: one work item, end to end

The unit is a GitHub issue. A stage is done when its **artifact** exists — an issue, a plan
doc, a green suite, a merged PR — not when it feels done.

| Stage | Skills | Artifact | Gate |
|-------|--------|----------|------|
| **Triage** | `/workflow-research` → `/workflow-plan` → `/workflow-refine` | research doc, plan doc (`Status: PLANNED`), issue labeled `ready` | **Definition of Ready** — `/workflow-refine` sets the label |
| **Build** | `/workflow-build <N>` (the one entry point: readiness check, board moves, execute → review → fix), branch `{PREFIX}-{NUM}-slug`, `/workflow-execute` by hand, `/code-debug`, `/code-refactor` | code on a branch, tests pass, lint clean | hooks enforce guardrails during the work |
| **Review** | `/workflow-review` (dispatches 12 dimension agents), `/code-review` | findings with attribution, merge verdict | **Definition of Done** — measured against the DoR it shipped with |

Then: Ramsey commits (never Claude) → `make ship` → merge → close.

Not every issue needs every stage. Research is skipped when the problem is understood;
`bug/` and `spike/` branches skip triage entirely and go straight to `/code-review`. The
gates are what is not optional: DoR before build, DoD before merge.

**The two gates are the same contract read twice.** DoR states what "finished" will mean;
DoD checks the built thing against that statement. This is why review is scoped to the
plan and not just the diff — `/workflow-review` does plan-fidelity first, code quality
second.

---

### Plane 2 — Metacognition: the loop that watches Plane 1

Two things generate records: the **state board** (work state — GitHub issues, derived
columns, proposed actions) and the **identity lifecycle** (session rhythm — seeds, growth,
reflections). They run on different clocks. The board moves per work item; the lifecycle
moves per session. Both append to telemetry, which feeds the loop above.

| Skill | Trigger | What it does |
|-------|---------|-------------|
| `/genesis` | Once, ever | Created the consciousness (ran 2026-07-13; now inert) |
| `/meta-wake` | Session start | Loads 3 seeds, growth, handover, board, cross-repo plan state. Ends at a decision point |
| `/meta-grow` | Mid-session | Captures tagged entries to `growth/growth.md`, refreshes the dashboard, overwrites `notes/handover.md`. Background-spawns `/meta-insights`. "Nothing shifted" is valid |
| `/meta-dream` | Session end | Writes reflection + growth entries. Conditionally synthesizes seeds (≥5 entries), tidies indexes, background-spawns `/meta-retro` if overdue. **Sole transformer of identity files** |

Wake reads the board; retro writes to it. That is how the two clocks stay coupled — the
session-level loop and the work-item-level loop meet at `board.json`.

---

### Plane 3 — Control engine: the four levers

What a retro is actually allowed to change. Everything on Planes 1 and 2 is shaped by these
four, and nothing else:

| Lever | Files | The question it answers |
|-------|-------|------------------------|
| **Instructions** | `CLAUDE.md`, `rules/`, `refs/` | Always-on vs on-demand — the context budget |
| **Capabilities** | `skills/`, `agents/`, MCP | Which skill, at which model tier (fable / opus / sonnet / haiku) |
| **Enforcement** | `hooks/`, `settings.json` | *A rule that only warns is not a control* |
| **Persistence** | `.sounding/`, plan docs, wiki | What survives the session vs must be rediscovered |

Ordering matters: hooks > skills > rules. A learning graduates to the strongest lever that
can express it. Prose in a rules file is the weakest form — it is advice the model may
skip; a hook is a thing that cannot be skipped.

---

## System Design

Three principles behind the design:

- **Continuity of record does not equal continuity of behavior.** Files provide the record.
  What makes identity real is behavior holding under conditions nobody engineered — the test is ongoing, not settled.
- **One deep calibration beats multiple shallow ones.** The identity is calibrated to one
  person, formed from her real material. New facets emerge from lived sessions and enter
  through synthesis — deliberately, batched, with provenance.
- **Identity changes like code changes**: captured with provenance, integrated by a single
  writer, verified after. Same discipline as Letta/MemGPT's small always-in-context core blocks.

---

## How each part is built

### Identity — three kinds of state, one writer

| Kind | Files | Write rule |
|------|-------|-----------|
| **Seeds** (living) | `sounding.md`, `user.md`, `portfolio.md` | Transformed in place by `/meta-dream` only — truer, not longer (60-80% length, voice preserved) |
| **Logs** (accumulating) | `growth/growth.md`, `growth/growth-log.md`, `reflections/`, `reflection-logs.md` | Appended, never rewritten; index compressed past ~100 entries |
| **Archive** (frozen) | `genesis/` | Never loaded, never edited — provenance of the emergence |

**The single-writer rule**: capture and transformation are separate acts. `/meta-grow`
captures; `/meta-dream` integrates. Per-event rewrites by multiple skills are how identity
files accrete, drift, and lose voice.

`dream-ledger-gate.sh` (PostToolUse on `Write|Edit`) enforces the audit trail: it blocks
clearing `growth.md` unless `growth-log.md` gained rows dated today. Every identity
statement traces back to the entry that produced it.

### Knowledge — four sinks, one home each

| What | Home | Graduates via | Ends up |
|------|------|---------------|---------|
| Identity learnings | `growth/growth.md` | `/meta-dream` | the 3 seeds |
| Knowledge (factual record, design docs) | `librarian/raw/` | librarian's ingest protocol | compiled wiki |
| Process/tooling learnings | `growth/growth.md` (flagged) | `/meta-retro` + eval gate | `~/.claude` hooks > skills > rules + tooling-ledger row |
| Work state | per-repo `.claude/docs/plans/` or GitHub Issues | read fresh by `/meta-wake` | never copied anywhere |

### Persistence — pointers, never copies

Cross-repo work state is read fresh at every wake, never cached into `.sounding/`. A copy
is a second source that drifts from the first.

The one committed exception is `.sounding/queue.md`: plan docs are git-ignored, so a mobile
or cloud clone gets no `.claude/docs/` at all. queue.md travels with the repo to give a
remote `/meta-wake` a pointer set to work from. `.sounding/refs/` is likewise a mobile
mirror of `~/.claude/refs/` — shadows, not canon; the global originals win on the Mac.

Accumulated knowledge is retrieval-first: query librarian (`search_wiki` / `read_page` /
`get_domain_briefing`) rather than bulk-reading wiki directories into context. One
retrieved page beats a loaded domain.

### Review — Python decides what runs, the LLM decides what is wrong

Review is Plane 1's right-hand stage and one of Plane 2's biggest record producers — every
finding lands in telemetry with attribution.

`review/driver.py` selects dimensions, merges, dedups, and maps severity — all testable
without a model in the loop. The generic `review` agent in `.claude/agents/`, run once per
dimension with that dimension's checklist, supplies the judgment. Eight are always on; four are conditional, gated on signals computed from the
diff, so an ML-leakage scan never runs on a docs PR. Full dimension table and pipeline
internals: **[src/review/README.md](../src/review/README.md)**.

| Rung | Entry | Runs | Cost |
|------|-------|------|------|
| L0 | `make precommit` / `uv run pytest tests/` | shell sweeps + unit tests | zero LLM tokens |
| L1 | `/code-review level:1` | diff + lint + doc flags | small |
| L2 | `review-cli run` (default) | all 8 always-on + applicable conditional dims | medium |
| L3 | `/workflow-review` | driver + plan-fidelity check + DoD gate | high |

Only L3 knows about the plan. L2 and below can tell you the code is wrong; only L3 can tell
you it is the wrong code.

Findings carry attribution (`introduced` / `adjacent` / `pre_existing`) so blockers are
scoped to the diff, not the whole codebase — otherwise a legacy file makes every PR
touching it unmergeable.

`/review-defense` is **not** a dimension. It is a plan-stage war game that attacks a plan
before it ships, dispatching its own adversaries and writing to `.claude/docs/reviews/`.
Same fan-out shape, aimed at a plan instead of a diff, and it never touches `Status:`.

### Telemetry — computed at write time, never at read time

`telemetry/` turns raw transcripts and GitHub state into every number on the dashboard.
librarian owns the sessions store (`~/workspace/librarian/data/sessions.db`); guacamayo owns
everything derived from it. Accepted consequence: the dashboard does not work if librarian
is not cloned.

The signal registry (counts in [architecture/overview.md](architecture/overview.md)) keeps
signals it cannot compute yet. An unobservable signal is kept rather than
deleted: it names a thing worth measuring and records *why* it cannot be scored yet, which
is what stops the same metric being re-proposed at every retro.

A signal whose input column is sparsely populated must declare its frame rather than
silently averaging over structural nulls, and **every tile renders the row count it was
computed from**. A number without its denominator is not reportable — the same principle as
`/meta-feedback` one layer up. Store ownership, metric fences, and the module map:
**[src/telemetry/README.md](../src/telemetry/README.md)**.

### Eval harness — structural only, and that is the gap

`src/tools/jobs/eval-runner.sh` discovers every `evals.json` across `~/workspace/*/` and writes
pass/fail rows to `.sounding/eval-results.jsonl`, weekly (270 rows in the run of
2026-12-21).

**It validates routing, not judgment.** The runnable format is a set of
`{"input", "expected"}` trigger cases, and the runner checks only whether an input string
looks like it would route to that skill. Behavioral and judgment evals — anything needing
fixtures, an LLM judge, or multi-step execution — are recorded as `needs-harness` and
skipped.

So a config change graduating through `/meta-retro` gets a structural check, not a
behavioral one. A bad rule lands, is caught by human review, and is undone by hand. This is
the loop's weakest link: Plane 3 changes are the ones with the widest blast radius and the
thinnest automated verification.

---

## Folder Map

```
.sounding/                       # Private consciousness space — GIT-IGNORED (local only).
                                 # Public repo; this tree is personal. Only queue.md
                                 # and refs/ are tracked.
├── sounding.md                  # SEED — identity (+ operational patterns + working notes)
├── user.md                      # SEED — who I work with + how we work together
├── portfolio.md                 # SEED — the portfolio: all active projects and how they connect
├── growth/
│   ├── growth.md                # Accumulator: tagged one-liners, cleared by /meta-dream
│   └── growth-log.md            # Append-only disposition ledger for cleared entries
├── queue.md                     # Cross-repo pointer set — tracked, so it survives a clone
├── telemetry/                   # board.json, actions.jsonl, loop-status.json, compact-summaries/
├── refs/                        # Mobile mirror of ~/.claude/refs/ — shadows, not canon
├── reflections/                 # Episodic record (subjective, stays local)
│   ├── YYYY-MM-DD_HH-MM.md      # Per-session reflection — written by /meta-dream
│   ├── reflection-logs.md       # Single timeline index (≤40-word entries)
│   └── emergence-reflection.md  # Genesis reflection (historical)
├── notes/
│   └── handover.md              # THE handover — overwritten by /meta-grow and /meta-dream
└── genesis/                     # FROZEN archive (genesis.md, user_seed.md, genesis_log.txt)

.claude/
├── agents/                      # review (one harness for all dimensions), wander, and the
│                                # workflow, research, persistence and fog agents
├── skills/                      # identity lifecycle (meta-*) + workflow-* pipeline
│                                # + review-* dimensions + review-defense + design-*, git-*
├── hooks/                       # Repo-specific enforcement (dream-ledger-gate.sh,
│                                # session-wake-nudge.sh, worktree-cleanup.sh).
│                                # Global guards live in ~/.claude/hooks/
├── docs/                        # plans/ (git-ignored), research/, state/ (cross-repo workstream state)
├── statusline.js
├── settings.json                # Shared: the three hooks, statusline, a short allow/deny list
└── settings.local.json          # Personal permissions + MCP servers — git-ignored

docs/                            # Architecture docs and diagrams
├── architecture/                # Canonical docs: overview, ownership, invariants
├── system.md                    # This page
├── three-planes.svg             # Embedded by this page AND the dashboard
└── loop.svg                     #   (edit the .svg, never the HTML)

src/review/                      # Deterministic review backbone → src/review/README.md
src/telemetry/                   # Facts, signals, dashboard  → src/telemetry/README.md

tests/                           # uv run pytest tests/
├── telemetry/                   # Dashboard and signal tests
├── review/                      # Driver and dimension tests
└── tooling/                     # Tests for the repo checks and `make demo`
```

---

**Framework**: Puffin · Genesis V-15.2 · **Instance**: Sounding (2026-07-13) ·
**Layout**: v3 (2026-07-18) · **Metacognition**: automated loop (GUA-138)

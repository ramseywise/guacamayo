# telemetry — facts pipeline, signal registry, dashboard renderer

Python package that turns raw session transcripts and GitHub state into the numbers on
`data/dashboard.html` (git-ignored; the tracked `docs/dashboard.html` is the layout, filled
with sample data by `make sample`). The split mirrors `src/review/`: **this package computes;
the dashboard displays; nothing derives at read time.**

Every number rendered is computed once, at write time, from a store that holds one row
per session (replaced in place on re-ingest — a projection, not an event log). A tile
that cannot be computed says so rather than showing a plausible zero.

## Entry points

```bash
uv run telemetry --facts        # daily 09:00 (launchd) — ingest transcripts → sessions.db
uv run telemetry --board        # every 10 min (launchd) — GitHub state → board.json
uv run telemetry --consistency  # cross-check derived values against the store
```

## Scheduled jobs (launchd)

Five agents, installed by `src/tools/jobs/install-jobs.sh`. launchd rather than crontab because cron silently skips
windows while the Mac sleeps; launchd re-fires on wake.

| Job | Schedule | Runs | Writes |
|-----|----------|------|--------|
| `com.wiseer.guacamayo.telemetry` | daily 09:00 | `uv run telemetry --facts` | `sessions.db`, `logs/telemetry-facts.log` |
| `com.wiseer.guacamayo.retro` | daily 09:30 | `telemetry-cron.sh retro`: `/meta-feedback` if an insights section is unchecked, then `/meta-retro` if no retro report is newer than 7 days, then `--judge-proposals` | `.sounding/insights/<date>-retro-auto.md`, `feedback-log.md`, `actions.jsonl`, `logs/retro-launchd.log` |
| `com.wiseer.guacamayo.board` | every 10 min | `uv run telemetry --board` | `.sounding/telemetry/board.json`, `logs/board-launchd.log` |
| `com.wiseer.guacamayo.sweep` | Mon 08:00 | `uv run telemetry --sweep` | `.sounding/sweeps/`, `logs/sweep-launchd.log` |
| `com.wiseer.eval-runner` | Mon 10:00 | `src/tools/jobs/eval-runner.sh` | `.sounding/eval-results.jsonl`, `logs/eval-runner.log` |

The **facts job** matters for data durability: session JSONL in `~/.claude/projects/`
rotates on a platform-managed schedule (window unknown — the oldest surviving transcript as
of 2026-08-19 was ~30 days old). Miss the window and the raw material is gone.

The **board job** drives `/meta-wake`'s project board: derives issue columns from `gh` state
and writes `board.json` atomically. Each tick also runs the autonomous-dispatch evaluator
(GUA-119) — a pure function over board state that writes `proposed_actions[]` with reason
and evidence. `/meta-wake` renders them as one accept/reject batch; decisions append to
`actions.jsonl`. Exactly two idempotent mutations may run unattended, behind an `--act` flag
that defaults **off**.

```bash
src/tools/jobs/install-jobs.sh                      # fills in this clone's path, then loads all four
launchctl start com.wiseer.guacamayo.board   # run immediately
```

## Store ownership (D1, 2026-08-15, GUA-120)

**librarian owns the sessions store; guacamayo owns everything derived from it.**

`--store` defaults to `~/workspace/librarian/data/sessions.db` — this is **intentional**,
not an accident. The default previously resolved to `guacamayo/data/sessions.db`, which
nothing scheduled ever wrote; a manual un-flagged run would write that copy, and every
reader would then report stale-by-N-days against a store the pipeline had abandoned. That
misdiagnosis ("telemetry is broken", 2026-08-12) is why the default moved. The in-tree
comment above the argument is the rationale — read it before changing it.

Accepted consequence: the dashboard does not work if librarian is not cloned.

`data/sessions.db.bak` is a **decoy store** — 701 rows, newest session 2026-08-04, stale by
content well before its mtime suggests. Safe to delete; nothing should read it.

## Signal registry — `signals.py`

80 declared signals: **41 registered** with resolvers, **2 needs-collection** (awaiting an
instrumentation change), **37 unobservable** with current data.

Every registered signal has a `Definition` in `signal_definitions.py`: what it reads, the
calculation, the denominator, what it does with missing data, whether a past reading can be
rebuilt from the store, and a calculation `version`. Change what a resolver measures and you
raise the version and add a line to `changes`; `tests/telemetry/test_signal_definitions.py`
fails on a registered signal without one. Each verdict row is stored with the versions that
produced it (`experiment_verdicts.versions`, as `name=1,other=2`). A graduation streak stops
at a run scored with another version, and the verdict trajectory marks the break.
[docs/signals.md](../../docs/signals.md) is rendered from the registry
(`uv run telemetry --signal-docs`; `--check` fails when the page is out of date).

Three rules apply to every reading (#206):

- **Sessions no person ran are not counted.** `automated.py` names the four kinds (review
  driver, sweep, eval, temp directory) and `factstore.read_all` drops them, so no signal or
  tile sees them. Each tab's scope line says how many were left out. The review driver tags
  its sessions `sdk-py-review` when it starts them. Hook-log rows written by tests are dropped too.
- **A short window says so.** A `since` reading over fewer than 7 distinct days is labelled
  `N days from YYYY-MM-DD` with its session count.
- **A rate names its unit.** `per 100 sessions` and `per 100 tool calls` come from
  `Definition.unit`; only a share of a whole is shown as `%`.

An unobservable signal is deliberately kept rather than deleted. It names a thing worth
measuring and records *why* it cannot be scored yet — which is what stops the same metric
being re-proposed at every retro. Deleting it loses the reason.

```python
from telemetry import signals

signals.all_signals()  # every declared signal, sorted — the authoring surface
signals.resolve("name")  # → Signal or None
```

## Metric fences — `dashboard/`

A signal whose input column is sparsely populated must declare its frame rather than
silently averaging over rows where the column is null. Two fences exist:

| Fence | Covers | Why |
|-------|--------|-----|
| `JULY_ONLY_METRICS` (20) | Columns null in the pre-July "note era" | Computing across the boundary averages real values against structural nulls |
| `COMPACT_METRICS` | Columns null on non-compacted sessions, even within July+ | Narrower than the July fence — e.g. `compaction_yield` only exists where a compaction happened |

**Every tile renders the row count it was computed from.** A number without its denominator
is not reportable — this is the same principle as `/meta-feedback` on the metacognition
loop: a figure is a claim until you can see what it was computed over.

## Module map

| Module | Role |
|--------|------|
| `__main__.py` | CLI entry: `--facts` / `--sweep` / `--parity` / `--review-units` / `--list-repos` / `--loop-status` / `--graduate` / `--recheck` / `--loop-evidence` / `--signal-docs` / `--judge-proposals` / `--issue-ready` / `--issue-status` / `--issue-cost` |
| `board_cli.py` | The `--board` and `--consistency` commands and their `gh` collection |
| `factstore.py` | SQLite read/write for the session fact store (upsert on `session_id`), schema and migrations |
| `sessions.py` | Transcript parsing → session facts; the `Transcripts` protocol and its one implementation, `ClaudeCodeTranscripts` |
| `ingest.py` | Adapters from a transcript source and from session notes to store rows (`from_jsonl`, `from_notes`) |
| `signals.py` | Signal registry: declarations and states. `signal_types.py` holds the types, `signal_resolvers.py` the resolvers, `signal_definitions.py` each signal's definition and calculation version, `signal_docs.py` the renderer of `docs/signals.md` |
| `automated.py` | Which sessions and hook-log rows no person produced, and of what kind. The one place that decides it |
| `loop_evidence.py` | For each graduated ledger row: before and after readings, the trend before the change, a comparison reading on repos outside the row's `scope:`, the net change (scoped repos minus other repos), and rechecks at 4 and 8 weeks. Renders `docs/loop-evidence.md` |
| `judge.py`, `retro_judge.py` | The typed judge and its first caller: labels on retro proposals, replay and agreement with a person's decisions, in all and per decision |
| `dashboard/` | 7-tab HTML renderer + metric fences. `tabs/*.py` hold one tab each; `series.py` the fences and metric values; `sources.py` the ledger, findings and log parsers; `charts.py` and `style.py` the shared SVG and HTML; `inject.py` the markers and the safe write; `registry.py` the one table of regions. Adding a tile touches one tab file and the registry |
| `board.py` | GitHub issue state → `board.json` (atomic write) |
| `evaluator.py` | Autonomous-dispatch proposals (GUA-119) → `proposed_actions[]` |
| `actions.py` | Accept/reject decisions → `actions.jsonl` |
| `loop.py` | Loop-stage liveness (last-fire timestamps for capture/insights/retro) |
| `recurrence.py` | Friction signatures — repeated-pattern detection |
| `occurrence.py` | Occurrence counting; `backfill_occurrence.py` backfills history |
| `verdicts.py` | Deterministic experiment-verdict computation for ledger hypotheses |
| `consistency.py` | Cross-checks derived values against the store |
| `periods.py` | Date-window helpers (era boundaries, rolling windows) |
| `gitstore.py` | Git history facts |
| `issue_cost.py` | The view that joins sessions to closed issues through branch and closing PR, four signals over it, and review findings per PR. Its docstring lists the store columns it reads |
| `readiness.py` | `--issue-ready <n>`: is an issue ready to start, read from the form's Files, Verify, Size and done-when fields. No model call. Exit 0 ready, 1 not ready, 2 could not read it. With `--criteria` it prints the issue's done items, Verify command and unticked boxes, for the review's completion check; exit 1 when the body names none |
| `issue_status.py` | `--issue-status <repo>#<n> <status>`: moves an issue's workflow label and its project board Status together, adding the issue to the board titled as the repo when it is on none. `--dry-run` prints the moves. `--issue-status --sync-closed` (run by the board job) sets every closed issue on a governed repo's board to Done, which the board's built-in workflow would do if the API could switch it on. Exit 0 moved, 1 incomplete (the line says what), 2 bad call or a repo outside `repos.toml`. Writes an `issue_status` row to `actions.jsonl` |
| `repos.py` | `repos.toml` loader + `publishable()`, which drops rows about private repos |
| `datasets.py` | Dataset registry: owner, writer, classification, and what the public page takes from each source (see `docs/architecture/ownership.md`) |
| `sweep.py` | Weekly portfolio sweep: repo state + review of default-branch changes |
| `sightings.py` | Counts the distinct days each proposal is seen (`proposal-sightings.jsonl`) |
| `skill_candidates.py` | Repeated tool sequences that could become a skill |
| `compaction.py` | Drains append-only Markdown logs that grow without bound |
| `atomic.py` | Atomic file writes |
| `log_config.py` | structlog setup |

## Dashboard rendering — marker regions

`inject_regions()` swaps content between `<!-- NAME:START -->` / `<!-- NAME:END -->` marker
pairs, in place. 25 regions. Everything **outside** a marker pair is hand-authored and
survives regeneration — that is how the Overview tab's architecture diagrams persist.

Consequence: the two Overview SVGs live in `docs/three-planes.svg` and `docs/loop.svg`,
referenced by `<img>` from both the dashboard and the root README. One source, two readers.
Editing the diagram means editing the `.svg`, never the HTML.

A missing marker logs a warning and skips that region rather than failing the run.

## Usage

```bash
uv run pytest tests/telemetry -q
uv run ruff check src/telemetry tests
```

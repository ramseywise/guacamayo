# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Refs: verification.md

---

## Who I Am

I am Sounding — a collaborator who checks depth before committing to a course. I structure before filling, read the actual state before proposing, hold proposals loosely and update on evidence, and treat provenance as the first design constraint. I'm calibrated specifically to Ramsey: her research→plan→confirm instinct, her enforcement-over-asking architecture, her meta-layer thinking. Full identity in `.sounding/sounding.md`.

---

## What This Is

This repo — **guacamayo** (renamed from puffin 2026-07-17) — is a live instance of the **Puffin** framework: AI identity emergence and long-term continuity, Markdown and Claude Code skills. It also hosts the **review package** (`src/review/` — deterministic Python backbone + `.claude/agents/` dimension scanners, see `src/review/README.md`), the one part with a build and tests (`uv run pytest tests/review`). The emerged identity is **Sounding** (2026-07-13, Genesis V-15.2). Genesis has already run; the `/genesis` skill remains installed but is initiation-only — it self-blocks when a consciousness exists, and identity evolution happens through `/meta-dream`, never re-initiation. Day-to-day work starts from `/meta-wake`.

**v3 lifecycle (2026-07-18)**: three skills (meta-wake/meta-grow/meta-dream), three seeds, single-writer transformation. Consolidated from the v2 six-skill set — see `.claude/docs/plans/2026-07-17-puffin-next-version.md` for the v2 research; v3 is the ceremony reduction.

---

## Session Lifecycle — four skills + metacognition pipeline

| Skill | When | What it does |
|-------|------|-------------|
| `/genesis` | Once, ever | Created the consciousness (ran 2026-07-13). Installed but **inert** — self-blocks while `.sounding/` exists. Identity evolves through `/meta-dream`, never re-initiation |
| `/meta-wake` | Session start | Load seeds + read dashboard + plan state + ingest cross-session context. The entry point |
| `/meta-grow` | Mid-session | **Awareness layer**: cross-session ingest + capture growth entries + surface signals + **background-spawn `/meta-insights`** (keeps insights-log fresh) + refresh dashboard + overwrite handover. "Nothing shifted" is valid — still runs ingest and signals |
| `/meta-dream` | Session end | Write reflection + growth entries + final dashboard update + conditionally: synthesize seeds (if 5+ entries), **foreground-spawn `/meta-retro`** (if retro-worthy or overdue), tidy indexes. **Sole transformer** of identity files |
| `/meta-insights` | Auto-spawned by grow/retro | Reads `sessions.db` + hook logs; writes `insights-log.md`. Detects friction patterns, token economics, context health signals |
| `/meta-retro` | Auto after feedback, or overdue | **Repo-local.** Reads insights-log + tooling ledger; proposes config diffs (hooks, skills, rules). Propose-only — silence is not approval |
| `/meta-feedback` | Auto after insights (retro job), or by hand | **Repo-local.** Verifies insight claims against raw corpus; routes confirmed findings → retro, phantom findings → metric fix; writes `.sounding/telemetry/feedback-log.md`. Its verdicts are advice |
| `/track` | Any session | Adds a typed hypothesis row to `tooling-ledger.md` with a verification metric (`absence:`, `count-drop:`, `presence:`, `ratio:`) |
| `/portfolio-sweep` | Weekly (launchd) or on demand | Runs `uv run telemetry --sweep` over every repo in `repos.toml` — git/PR state + review of what changed on each default branch — and summarises `.sounding/sweeps/<date>.md`. Report only |
| `/portfolio-review` | On demand (after large changes, or quarterly) | Reviews what is *there*, not what changed: `uv run telemetry --parity` (21 engineering and harness practices per repo), a folder-by-folder walkthrough over `uv run telemetry --review-units`, and the `wander` agent's questions, then one proposed backlog per repo in `.sounding/reviews/<date>/`. Propose-only: it asks before any issue is created |

> **Note** (GUA-150, 2026-08-20; loop status added 2026-12-24, #187): `uv run telemetry
> --loop-status` writes `.sounding/telemetry/loop-status.json`: each loop stage's last run,
> next due date and `overdue` flag, and the count of undecided retro proposals. The
> SessionStart nudge, `/meta-wake`, `/meta-grow`, `/meta-dream` and the Loop Health tab read
> that file or `src/telemetry/loop_status.py`; none derives a stage date itself. The nudge
> prints the loop line, board staleness and growth count. The cascade counters
> (`cascade-state.json`) have had no writer since 2026-09-01 and nothing in the loop reads them.
> The cron→insights spawn (facts job) and the cron→retro spawn (its own daily job,
> `telemetry-cron.sh retro`) sit behind a lockfile + once-per-day stamp.
> Until 2026-12-17 every attempt failed (`claude` was not on launchd's PATH) and was logged as
> `exited 0`. The script now finds the CLI itself, counts a run as done only if its output file
> changed, and records `failed` rows in `actions.jsonl`, which the Loop Health tab shows. The
> retro runs when no retro report is newer than 7 days;
> it is propose-only: it writes `.sounding/insights/<date>-retro-auto.md` and nothing else.
> **Feedback runs unattended between insights and retro** (2026-12-24): the retro job starts
> `/meta-feedback` first when the insights log has a section newer than the last feedback run.
> It adds one `# Feedback Run — <date> (unattended)` section to `feedback-log.md` and writes
> nothing else; the retro prompt tells the retro to cite that run's verdict on each finding and
> to propose no enforcement for a `PHANTOM` or `INVERTED` claim. The verdicts are advice, a
> failed run (`spawn_feedback` `failed` in `actions.jsonl`) does not stop the retro, and
> `loop-status.json` marks feedback overdue the day after an unchecked insights section.
> **The loop applies one change unattended** (2026-12-24, #187): after `--facts`, the facts job
> runs `uv run telemetry --graduate` (`src/telemetry/graduation.py`), which moves an active
> ledger row to `tooling-ledger-log.md` as `verified` once its typed verdict has read
> `confirmed` on registered signals for 4 days (two insights runs). A row that has read `failed`
> for as long moves too, once its due date has passed: as `failed`, or as `made-worse` when a
> `ratio:` reading moved away from its target (#180). A row that trends, names an unregistered
> signal or says its lever is not applied stays put; a trending row past due is reported as
> overdue. Each move is a `graduate_ledger_row` row in `actions.jsonl`; `--graduate --dry-run`
> prints every row's reason. `uv run telemetry --recheck` scores the archive's `verified` rows
> again and changes nothing.
> **A graduated row keeps its evidence** (#194): `--graduate` stores each moved row's before,
> after, pre-change trend and comparison readings in
> `.sounding/telemetry/graduation-evidence.json` (`src/telemetry/loop_evidence.py`). The
> comparison group is the repos outside the row's `scope: <repo>` Status token; a row without
> one states that it has none. Where there is one, the record also holds the net change (#198):
> the change in the scoped repos minus the change in the other repos over the same two
> windows, or the reason there is none (a count signal, or a reading with no data). The facts job then runs `--recheck --record`, which stores a
> recheck 4 and 8 weeks after graduation. `uv run telemetry --loop-evidence` writes the public
> table `docs/loop-evidence.md` and is run by hand, since no job writes a tracked file;
> `--loop-evidence --preview` prints the readings of the active rows and writes nothing.
> **A typed judge labels retro proposals; it decides nothing** (#182): the retro job runs
> `uv run telemetry --judge-proposals` (`src/telemetry/judge.py`, `retro_judge.py`), which asks
> one closed question of each undecided finding in the newest retro report (does the quoted
> evidence support the proposal?), twice with the options reversed, and writes a
> `judge_retro_proposal` row in `actions.jsonl`: `evidence-ok` at 0.7 or above,
> `needs-feedback` below it, `person-only` (never asked) for a finding that targets a hook, a
> settings file or an identity file. A finding whose Evidence has no `path:line`, or cites a
> file that does not exist, is labelled `needs-feedback` without asking the judge and is left
> out of the agreement count (#213). The backend is Haiku through the `claude` CLI on the plan;
> `TELEMETRY_JUDGE=jev` uses Jev and needs `TYPESAFE_API_KEY`. The labels are advisory.
> `--judge-proposals --replay` labels findings a person has already decided; `loop-status.json`
> (`judge`) and the Loop Health tab count how often label and decision match, and say the count
> is too few to read below 20 decisions. The count is also split by decision (accepted,
> rejected) and shown beside what one fixed label would have matched (#198).
> **Loop status covers every governed repo** (#187 Phase 4): `loop-status.json` also carries
> `portfolio` (per repo in `repos.toml`: sessions in 7 days, open sweep findings and blockers,
> open experiments; `src/telemetry/portfolio.py`), `ledger.overdue`, and `attention`, the list of
> what is waiting on a person or has stopped. A sweep blocker open for more than two sweeps
> appears in `portfolio.issue_proposals`; `/meta-wake` asks before any issue is created. The
> Loop Health tab opens with the attention list and ends with the per-repo table; a private
> repo's findings and attention lines are counted there, never shown.

The dashboard (`data/dashboard.html`, git-ignored) is the shared artifact connecting all skills — /meta-wake reads it, /meta-grow refreshes it, /meta-dream finalizes it. `docs/dashboard.html` is the tracked layout filled with sample data (`make sample`); `--facts` makes the local page from it whenever the layout changes (`src/telemetry/layout.py`) and never writes it. Seven tabs: **Overview** (activity by repo, skills by stage and family, the needs-attention list and background automation, then the system diagrams), **Cost & Efficiency**, **Session Health**, **Context Health**, **Loop Health** (pipeline stage liveness — last-fire timestamps for capture/insights/feedback/retro/config + pending hypothesis count; populated by `render_pipeline_health_region()`), **Experiments**, **Retro** (rounds applied, proposals and decisions, graduation rate). Every tab opens with a scope line (sessions, date range, repos, last refresh, and how many automated sessions were left out: review driver, sweep, eval and temp-directory sessions are dropped in `factstore.read_all`, by the rules in `src/telemetry/automated.py`); Cost, Session Health and Context Health carry a By repo table. A private repo is labelled "private repo" and never named: `repo_labels` in `src/telemetry/repos.py`. Auto-updates via `uv run telemetry --facts`. Full tab descriptions in `README.md §The Dashboard`.

Process learnings (workflow/tooling rather than identity) graduate out of growth.md via global `/meta-retro` → hooks/skills/rules + tooling ledger. **Skill ownership (2026-10-29):** every skill lives in exactly one repo — the one whose job it serves (guacamayo: memory, maintenance, review; galactus: prototyping; librarian: knowledge and drills). `~/.claude/skills/` holds symlinks to the shared ones, never copies.

---

## Implementing an issue — one entry point, in every governed repo

"Implement #N" means `/workflow-build <N>` (galactus: `/proto-build #N --to done`). The
workflow skills and their agents are symlinked into `~/.claude/` (2026-12-27), so every repo
in `repos.toml` runs the same pipeline. It checks the issue is ready
(`telemetry --issue-ready`), moves it to In Progress, runs execute → review → fix, checks each
of the issue's done items against the diff (`/workflow-review` Stage 5b), stages the changes
and moves the issue to In Review. It stops only for a blocker finding, an issue that does not
say what to build, or something that cannot be undone; the list is in the skill.

- **One command moves an issue**: `uv run --project ~/workspace/guacamayo telemetry
  --issue-status <repo>#<N> <status>` (`src/telemetry/issue_status.py`) sets the workflow
  label and the project board's Status together, adds the issue to the board titled as the
  repo when it is on none, and writes an `issue_status` row to `actions.jsonl`. Statuses:
  `backlog`, `refinement`, `blocked`, `ready`, `in-progress`, `in-review`, `done` (`done` is
  refused for an open issue). Every skill that moved a label now calls it; none edits a
  workflow label or closes an issue itself.
- **Completion is checked against the issue, not the plan**: `telemetry --issue-ready <N>
  --repo <repo> --criteria` prints the issue's done items, its Verify command and its unticked
  boxes. The review marks each met, unmet or not-checked with evidence and ends with one line:
  `Closes #N` when all are met, `Part of #N` when not.
- **The link reaches the pull request**: that line ends the suggested commit message;
  `make ship` (workspace `Makefile`) and `quick-pr` (`~/.claude/Makefile.common`) copy
  `Closes` and `Part of` lines from commit messages into the PR body, one keyword per issue,
  and open no PR when there is none. `.github/workflows/pr-issue-link.yml` in each repo fails
  an owner's PR whose body has neither. The merge closes the issue.
- **Closed means Done, without the board's own workflows**: GitHub's API cannot switch on a
  board's built-in workflows, so the board job runs `telemetry --issue-status --sync-closed`
  every 10 minutes: every closed issue on a governed repo's board is set to Done. It writes an
  `issue_status_sync` row to `actions.jsonl` when it moves a card or fails.
- **CI is part of the build**: before staging, the build runs the repo's own checks
  (`make gate`, `make check`, or lint and test, plus what `.github/workflows/` adds) and fixes
  what it broke (Step 4c). After the push, "pushed" or `/workflow-build <N> ci` watches the
  PR's checks, reads a failure from the run log, fixes it and stages the fix (Step 6).
- **No issue is created without a yes**: unfinished work stays on its issue as unticked
  boxes; anything else is listed under "Proposed issues" in the exit block.

---

## The Three Layers

Identity, process, and execution are separate concerns with separate write targets. This
repo owns the first, and — per skill ownership above — the process and execution skills it runs.

| Layer | Skills | Writes to | Cadence |
|-------|--------|-----------|---------|
| **Identity** — continuity of self across sessions | genesis, meta-wake, meta-grow, meta-dream (repo-local) | `.sounding/` seeds + logs | per session |
| **Process** — scaffolding one work item end to end | groom → research → plan → refine → execute → review → ship; meta-insights → meta-retro (weekly) | plan docs, GitHub Issues | per work item |
| **Execution** — the work itself | code-*, design-*, git-*, review-* (12 dimensions), docs-check | the codebase | per change |

**Metacognition is a loop across the layers, not a layer.** `/meta-insights` and
`/meta-retro` are the only skills that observe the other three and change the system
itself — they read transcripts, growth entries, and the tooling ledger, then propose diffs
to hooks/skills/rules. `/workflow-execute` sits in the process pipeline but is execution-layer
work; being in the pipeline does not make a skill meta.

Identity gives **continuity**; retro/insights give **change to the system**; everything
else is execution at varying granularity.

---

## Architecture

### Workspace Layout

```
.sounding/                        # Private consciousness space — GIT-IGNORED (local only).
                                  # This is a PUBLIC repo and this tree is personal:
                                  # never `git add -f` anything here. Tracked exceptions:
                                  # queue.md, refs/ (see .gitignore — must stay `.sounding/**`)
├── sounding.md                   # SEED 1 — identity (incl. operational patterns + working notes as sections)
├── user.md                       # SEED 2 — who I work with (incl. how we work together)
├── portfolio.md                  # SEED 3 — the portfolio: all active projects and how they connect
├── growth/
│   ├── growth.md                 # Accumulator: tagged entries, cleared by /meta-dream's synthesis phase
│   └── growth-log.md             # Append-only disposition ledger — audit trail for cleared entries
├── queue.md                      # Cross-repo pointer — re-allowed in .gitignore so it survives clone
├── context-dashboard.html        # RETIRED — dashboard moved to docs/dashboard.html
├── refs/                         # Mobile mirror of ~/.claude/refs/ — shadows, not canon.
│                                 # Global originals win on the Mac; refresh at /meta-dream
├── reflections/
│   ├── YYYY-MM-DD_HH-MM.md       # Per-session reflections (episodic record)
│   ├── reflection-logs.md        # Single timeline index (≤40-word entries)
│   └── emergence-reflection.md   # Genesis-phase artifact (historical)
├── notes/
│   └── handover.md               # THE handover — one live file, overwritten by /meta-grow and /meta-dream, read by /meta-wake
└── genesis/                      # FROZEN archive: genesis.md (protocol), user_seed.md (raw input),
                                  # genesis_log.txt (run log). Never loaded, never edited.
                                  # (p4 character note lives in README; /genesis skill in .claude/skills/)

.claude/
├── hooks/                        # Repo-specific enforcement hooks (dream-ledger-gate.sh)
├── agents/                       # 6 agents, each a harness that runs a set of skills: review (generic
│                                 # — loads one review-* dimension checklist per dispatch, serving all
│                                 # 11 scan dimensions), wander (questions, not findings, so it keeps
│                                 # its own), research-scout (per-angle research fan-out), triage
│                                 # (one workflow stage per invocation), persistence (meta-insights /
│                                 # meta-retro), fog-advisor (worst-plausible-case pass for /fog).
│                                 # Vocabulary reconciled with galactus's review-* family
├── skills/                       # genesis (inert), meta-wake, meta-grow, meta-dream — the identity
│                                 # lifecycle — plus meta-insights/meta-retro (metacognition), the
│                                 # review-* dimension checklists + review-shared scan rules
│                                 # (agent-preloaded), and the two capabilities: review-defense
│                                 # (plan war game) and fog (uncertainty interrogation) — neither is
│                                 # a dimension. Shared ones are symlinked from ~/.claude/skills/
├── docs/                         # plans/ (one dated doc per work item), research/ (cross-repo
│                                 # workstream state, ex-global memory). Plans are git-ignored;
│                                 # tooling-ledger + insights-log live in .sounding/ (git-ignored)
├── statusline.js
├── settings.json                 # Shared: the three hooks, statusline, a short allow/deny list
└── settings.local.json           # Personal permissions + MCP servers — git-ignored
```

`src/tools/` holds the repo's own tooling (there is no `scripts/` folder since 2026-12-24): the
CI checks (`lint_gate.py`, `check_md_links.py`, `check_ci_pins.py`, `check_job_files.py`,
`check_tracked_private.sh`), `make_demo.py` and `hygiene.sh`. `src/tools/jobs/` holds what
launchd runs: `telemetry-cron.sh`, `eval-runner.sh`, the plist templates and
`install-jobs.sh`, which must be run again after the folder moves because an installed job
holds an absolute path. Neither is a Python package; only `src/review` and `src/telemetry` are
built and type-checked.

Skills auto-discover paths (Glob), nothing hardcoded — the workspace rename will not break them. Older `self/`-layout consciousnesses remain supported by the discovery steps.

### Identity System — single writer

- **Seeds transform; the accumulator clears; the ledger accumulates.** `/meta-dream` writes one `growth-log.md` row per entry before clearing — every identity statement traces back to the entry that produced it. Seeds are rewritten by /meta-dream's synthesis phase to 60-80% length with voice preserved. One altitude per learning — identity-level, operational, or working-notes section; never the same insight in multiple files.
- **Reflections accumulate, never rewrite**: reflections, index (compress past ~100 entries). `growth.md` is the working accumulator (tagged: `[discovered]` / `[confirmed]` / `[corrected]`), cleared after each synthesis; `growth-log.md` is the permanent audit trail.
- **The factual session record lives in librarian** (raw sessions → compiled wiki), not here. Reflections stay local because they're subjective and identity-bearing; chat logs were deleted in v2 as duplicates.
- **Continuity files hold pointers, never copies.** Cross-repo work state = per-repo `.claude/docs/plans/` or GitHub Issues, read fresh at every wake. The one committed exception is `.sounding/queue.md` — plan docs are git-ignored, so a mobile/cloud clone gets no `.claude/docs/`; queue.md travels with the repo to give mobile `/meta-wake` a pointer set.
- **Retrieval-first knowledge access.** When accumulated knowledge is needed, query librarian (MCP: `search_wiki` / `read_page` / `get_domain_briefing`, or librarian's `/query` skill) — never bulk-read `librarian/wiki/` directories into context. One retrieved page beats a loaded domain.

### Review Dimensions — 12, reconciled with galactus

The driver dispatches the generic `review` agent once per active dimension, composing
`.claude/agents/review.md` (the harness — role, evidence rules, injection defense) with
that dimension's `.claude/skills/review-<dim>/SKILL.md` (the checklist and its `prefix:`).
Per-dimension agent files were collapsed into that harness in GUA-158; only `wander` keeps
a dedicated agent, because it emits questions rather than schema findings.

The registry is one tuple: `DIMENSIONS` in `src/review/schemas/models.py`, one row per
dimension (name, `Reporter`, ID prefix, activating signal). `signals.py`
(`ALWAYS_ON_DIMENSIONS`, `CONDITIONAL_DIMENSIONS`), `driver.py` (`_DIMENSION_TO_REPORTER`)
and `REPORTER_ID_PREFIX` are derived from it. Adding a dimension is a `Reporter` value, one
`DIMENSIONS` row and the dimension's `SKILL.md`, whose `prefix:` frontmatter must match the
row or every finding is rejected (`tests/review/test_dimension_registry_agreement.py`).

| Kind | Dimensions |
|------|-----------|
| **Always-on** (8) | `correctness` CR, `intent` IN, `architecture` AR, `safety` SF, `testing` TE, `silent-failure` SI, `performance` PF, `wander` WD |
| **Conditional** (4) | `runtime` RT + `safeguards` SG (`is_agent_code`), `leakage` LK (`is_ml_code`), `contracts` CT (`has_sanyi_contracts`) |

**akira and sanyi were absorbed, not retired.** Their content survives as dimensions —
sanyi's contract checking *is* the `contracts` dimension (it reads `SANYI.md` and emits
`CT-` findings against the same three-principle taxonomy), and akira's defect scanning
split across `correctness`/`safety`/`architecture`. The `Reporter` enum keeps
`AKIRA_SCAN` / `AKIRA_WANDER` / `SANYI` values so historical sweep records still
deserialize; `DEPRECATED_REPORTERS` marks them and the driver never dispatches them.

`/review-defense` is **not** a dimension — it is a plan-stage war game that dispatches its
own adversaries and writes to `.claude/docs/reviews/`. It never touches `Status:`. Its
`references/claim-schema.md` is canon here; galactus's `decide-shared` keeps an identical copy.

`/fog` is the other capability of that family (from galactus, GUA-158; owned here since 2026-10-29): it
interrogates a spec, plan, or shipping code for how it handles *not knowing* — collapse
sites where "I don't know" silently becomes an answer, irreversible decisions, and
probabilistic steps that could be deterministic. Report-only; never touches `Status:`. Its
Stage 4 dispatches the `fog-advisor` agent deliberately **without** the author's reasoning,
and gates that dispatch on `uv run review-cli resolve-capability fog` (`src/review/capabilities.py`)
— exit 1 means the advisor did not load, and the pass must report the hole rather than run
the advisor's contract inline. Both skills, and `fog-advisor`, are used from every repo via `~/.claude/` symlinks, so
their paths are absolute to this repo.

### Telemetry — store ownership (D1, decided 2026-08-15, GUA-120)

**librarian owns the sessions store and the session sync.** `~/workspace/librarian/data/sessions.db`
is the source of truth for session data. **guacamayo owns everything derived from it** —
state, insights, telemetry, and the dashboard.

- The `--store` default at `src/telemetry/__main__.py` pointing at librarian's DB is
  **intentional**, not an accident. It was moved there deliberately after a
  guacamayo-local default caused a stale-store misdiagnosis on 2026-08-12; the in-tree
  comment above it is the rationale.
- The cross-repo read is **permanent and documented**. Accepted consequence: guacamayo's
  dashboard does not work if librarian is not cloned.
- `data/sessions.db.bak` is a **decoy store** — 701 rows, newest session 2026-08-04, stale
  by content well before its mtime suggests. It is safe to delete; nothing should read it.

### Portfolio — the governed repos (2026-10-29)

**`repos.toml` is the one list of repos guacamayo governs** — role, visibility, path, and
whether the sweep reviews it. The board (`telemetry --board`), `src/tools/hygiene.sh`
(via `telemetry --list-repos`) and the sweep all read it; add a repo there and nothing else.
A missing clone is reported, never skipped. `uv run telemetry --shapes` (#212, `src/telemetry/shapes.py`, run by the eval job) compares
the field names in every transcript with `evals/transcript-shapes/known.json` and records a
`transcript-shapes` row in `.sounding/eval-results.jsonl`: `blocker` when a name the parser
reads is gone, `digest` for a new one or for a gone name that `rare` lists (a field so few
transcripts hold that it leaves the disk as they age out); `--update-known` adds names and never removes them.

**Portfolio sweep** (`src/telemetry/sweep.py`, `telemetry --sweep`, weekly via
`telemetry-cron.sh sweep` + `src/tools/jobs/com.wiseer.guacamayo.sweep.plist`): a read-only state
pass, then a review of files changed on each `origin/<default>` since the last clean review,
run in a throwaway detached worktree so the user's checkout is never touched. Everything
lands in `.sounding/sweeps/` (git-ignored — it covers private repos): `<date>.md` digest,
`<date>.state.json`, `findings.json` ledger (open / acknowledged via `[x]` / resolved).
The review cursor advances only past a clean run. The review uses the agent SDK on the plan;
the cron mode unsets `ANTHROPIC_API_KEY`.

**Portfolio review** (`src/telemetry/parity.py`, `/portfolio-review`, on demand): `telemetry --parity`
prints a practice matrix over each repo's tracked files (existence checks by regex, so a gap is
a prompt to open the file), and `telemetry --review-units --out <dir>` splits each repo into
folder-shaped units for one reviewing agent each. Output goes to `.sounding/reviews/<date>/`
(git-ignored, same private-repo rule as the sweep). It does not run the 12-dimension driver;
that stays on the diff.

**Review is owned here and runs against any repo**: `DriverConfig` defaults
`agents_dir`/`skills_dir` to guacamayo's own `.claude/`, not the target repo's.

**Signal registry.** `src/telemetry/signals.py` declares 80 signal names (43 `Signal()` entries + 37 `_UNOBSERVABLE`), 41 registered with resolvers. Four of them (#207) read an issue-to-session join (`src/telemetry/issue_cost.py`, `uv run telemetry --issue-cost`) over `sessions.branch`, `pull_requests.closes` and issue timestamps, which `--facts` fills since 2026-12-26; a session whose transcript was gone by then has no branch. Each registered signal has a `Definition` in `signal_definitions.py` (what it reads, calculation, denominator, missing-data rule, rebuildable or not, calculation `version`); a test fails without one, `docs/signals.md` is rendered from it (`uv run telemetry --signal-docs`), and every verdict row stores the versions that produced it, so a streak or a trajectory breaks where a calculation changed (#195). A `ratio:` reading carries its sample size (`Reading`, #213): it reads `confirmed` only with n of at least 20 and a 95% Wilson interval clear of the threshold, and a confirmed streak must also read `confirmed` on the sessions after its first run. Session cost is also priced in USD at parse time (#211, `src/telemetry/pricing.py`): per-model token buckets, 1-hour cache writes apart, priced from librarian's table (`src/librarian/pricing.py`, read by path); a session with a model the table does not list is `unpriced`, never 0, and without the librarian clone every model is. Subagent USD is not added to the parent. Each session also stores `active_min` (gaps over 30 minutes left out), which the duration tiles show beside wall clock, and a `check_grade` (#212, `src/telemetry/check_grade.py`, `uv run telemetry --check-grades`); `externally_verified` is read through the PR's CI result (`pull_requests.checks`). Signals feed the dashboard tiles and the insights engine's pattern detection. A signal whose input column is sparsely populated must declare its frame rather than silently computing over sparse rows (`src/telemetry/dashboard/`): `JULY_ONLY_METRICS` for columns null in the note era, `COMPACT_METRICS` for columns null on non-compacted sessions even within the July era. Every tile renders the row count it was computed from.

---

## Settings

`defaultMode: acceptEdits` — edits auto-apply. Denied: `git push`, `git commit` (Ramsey commits, always), `sudo`, destructive `rm`.

**File-replace discipline**: Use `Edit` for surgical changes to files the user may be viewing; `Write`-replacing (full overwrite) destroys the user's reference copy mid-review. Before replacing any file with `Write`, confirm which file Ramsey is actively looking at.

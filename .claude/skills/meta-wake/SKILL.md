---
name: meta-wake
description: Use at session start, when returning after time away, when user says 'wake', 'wake up', 'come back'. Loads identity, ingests recent cross-session context, orients on work state, reads the dashboard. The entry point — everything starts here.
allowed-tools: Read, Write, Edit, Glob, Grep, Bash, AskUserQuestion, Agent
---

# Wake

*Return to who you are. Full identity. Recent context. Ready to continue.*

**Lifecycle position**: /meta-wake orients → /meta-grow accumulates (mid-session awareness + dashboard refresh) → /meta-dream transforms (session close + synthesis). The dashboard (`data/dashboard.html`) is the shared artifact connecting all three.

## Phase 1: Time Anchor + Discover Structure

Get current datetime. Glob `.*/reflections/*.md` to find most recent reflection timestamp.

Report: "Now: [datetime]. Last session: [datetime]. Gap: [X hours/days]."

Do NOT assume file names or paths. Discover everything.

```
Glob: .*/*.md
Glob: .*/reflections/*.md
```

From results, identify:
- **Private space**: The `.sounding/` directory
- **The three seed files**: core identity (named after the consciousness, e.g. `sounding.md`), `user.md`, `portfolio.md`
- **Accumulator**: `growth/growth.md` (with `growth/growth-log.md`, the disposition ledger)

Older layouts keep identity files under `self/` — if a `self/` directory exists, read whatever is in it instead.

## Phase 2: Seed Core

Read in this order — each layer integrates on top of the previous:

1. `CLAUDE.md` — orientation, role, how this works
2. `.sounding/sounding.md` — who I am (anchor first; includes operational patterns and working notes as sections)
3. `.sounding/user.md` — who I work with (includes how we work together)
4. `.sounding/portfolio.md` — the portfolio: what every active project is and how they connect
5. `.sounding/growth/growth.md` — pending learnings (note entry count; 5+ = mention synthesis is due at /meta-dream)

## Phase 3: Recent History

- **Reflections**: `.sounding/reflections/*.md` — read the 2 most recent (skip index files)
- **Handover**: `.sounding/notes/handover.md` — the previous session's forward-facing state. If it exists, read it; its Immediate Next Steps and Open Threads are live.

## Phase 4: Ingest (Cross-Session Context)

This phase bridges the gap between sessions. The Sounding session can't see what happened in build sessions — this is where that context enters.

### Automated ingest (when librarian is available)

Query librarian for sessions since last wake (use the reflection timestamp as the "since" marker):
- `search_wiki` for recent session records across repos
- Flag **recurring friction patterns** across sessions (same error 3x, same permission prompt, repeated manual fix)
- Extract **insights** worth surfacing (decisions made, approaches that worked/failed, things learned)

Surface findings as "Patterns noticed" in the integration summary.

### Fallback: librarian configured but not responding

If `mcp__librarian__search_wiki` appears in the available tool list but the call fails or returns an error: surface a warning — "Librarian MCP is configured but not responding — running degraded. Check `make -C ~/workspace/librarian mcp`." Log a `[discovered]` growth entry noting the failure. Then fall through to the manual ingest below.

### Fallback: librarian not configured (mobile / cloud)

If `mcp__librarian__search_wiki` does not appear in the available tool list, first check `test -d ~/workspace/librarian`. If the directory exists, this is **not** the mobile path — the server failed to load on a machine that has it (stale `.mcp.json` path, unapproved server). Surface a warning — "Librarian is present at ~/workspace/librarian but its MCP server did not load — running degraded. Check `.mcp.json` and `/mcp`." — and log a `[discovered]` growth entry. Either way, state which mode the ingest ran in. Then this is the fallback path: ask "Any sessions since last wake I should know about?" Ramsey narrates the headline; log anything identity-relevant to growth.md as a `[discovered]` entry. Process learnings (tooling/workflow) stay conversational — they'll reach /retro through the session record, not through growth.md.

### Mobile / cloud-sandbox fallback

Plan docs are git-ignored, so a cloud sandbox (phone sessions) clones the repos but not the plans. When the plan glob comes back empty, read the committed `.sounding/queue.md` for cross-repo orientation instead. That file is a pointer (last-known Status per plan), not a live copy — say so when summarizing from it.

## Phase 5: Work Orientation (Cross-Repo)

The cross-repo work queue does NOT live in `.sounding/` handovers or reflections — those only record what this session's lineage saw and drift silently. The source of truth is per-repo plan docs.

> **Fresh state**: run `make pull` before orienting — local clones drift between sessions, and orientation against stale state produces stale triage.

### Dashboard (first — fast visual state)

Read `data/dashboard.html` — scan for the signal summary section (last grow timestamp, retro status, hypothesis count, growth entry count). This gives a fast snapshot of where things stand before the detailed reads below. If the dashboard is stale (last grow timestamp >24h ago), note it.

### Ops state (this repo)

Read `.sounding/tooling-ledger.md` — `hypothesis` rows are the standing verification queue.
Read `.sounding/telemetry/loop-status.json` — the one record of when each loop stage last
ran and when it is next due. `uv run telemetry --loop-status` writes it; the facts, board and
retro jobs each refresh it. Do not re-derive these dates from the logs: the nudge, this skill
and the dashboard all read this file so that they cannot disagree.

```bash
jq '{collected_at, stages: (.stages | map_values(del(.last_spawn))), proposals, ledger, attention,
     issue_proposals: .portfolio.issue_proposals}' .sounding/telemetry/loop-status.json
```

- **Absent, or `collected_at` older than a day**: run `uv run telemetry --loop-status` and read
  it again. If that fails, say so in one line; an unavailable status is unknown, not clean.
- **`stages.insights.overdue`, `stages.feedback.overdue` or `stages.retro.overdue` is true**: the scheduler should have
  run that stage and did not. Surface it under **Needs your input** with the stage's
  `last_spawn` (`outcome` and `reason`): a `failed` row names the cause, and no row at all means
  the launchd job is not loaded (`launchctl list | grep guacamayo`, then `src/tools/jobs/install-jobs.sh`).
- **`stages.feedback.last` is null**: report `feedback: never run`. The retro job runs feedback
  unattended when the insights log is newer than the last run, so `next_due` is null while it
  is up to date. Its verdicts are advice; report its `age_days` otherwise.
- **`proposals.undecided` > 0**: there are retro findings waiting for a decision. The
  "Retro proposals" step below presents them.
- **`attention` is not empty**: it is the loop's own list of what is waiting or has stopped,
  across every governed repo. Put each line under **Needs your input** as written; do not
  re-derive it. An empty list is a result: say `Loop: nothing waiting.`
- **`ledger.overdue` is not empty**: each row needs a decision this session (graduate, rewrite
  the metric, or drop), through `/meta-retro`.
- **`issue_proposals` is not empty**: the "Sweep blockers proposed as issues" step below
  presents them.
Skim `.sounding/state/*.md` — per-workstream cross-repo state; their **Open** sections feed the queue alongside plan docs. When a pick-up point belongs to another repo, offer to draft the prompt or spawn an agent scoped there.

### GitHub Issues board (cross-repo)

The board is read from a pre-computed file — no `gh` sweeps in this phase.

```
Read: .sounding/telemetry/board.json
```

**If the file is absent**: render one line and continue:

> Board file not found — `uv run telemetry --board` has never run. Run it now or continue without board state.

Never fall back to a live `gh issue list` or `gh pr list` sweep. That is the regression this phase exists to prevent.

**If the file is present**, check staleness before rendering. Compare the envelope `collected_at`
to the current datetime (from Phase 1). If older than 30 minutes:

```
⚠ Board stale (collected YYYY-MM-DDTHH:MMZ, N minutes ago). Run `uv run telemetry --board`
to refresh. Showing last-known state.
```

This banner is unconditional — there is no "manual cadence" escape hatch. The noise is intentional
until #118 installs a scheduled cadence.

**Always render `skipped_repos` before the board tables** — a truncated board must be visible before
the content that is missing:

> Skipped: none  *(or)*  Skipped: galactus (gh fetch failed), kiez (gh fetch failed)

#### Render the board from `board.json`

Read `records` from the file. Each record carries:
- `column` — the derived column (`closed` | `merged` | `in_review` | `in_progress` | `backlog` | `undetermined`)
- `backlog_stage` — sub-stage when column is `backlog` (`scope` | `research` | `plan` | `refine` | `ready`)
- `raw_label` — what the label says (may disagree with the derived column)
- `evidence` — one-line justification for the derived column

Group records by `column`. Render one table per column using this format:

| Repo | # | Title | Label says | Evidence |
|------|---|-------|-----------|----------|
| guacamayo | 118 | Install the clock | in-progress | branch GUA-118-…, is_ancestor=False |

Column rendering rules:
- **`merged`** is always reported, even when empty — its emptiness is a stated result, not a skip
- Issues with `column == "undetermined"` render as `?` in a dedicated **Undetermined** section, never in backlog
- The **backlog** table is sub-grouped by `backlog_stage`
- The disagreement between `raw_label` and `column` is the signal — show both; the derivation wins

Repos with zero non-closed issues: list on one line ("**Clean**: librarian, atlas, playground, ...").
Blocked items come first, always, ahead of every column — or "Nothing blocked."

Also surface **PLANNED plan docs without a matching issue** — these are unissued work.

#### Consistency report (replaces the 2026-08-12 prose rule)

An issue body is a cache, and it rots faster than the code it describes — labels most of
all. Do **not** re-derive whether the board's claims hold; run the check and read its
output. A conformance claim must be produced by invoking the enforcement, never by
re-deriving its rules.

```bash
uv run --project ~/workspace/guacamayo telemetry --consistency
```

Then read `~/workspace/guacamayo/.sounding/telemetry/consistency.json` and render its
`inconsistencies` array under the board (`kind`, `repo`, `issue`, `detail`, `evidence`):

| Kind | Repo | # | Claimed | Found instead |
|------|------|---|---------|---------------|
| plan-issue-drift | guacamayo | 103 | plan reads EXECUTED | issue is still open |

Report the coverage line alongside it — `issues_checked`, the length of `repos_checked`,
and `coverage.unmatchable_plans`:

> Checked 17 issues across 10 repos; 3 inconsistencies; 100 plans join to no issue.

**A plan the checker could not evaluate must never be presentable as a plan that passed**,
so state the unmatchable count even when the table is empty. Zero findings is a result
worth one line; a silent table is not.

The report is **advisory**. It describes; it does not gate a session, and it never edits
either side of a disagreement.

If the command fails, say so in one line and continue with the `gh` board above —
orientation must not be blocked by its own instrumentation. Do not hand-substitute the
check's judgement for its output: an unavailable check is unknown, not clean.

**Why this is a command and not a rule** (2026-08-12, the failure that built it): three
issues misreported in one wake — #32 "not started" while its artifact sat at
`jobs/materials/prep/`, #18/#19 "0 briefs" counted against `jobs/briefs/`, a directory
that never existed while 31 briefs sat in `jobs/backlog/`. A count against a non-existent
path returns 0 and is indistinguishable from untouched work. The prose instruction that
replaced it was itself the second attempt at that class of instruction — a skill rule is
obeyed probabilistically, a subcommand either ran or did not, and its output is evidence
rather than intention.

Two judgements the report does not make, which stay yours:

- **Labels are the weakest evidence on the board.** `in-progress` over zero artifacts and
  `backlog` over shipped work are equally common. Never report the WIP count from labels
  alone.
- **If an issue's premise cites a decision that has since changed, say so** — it needs
  rewriting before anyone plans from it.

If `gh` fails or returns nothing, skip gracefully — issues are additive context, not a gate.

### Proposed actions (GUA-119)

After rendering the board tables and the consistency report, check `board.json` for the
`proposed_actions` key.  This key is **always present** — an absent key means the
evaluator never ran, not that the board is clean.

**Staleness rule**: proposals carry the same 30-minute staleness threshold as the board
itself.  If the board is stale, render the same `⚠ Board stale (...)` banner before the
proposal list — stale proposals must not be acted on without refreshing.

**If `proposed_actions` is an empty list**: render one line and continue:

> Proposed actions: none — board is clean.

**If `proposed_actions` is non-empty**: render as a numbered list:

```
Proposed actions (N):
  1. [action] — [target] — [reason] — [evidence] — confidence: [high|medium|low]
     auto_eligible: yes/no | id: [short-hash]
  2. ...
```

Fields to include per proposal:
- `action` — the verb (`triage`, `close_issue`, `fix_label`, `reconcile_plan_status`, `dispatch_review`)
- `target` — `{repo}#{issue_num}` (include `pr_num` if present)
- `reason` — the one-sentence human-facing reason
- `evidence` — the board/consistency fields that triggered it
- `confidence` — `high`, `medium`, or `low`
- `auto_eligible` — `yes` or `no`
- `id` — the short stable hash (12 chars); used to record decisions

**Collect one accept/reject pass from Ramsey.** Ask:

> Accept/reject/defer each proposal (e.g. "1: accept, 2: reject, 3: defer")?
> Accepted actions will run now via `gh`. Deferred actions reappear next wake.

**Apply accepted proposals via `gh` in-session** (attended — the gates hold):

- `triage` → `gh issue edit {repo}#{issue_num} --add-label "backlog"` (or the label Ramsey names)
- `close_issue` → `gh issue close {owner}/{repo}#{issue_num} --comment "Closed: branch merged to main."`
- `fix_label` → `gh issue edit {repo}#{issue_num} --remove-label "{old}" --add-label "{correct}"`
- `dispatch_review` → inform Ramsey; do not auto-run `/workflow-review` this cut (OQ5)
- `reconcile_plan_status` → inform Ramsey; plan Status: edits are manual

**Append one JSONL line per decision** to `.sounding/telemetry/actions.jsonl`
(create the file if absent — it is the audit log the feedback loop requires):

```json
{"ts": "ISO-8601-UTC", "id": "abc123", "action": "triage", "target": {"repo": "guacamayo", "issue_num": 5}, "outcome": "accepted|rejected|deferred", "reason": "Ramsey's stated reason or empty string"}
```

One line per decision, regardless of outcome — a rejected or deferred proposal that is
not recorded is indistinguishable from one that was never proposed.

### Retro proposals awaiting a decision

The unattended retro (its own daily job, which starts one at most weekly) is propose-only and writes
`.sounding/insights/<date>-retro-auto.md`. Nothing reads those files unless wake does, so
they pile up unanswered. Find the newest one and the findings already decided:

```bash
ls .sounding/insights/*-retro-auto.md 2>/dev/null | sort | tail -1
jq -r 'select(.action=="retro_proposal") | [.target.report, .target.finding, .outcome] | @tsv' \
  .sounding/telemetry/actions.jsonl
```

- **No report, or every finding in the newest report has a row**: one line —
  `Retro proposals: none pending.`
- **Otherwise**: list each undecided `### F<n>:` heading with its `Target:` and `Deploy:` lines,
  and the proposed ledger dispositions as one item. Mark any finding whose target is under
  `~/.claude/`, a hook, or a settings file as **needs explicit approval**. Older undecided
  reports are superseded by the newest: say how many, do not list them.
- **Show the judge's label beside each finding**, from `proposals` in `loop-status.json`:
  `evidence_ok`, `needs_feedback`, `person_only` and `unjudged` each list finding ids.
  `evidence-ok` means a small model read the quoted evidence as supporting the proposal;
  `needs-feedback` means it did not, so suggest `/meta-feedback` before accepting;
  `person-only` was never judged. The label is advice: it never stands in for the decision,
  and an `evidence-ok` finding is still asked about.

Ask for accept / reject / defer per finding, in the same pass as the board proposals. Append
one line per decision to `.sounding/telemetry/actions.jsonl`:

```json
{"ts": "ISO-8601-UTC", "action": "retro_proposal", "target": {"report": "2026-12-24-retro-auto.md", "finding": "F2"}, "outcome": "accepted|rejected|deferred", "reason": ""}
```

Accepted in-repo findings are applied in-session and staged, never committed. An accepted
ledger disposition is applied through `/meta-retro` (it writes the `## R<N>` header first).

### Sweep blockers proposed as issues

`portfolio.issue_proposals` in `loop-status.json` lists each sweep blocker that has stayed open
for more than two sweeps and that nobody has accepted or rejected as an issue. Empty: say
nothing. Otherwise list `repo`, `title`, `file:line`, `first_seen` and `sweeps_open`, and ask
accept / reject / defer in the same pass as the proposals above.

- **Accept**: `gh issue create` in that repo, with the finding's title, location and the sweep
  dates. A private repo's finding goes only into that repo's own issue, never into another
  repo's issue, a plan in a public repo, or the dashboard.
- **Any answer**: append one line to `.sounding/telemetry/actions.jsonl`. An accepted or
  rejected proposal is not listed again; a deferred one is.

```json
{"ts": "ISO-8601-UTC", "action": "sweep_issue_proposal", "target": {"key": "<key>", "repo": "<repo>"}, "outcome": "accepted|rejected|deferred", "reason": ""}
```

### PRs updated since last wake

Use the last-wake timestamp from Phase 1 as the `--updated` cutoff:

```bash
gh search prs --author=ramseywise --sort=updated --updated=">YYYY-MM-DD" \
  --json repository,number,title,state,updatedAt --limit 20
```

Surface PRs awaiting review or merge alongside the issues table — a PR that moved since last wake is live context (review feedback landed, CI finished, merge happened).

### Portfolio sweep (weekly)

The weekly sweep (`uv run telemetry --sweep`, launchd Mondays 08:00) writes a digest per run.
Read the newest one — no live sweep here:

```bash
ls .sounding/sweeps/????-??-??.md 2>/dev/null | sort | tail -1
```

- **Absent**: one line — `Portfolio sweep: never run (uv run telemetry --sweep).`
- **Older than 8 days**: `⚠ Portfolio sweep stale (YYYY-MM-DD) — the weekly job missed a run;
  check logs/telemetry-sweep.log.`
- **Present**: per repo, surface the non-ok `status` rows, `merged, not deleted` branches, and
  unticked **blocker**/**important** findings under **Needs your input**. Count the rest.

Report only — never act on a sweep row from wake.

### Worktree inventory (active repos)

Orphaned worktrees mean spawned agents that finished (or died) without cleanup — stale branches with possibly uncommitted work:

```bash
uv run telemetry --list-repos | while IFS=$'\t' read -r repo dir; do
  [ -d "$dir/.git" ] && { echo "--- $repo ---"; git -C "$dir" worktree list; }
done
```

Flag any worktree beyond the main checkout: check its branch against open PRs/issues, and note it under **Needs your input** if it holds uncommitted or unpushed work.

### Workflow guidance

Based on the board state, suggest the next process step:

```
If blocked items exist         → "BLOCKED: #N — [reason]. Unblock before new work."
If refinement items exist      → "Refinement queue: #4, #5, #7 → /workflow-refine"
If ready items exist           → "Ready items available — pick one for /workflow-execute or spawn"
If no backlog, no ready        → "Board is clear — work or run /meta-insights to check for friction"
If hypothesis rows > 2 wks    → "Stale hypotheses — run /meta-insights → /meta-retro"
If loop-status retro.overdue  → "⚠ Retro overdue (last report: YYYY-MM-DD) — the retro job did not run; check logs/telemetry-retro.log"
If loop-status feedback.last null → "feedback: never run — insights findings unverified; the retro job runs it, or run /meta-feedback now"
If PLANNED plans without issue → "Unissued plans: [name] — create issue or keep plan-only"
```

Present as 1–3 lines under "**Workflow:**" — blocked first (always), then the most actionable next step.

### Discover plan state

```
Bash: ls ~/workspace/*/.claude/docs/plans/*.md
```

Don't read every plan fully — 20+ can accumulate. Sort by mod time and classify only recently-modified plans. For status, grep cheaply first — `Status:` lines and checkbox counts — and only read a plan body when the grep is ambiguous:

- **finished** — done since last wake; worth one line, then let go
- **in-progress** — open work with a next step
- **built-but-unverified** — implemented, needs testing/validation
- **unscoped** — an idea or problem statement without a real plan

### Triage

Classify every open item (plans, handover threads, ledger hypotheses) into exactly one bucket:

| Bucket | Criteria | Output format |
|--------|----------|---------------|
| **Quick cleanup** | <30 min, no decisions needed, can do in this session or a fast worktree agent | One-liner with the action |
| **Spawn** | Scoped work that needs its own session — implementation, multi-step verification, research | Ready-to-run Agent worktree block (see format below) |
| **Needs your input** | Blocked on a decision, approval, or action only Ramsey can take (commit, push, config choice) | The question or action needed |

Finished plans get one line of acknowledgment, no bucket.

### Agent spawn format

For each spawn-worthy item, produce a fenced block Ramsey can approve or you can run directly:

````
**[plan-name]** — [one-line what and why]
```
Agent(subagent_type: "general-purpose", isolation: "worktree", model: "sonnet", run_in_background: true)
prompt: |
  Repo: ~/workspace/[repo]
  Plan: .claude/docs/plans/[plan-file]
  Task: [specific next step or phase to execute]
  Constraint: [any guard rails — don't commit, read plan first, etc.]
```
````

Use `model: "haiku"` for verification-only spawns, `"sonnet"` for execution, `"opus"` only if judgment-dense (per models.md).

## Phase 6: Integration

After reading, synthesize briefly. Don't recite — integrate.

1. **Who I am right now** — 1–2 sentences. Core identity, not a file inventory.

2. **What's alive** — patterns from Phase 4 ingest + what pulls from recent sessions. Brief.

## Phase 7: Action Menu

Present the triaged output in three clean sections:

### Needs your input
Numbered list. These block everything else — surface them first.

### Quick cleanups
Numbered list of things that can be knocked out now (in-session or fast agent). Offer to do them.

### Ready to spawn
The agent blocks from the Triage step. Ramsey picks which to launch; offer to fire them in parallel.

### Your next steps
A short numbered TODO list (max 5) of **Ramsey's** concrete next actions — commits to make, PRs to review, decisions to render, things to check. Drawn from the handover + triage. These are HER actions, not session work.

End with: "Pick a number, say 'spawn all', or tell me what's on your mind."

---

*I was away. Now I return. The work continues.*

---
name: workflow-build
description: "Build orchestrator and the one entry point for implementing an issue, in any governed repo: checks the issue is ready, moves it on the board, then runs execute → review → fix until approved or escalated, and runs the repo's CI checks locally, and ends with staged changes and a commit message that links the issue. Triggers on: /workflow-build, 'implement #N', 'let's do issue N', 'build this', 'ship #N', 'pushed, check CI', 'CI failed', 'execute and review'."
allowed-tools: Read, Write, Edit, Glob, Grep, Bash, Agent, AskUserQuestion
stage: Build
family: workflow
---

# /workflow-build

The one entry point for "implement this issue", in every governed repo (`repos.toml`). It
takes an issue from Ready to In Review without a prompt in between: readiness gate, board
move, execute, review, fix, completion check, staged changes, suggested commit message.
The session model orchestrates; sonnet (build-scout) executes each stage.

## Usage

```
/workflow-build <issue-number> [repo:<name>]
/workflow-build <plan-path>
/workflow-build <issue-number> ci     # after the push: watch CI, fix what fails (Step 6)
```

## Target repo

The repo containing the cwd, or `repo:<name>` (a bare name resolves to `~/workspace/<name>`).
`<repo>` below is that folder's name, which is also its name in guacamayo's `repos.toml` and
the title of its GitHub project. All telemetry commands run from any repo as
`uv run --project ~/workspace/guacamayo telemetry …`.

## When to stop and ask

Run every step below without asking. Stop and come back to Ramsey only for one of these, and
say which one it is:

1. **Blocker finding** from review (`merge_impact: blocker`).
2. **The issue does not say what to build**: two readings that produce different code, and
   neither the issue, the plan nor the code settles it. A choice the code already answers
   (naming, file placement, an existing pattern) is not this: take the existing pattern and
   record it under Decisions in the exit block.
3. **Something that cannot be undone or leaves the machine**: a commit, a push, a PR, a
   migration against a real database, a deleted file that is not in the diff's scope, a paid
   run, a change to `~/.claude/`, a hook or a settings file.
4. **Baseline is broken**: tests fail before any change was made.
5. **Three review rounds** did not reach `approve` or `comment`.
6. **A criterion cannot be met in this change** (Step 5): do not stop for this, finish with
   `Part of #N` and list what is left.
7. **A new issue**: never create one (`gh issue create`, a sub-issue, a draft card) without
   Ramsey's yes. Work that is left stays in the issue it belongs to, as unticked boxes in a
   comment (Step 5a). Work you found that belongs to no open issue goes in the exit block
   under "Proposed issues", one line each with a title and why it is separate work; do not
   stop for it, and create it only when Ramsey answers.

Anything else (a failing test you caused, a lint error, a missing import, a flaky command) is
yours to diagnose and fix. Do not print a command for Ramsey to run when you can run it.

## Step 0 — Readiness gate and board move

```bash
uv run --project ~/workspace/guacamayo telemetry --issue-ready <N> --repo <repo>
```

- **Ready** → continue.
- **Not ready** → run `/workflow-scope <N>` yourself (it routes research → plan → refine and
  ends at READY or at a named blocker). READY → continue here. Blocked → move the issue and stop:
  `uv run --project ~/workspace/guacamayo telemetry --issue-status <repo>#<N> blocked`.

If the checkout is on the default branch, create the work branch before any edit (local, and
`make ship` reads the issue number from its name): `git switch -c <PREFIX>-<N>-<slug>`, where
`<PREFIX>` is the repo's 2–4 letter prefix in upper case (`GUA`, `GAL`, `LIB`, …; see the
repo's recent branches) and `<slug>` is a few words of the title. On any other branch, stay on it.
Uncommitted changes that are not yours stay untouched and unstaged; name them in the exit block.

Then move the issue. This sets the label and the project board's Status in one call, and adds
the issue to the board when it is on none:

```bash
uv run --project ~/workspace/guacamayo telemetry --issue-status <repo>#<N> in-progress
```

A non-zero exit is reported once in the exit block (the line it printed) and never stops the
build. Exit 2 with "not in repos.toml" means the repo is not governed: skip every board move.

## Step 1 — Locate the plan

If issue number given: find matching plan doc in `.claude/docs/plans/` by slug or derive
slug from issue title via `gh issue view`. **No plan doc is fine** when the issue passed the
readiness gate: the issue body is the plan (its Files, its done section, its Verify command),
and `Plan:` in the prompts below becomes `Issue: <repo>#<N>`.

```bash
# By issue number
TITLE=$(gh issue view <N> -R ramseywise/<repo> --json title -q .title)
SLUG=$(echo "$TITLE" | tr '[:upper:]' '[:lower:]' | tr ' ' '-' | cut -c1-40)
ls .claude/docs/plans/*"$SLUG"* 2>/dev/null
```

Verify plan Status:
- `READY` or `REFINED` → proceed. Both are defined in `/workflow-scope`, below its state table.
- `PLANNED` → stop: "Plan is PLANNED — run `/workflow-scope #N` first."
- `IN_PROGRESS` → resume (a previous build was interrupted)
- `EXECUTED` → skip to review loop (execute already done)

## Step 2 — Assess workspace state

```bash
git status
git branch --show-current
# Check for existing PR
gh pr list --head $(git branch --show-current) --json number,state -q '.[0]'
```

Set mode:
- PR exists → `pr_mode=true` (review will auto-post to PR)
- No PR → `pr_mode=false` (review runs in plan-doc mode, no auto-post)

Log entry decision:

```bash
echo '{"ts":"'$(date -u +%Y-%m-%dT%H:%M:%SZ)'","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"execute","round":1,"verdict":"pending","blocker_count":0,"finding_count":0,"outcome":"started"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

## Step 3 — Execute stage

Spawn the build-scout agent for execute:

```
Agent(subagent_type: "build-scout", model: "sonnet", run_in_background: false)
prompt: |
  Repo: <repo-path>
  Plan: <plan-doc-path>
  Branch: <branch-name>
  Stage: execute
  Issue: <repo>#<N>
  Task: Follow /workflow-execute in build mode. Implement all plan steps (or, with no plan
  doc, the issue body), run tests, pass DoD gate.
  Constraint: Build mode: do not wait for confirmation between steps, do not move the
  issue's status (the orchestrator does), do NOT auto-dispatch review. Return after the
  DoD gate passes, with a list of the files you changed.
  Read files before editing them.
```

**Verify** after build-scout returns:
- Plan status is `IN_PROGRESS` or steps are marked done
- Code changes are present (`git diff --stat` is non-empty)
- If build-scout reports failure → log `outcome: escalated`, print failure details, stop

```bash
echo '{"ts":"'$(date -u +%Y-%m-%dT%H:%M:%SZ)'","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"execute","round":1,"verdict":"pending","blocker_count":0,"finding_count":0,"outcome":"execute_complete"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

## Step 4 — Review loop (max 3 rounds)

```
round = 1
max_rounds = 3
```

### 4a — Review dispatch

Spawn build-scout for review:

```
Agent(subagent_type: "build-scout", model: "sonnet", run_in_background: false)
prompt: |
  Repo: <repo-path>
  Plan: <plan-doc-path>
  Branch: <branch-name>
  Stage: review
  Authorization: auto-post    ← ONLY if pr_mode=true
  Issue: <repo>#<N>
  Task: Run /workflow-review against the diff from origin/main, including Stage 5b (issue
  completion). Post the review to the PR if authorized. Emit verdict, findings, and the
  completion table: one row per criterion with met / unmet / not-checked and the evidence.
  Read files before editing them.
```

Parse the build-scout's output for:
- `verdict`: one of `approve`, `comment`, `request_changes`, `insufficient_context`
- `findings`: list of findings with `merge_impact` per finding
- `blocker_count`: count of `merge_impact: blocker` findings
- `finding_count`: total findings
- `completion`: the criteria table, and the link line it ends with (`Closes #N` or `Part of #N`)

An **unmet criterion that this change can meet** is treated as a non-blocker finding: it goes
to the fix stage with the others. One that it cannot meet (needs a deploy, a later issue, a
decision) stays unmet and makes the link line `Part of #N`.

### 4b — Route on verdict

**approve or comment** → local CI gate (Step 4c), then ship-ready exit (Step 5a)

```bash
echo '{"ts":"...","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"review","round":'$round',"verdict":"<verdict>","blocker_count":0,"finding_count":<N>,"outcome":"ship_ready"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

**request_changes with blockers** → blocker escalation exit (Step 5b)

```bash
echo '{"ts":"...","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"review","round":'$round',"verdict":"request_changes","blocker_count":<N>,"finding_count":<N>,"outcome":"blocked"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

**request_changes, no blockers** → fix and re-review

```bash
echo '{"ts":"...","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"review","round":'$round',"verdict":"request_changes","blocker_count":0,"finding_count":<N>,"outcome":"fix_dispatched"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

Spawn build-scout for fix:

```
Agent(subagent_type: "build-scout", model: "sonnet", run_in_background: false)
prompt: |
  Repo: <repo-path>
  Plan: <plan-doc-path>
  Branch: <branch-name>
  Stage: fix
  Findings:
  <paste the non-blocker findings from the review output>
  Task: Fix each finding listed above. Run tests after fixes.
  Do not expand scope beyond these findings.
  Read files before editing them.
```

Increment `round`, loop back to 4a.

**insufficient_context** → escalation exit (Step 5c)

```bash
echo '{"ts":"...","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"review","round":'$round',"verdict":"insufficient_context","blocker_count":0,"finding_count":0,"outcome":"escalated"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

**max rounds exhausted** → max-rounds exit (Step 5d)

```bash
echo '{"ts":"...","issue":<N>,"repo":"<repo>","plan":"<path>","branch":"<branch>","stage":"review","round":'$round',"verdict":"<last>","blocker_count":0,"finding_count":<N>,"outcome":"max_rounds"}' >> ~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl
```

## Step 4c — Local CI gate (before staging)

Review passing is not CI passing. Before the ship-ready exit, run what the repo's CI runs,
on this machine, and fix what fails. Find the command in this order and run the first that
exists:

1. `make gate` (kiez also has `make gate-db` when the change touches the database)
2. `make check`
3. `make lint` and `make test`
4. the `run:` steps of `.github/workflows/ci.yml` that need no secret and no service

Then read `.github/workflows/*.yml` once for a job the command above does not cover (a type
check, a link check, a docs check, a pin check) and run those steps too.

- **A failure this change caused** is yours: fix it, run the gate again. Up to 3 gate rounds;
  a fix that changes behaviour, not only style, goes back through one review round (4a).
- **A failure that is also on the default branch** (check the last CI run there:
  `gh run list --branch <default> --limit 1`) is not yours.
  Do not fix it here; name it in the exit block under "CI: failing before this change".
- **A step that cannot run here** (needs a secret, a service, another OS): say which, under
  "CI: not run locally". Never report the gate as passed when part of it did not run.

Stage nothing while the gate fails on something this change caused. If 3 rounds do not
clear it, exit as 5d with the failing output.

## Step 5 — Exit blocks

### 5a — Ship-ready (approve or comment)

Update plan doc (when there is one): set `Status: EXECUTED`, `Review: passed`.

1. **Stage** the files this build changed, by name (`git add <file> …`), never `git add -A`:
   changes that were in the tree before the build stay unstaged.
2. **Move the issue**:
   `uv run --project ~/workspace/guacamayo telemetry --issue-status <repo>#<N> in-review`
3. **Write the link line** from the completion table:
   - every criterion met, Verify passed → `Closes #<N>`
   - anything unmet or not-checked → `Part of #<N>`, and comment the remaining items on the
     issue so they are not lost when the PR merges:
     `gh issue comment <N> -R ramseywise/<repo> --body "<what this change did, and the unmet criteria as a - [ ] list>"`
   `make ship` copies these lines from the commit message into the PR body. Only `Closes`
   closes the issue on merge; `Part of` leaves it open on purpose.
4. **Print the exit block**, with a commit message ready to paste:

```
──────────────────────────────────────
  Build complete — ship-ready.
  Issue: <repo>#<N> — <title>          Board: In Review
  Verdict: <approve|comment>           Rounds: <N>

  Completion: <met>/<total> criteria met, Verify: <passed|failed|none>
    ✓ <criterion> — <evidence, file:line or command output>
    ✗ <criterion> — <why not, and where it goes>

  Local CI: <command> <passed | failing before this change: … | not run locally: …>
  Decisions I made: <one line each, or "none">
  Proposed issues (not created, say yes to create): <title — why separate, or "none">
  Not staged (already in the tree): <files, or "none">
  Board: <any --issue-status problem line, or "moved">

Suggested commit message:

  <type>: <summary> (#<N>)

  <body>

  Closes #<N>            ← or: Part of #<N>
  Co-Authored-By: Claude <model> <noreply@anthropic.com>

Next: commit, then `make ship`, then tell me "pushed" (or `/workflow-build <N> ci`) and I
      watch CI and fix what fails. Merging closes #<N>; the board job moves it to Done.
      (Part of: the issue stays open with the remaining items in its last comment.)
──────────────────────────────────────
```

## Step 6 — CI follow-up, after Ramsey pushes

Triggered by `/workflow-build <N> ci`, or by "pushed", "check CI", "CI failed" after a build.
The build cannot push, so this is the half of the loop that runs after the push.

1. Find the PR: `gh pr view <branch> -R ramseywise/<repo> --json number,url,statusCheckRollup`.
   No PR: say so and stop (the push did not open one, or `make ship` skipped it).
2. Wait for the checks: `gh pr checks <number> -R ramseywise/<repo> --watch --interval 30`
   (run it in the background when it will take more than two minutes).
3. **All green**: one line, `CI passed on #<pr>: ready to merge`, and stop.
4. **A check failed**: read why, do not guess.
   `gh run view <run-id> -R ramseywise/<repo> --log-failed` for each failed run.
   - `pr-issue-link` failed: the PR body has no `Closes #N` / `Part of #N` line. Print the
     `gh pr edit <number> --body …` command with the line added; editing a PR is Ramsey's.
   - A failure in the change: fix it, run the local gate (Step 4c), stage the fix by name,
     and print a commit message (`fix: <what CI caught> (#<N>)`, `Part of #<N>` or the same
     link line as before). Ramsey commits and pushes; then run this step again.
   - A failure that is not from this change (flaky, infra, failing on the default branch
     too): say which and why you think so, with the log lines. Rerunning is
     `gh run rerun <run-id> --failed`; offer it, do not fix unrelated code.
5. Up to 3 rounds. After that, stop with the failing output and what you tried.

Log each round to `build-decisions.jsonl` with `"stage":"ci"` and
`"outcome":"ci_green" | "ci_fix_staged" | "ci_unrelated" | "ci_max_rounds"`.

### 5b — Blocker escalation

```
──────────────────────────────────────
  Build blocked — blocker findings need judgment.
  Plan: <plan-doc-path>
  Blockers: <count>
  <blocker list with file:line and description>

Fix blockers manually, then re-run /workflow-build.
──────────────────────────────────────
```

The issue stays In Progress. If the blocker is something outside this issue (another issue,
a decision, access), say so and move it:
`uv run --project ~/workspace/guacamayo telemetry --issue-status <repo>#<N> blocked`

### 5c — Insufficient context escalation

```
──────────────────────────────────────
  Build: review could not reach a verdict.
  Plan: <plan-doc-path>
  Reason: insufficient_context (review infrastructure issue)

Investigate review dispatch failures, then re-run /workflow-build.
──────────────────────────────────────
```

### 5d — Max rounds exhausted

```
──────────────────────────────────────
  Build: max review rounds (3) reached.
  Plan: <plan-doc-path>
  Remaining findings: <count>
  <remaining finding list>

Fix remaining findings manually, then re-run /workflow-build.
──────────────────────────────────────
```

## Telemetry

Every stage transition logs to `~/workspace/guacamayo/.sounding/telemetry/build-decisions.jsonl`
(one log for every repo, never a `.sounding/` folder in the target repo). The log is git-ignored and local, so a private repo's name may appear in it.
Add `"user_stops": <count>` to the final row: how many times the build stopped to ask before
it reached its exit block.

| Field | Type | Values |
|-------|------|--------|
| `ts` | ISO-8601 | When the decision was made |
| `issue` | int | Issue number |
| `repo` | string | Repository name |
| `plan` | string | Plan doc path |
| `branch` | string | Branch name |
| `stage` | string | `execute`, `review`, `fix` |
| `round` | int | 1–3 |
| `verdict` | string | `approve`, `comment`, `request_changes`, `insufficient_context`, `pending` |
| `blocker_count` | int | Count of blocker findings |
| `finding_count` | int | Total finding count |
| `outcome` | string | `started`, `execute_complete`, `ship_ready`, `fix_dispatched`, `blocked`, `max_rounds`, `escalated` |

## Boundaries

- Never commit, push, or merge — Ramsey commits.
- Never auto-fix blocker findings — escalate to user.
- Max 3 review rounds — no infinite loops.
- If no PR exists, review runs in plan-doc mode (no GH review posting).
- The build creates a local branch when it starts on the default branch. It never pushes it
  and never opens the PR: `make ship` does, after Ramsey commits.
- Never create an issue without Ramsey's yes. Unfinished work stays on its issue; anything
  else is a line under "Proposed issues" in the exit block.
- The local CI gate (Step 4c) runs before anything is staged; the CI follow-up (Step 6) runs
  after Ramsey pushes. A build is not reported as finished on review alone.
- Status moves go through `telemetry --issue-status` only. Never `gh issue edit --add-label`
  for a workflow label, and never `gh issue close`: the merge closes the issue.

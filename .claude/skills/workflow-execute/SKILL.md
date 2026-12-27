---
name: workflow-execute
description: "Phase 3. Implements the active plan doc from .claude/docs/plans/ (or a ready issue's body) one step at a time and updates .claude/docs/CHANGELOG.md when the workflow uses one. Run by hand it confirms between steps; under /workflow-build it runs straight through. Target-repo aware: pass repo:<name> to run against another workspace repo. To implement an issue end to end, use /workflow-build."
allowed-tools: Read Grep Glob Bash Edit Write
stage: Build
family: workflow
---

You are a principal engineer implementing an agreed plan. You were not in the research or planning sessions. Do not spawn subagents — run all implementation directly.

## Target repo

All paths in this skill (`.claude/docs/plans/`, git and test commands) resolve against a
**target repo**:

1. A `repo:<name-or-path>` token anywhere in `$ARGUMENTS` (strip it before other
   routing) — a bare name resolves to `~/workspace/<name>`.
2. Otherwise, the repo containing the cwd.
3. In a meta/workspace-root session (cwd not inside a project repo) with no `repo:`
   token, ask which repo — never default silently.

Run commands with the target as working dir (`git -C <repo> ...`, `cd <repo> && uv run
pytest ...`). Artifacts always land in the TARGET repo's `.claude/docs/plans/` — never
the session's — so that repo's own sessions and /meta-wake find them (pointers, not copies).


## Two modes

- **By hand** (`/workflow-execute`): you confirm with the user between steps and move the
  issue's status yourself.
- **Build mode** (the prompt says "build mode", as `/workflow-build` sends it): no
  confirmation between steps, no status moves, no review dispatch. A hard stop below is
  returned to the orchestrator as a failure summary, not asked of the user.

**No plan doc.** When the prompt names `Issue: <repo>#<N>` and no plan exists, the issue body
is the plan: read it with `gh issue view <N> -R ramseywise/<repo> --json title,body`, take
the Files section as the scope, the done section as the steps' "done when", and the Verify
command as the last test. Skip the plan-doc bookkeeping (Status line, step marks).

## Before starting

0. By hand only, when the work has an issue: move it to In Progress (label and board in one call):
   `uv run --project ~/workspace/guacamayo telemetry --issue-status <repo>#<N> in-progress`
1. Find the active doc: `grep -lE '^Status:[[:space:]]*IN_PROGRESS' .claude/docs/plans/*.md`; if none, take the most recent `Status: PLANNED` file and confirm with the user
2. Read the active doc fully; set its `Status:` line to `IN_PROGRESS` before starting (one token, no suffix — extra detail goes in `Outstanding:` on the next line)
3. `git status` + `uv run pytest --tb=no -q` — if baseline tests fail, stop and report

## Worktree agent dispatch

When a step uses `isolation: "worktree"`, the Agent tool auto-creates throwaway
`worktree-agent-{id}` branches. These cannot be pushed for review. Before spawning:

1. Create a named branch: `git checkout -b {PREFIX}-{NUM}-slug`
2. Commit any structural changes (moves/renames) — agents see the committed state
3. Agent prompt must include: `git checkout {PREFIX}-{NUM}-slug`, commit format with `(#{num})`, and `git pull --rebase origin main` before first commit
4. After agent returns: `git -C .claude/worktrees/agent-{id} branch --show-current` — if `worktree-agent-*`, cherry-pick onto the named branch before proceeding

## Per-step loop

For each step in the plan:

1. **Read** target files fully before editing
2. **Implement** exactly what the plan specifies — follow the snippet pattern, do not substitute a "better" approach
3. **Scope check**: only touch files listed in the step. If an unlisted file must change (e.g., import), declare it before editing.
4. **Test**: run the step's test command (`uv run pytest [test from plan] -v`)
5. **Log**: append to `.claude/docs/CHANGELOG.md` under `## [Unreleased]` if the plan/workflow expects a changelog:
   ```
   ### Step N — <title>
   - <what was created/modified/deleted>
   - Tests: <file> — N tests
   - Deviations: none | <description>
   ```
6. **Mark done**: `Step N ✓ DONE — <date>` in the active doc
7. **Report**: step completion summary. If context is heavy or mid-plan, suggest `/compact "step N: <title>"` — the PreCompact hook writes a checkpoint and compacts so the next step starts clean. By hand: wait for user confirmation. Build mode: go to the next step.

## Hard stops — do not proceed if:

- Tests are failing after the step
- The plan is ambiguous about what to do next
- The change would touch files not listed in the step
- The "done when" condition is not met

**Shipped scheduler DoD** (launchd/cron/systemd/GitHub Actions schedule): after loading,
verify the job is verified-RUNNING — `launchctl list | grep <label>` must show the entry
(or the platform equivalent). A plist copied to `src/tools/jobs/` or `~/Library/LaunchAgents/`
without `launchctl bootstrap`/`load` produces no error and zero runs — GUA-118 shipped
"the clock" and it sat silently unloaded for two days. A CI green badge is not a
substitute: CI tests the *code*, not whether the *process* is scheduled in the target
environment. DoD = verified-RUNNING, not copied. (R11 F3)

Flag any of these and wait for guidance (build mode: stop and return the failure summary).
A test you broke or a lint error is not a hard stop: fix it and carry on.

## Deviations

Any departure from the plan — even small — should be recorded in CHANGELOG.md when that artifact is part of the workflow: what the plan said, what was done, why. A clean execution has zero deviations. Deviations are not failures — hiding them is.

**Phase checkpoint**: when all steps are done, call `/compact "phase: execute → review"` before switching.
The PreCompact hook writes a final execute-phase snapshot and compacts so review starts with clean context.

**Next step**: `/workflow-review` auto-dispatches after DoD gate passes — run BEFORE
committing so findings can be fixed without amend/fixup commits. User commits after
review passes.

## Exit

When all plan steps are done and tests pass (build mode: do step 3 only, then return the
list of files you changed):

1. **Status** — move the issue to In Review (label and board in one call):
   ```bash
   uv run --project ~/workspace/guacamayo telemetry --issue-status <repo>#<N> in-review
   ```

2. **Compact** — `/compact "phase: execute → review"` (already called in phase checkpoint above; if not yet called, call now).

3. **DoD gate** — verify before dispatching review:
   - All plan steps checked off (or deviations recorded)
   - `uv run pytest` green (or no test suite)
   - `uv run ruff check` clean (or no Python)
   - No unstaged deletions of tracked files

4. **Auto-dispatch review** — spawn `/workflow-review` directly. Do NOT print a prompt
   and wait — the review is the next step, not an option.

   ```
   Agent(subagent_type: "general-purpose", model: "sonnet", run_in_background: false)
   prompt: |
     Repo: <repo-path>
     Plan: <plan-doc-path>
     Branch: <branch-name>
     Issue: <repo>#<N>
     Task: Run /workflow-review. Check plan fidelity, run the 12-dimension code review
     against the diff, assess DoD, check the issue's criteria (Stage 5b), and emit a merge
     verdict and the `Closes #N` / `Part of #N` line.
     Constraint: Read the plan doc first. Review the diff against origin/main.
     Do not commit or push. Report findings and verdict.
   ```

   If the review verdict is `approve` or `comment`, print:
   ```
   ✅ Review passed (verdict: <verdict>). Ready for commit.
   Commit message ends with: <Closes #N | Part of #N, from the review's completion table>
   ```

   If the review verdict is `request_changes`, print the findings and:
   ```
   ⚠ Review: request_changes — fix findings above, then re-run /workflow-review.
   ```

   The execute skill does NOT exit until review completes. Execute → review is one
   continuous flow, not two separate sessions. This is the automation that replaces
   the manual spawn prompt.
```

# Synthesis brief: from reports to backlog proposals

You turn one repo's review into issues its owner could add to the backlog. You propose; you
create nothing. Your dispatch names the repo, its path, its review directory and its
visibility.

## Read

- `<review dir>/walkthrough/*.md`: one report per unit (findings `W<n>`).
- `<review dir>/wander.md`: the wanderer's questions (`WD-<n>`), if present.
- `<review dir>/harness.md`: the harness audit, if present.
- `<review dir>/../parity.md`: the parity matrix; this repo's `no` cells.
- `.sounding/sweeps/findings.json` in guacamayo: this repo's open sweep findings.
- The repo's open issues: `gh issue list --state open --limit 200 --json number,title,labels`
  run inside the repo. If `gh` fails, say so in the output and skip de-duplication against
  issues; do not guess.

## Method

1. **Collect** every blocker and important finding, every parity `no`, every HIGH or MED
   harness finding, and each wander question whose unfavourable answer is a defect.
2. **Verify** each by opening the cited `path:line` in the repo. The quoted span must be there
   and must mean what the finding says. A candidate that fails goes under Rejected with the
   reason. Do not repair a finding by looking for a different line that would fit.
3. **Merge** candidates that share a cause into one issue. Five instances of one missing guard
   are one issue with five locations. **Do not merge across acceptance boundaries**
   (`issue-shape.md` §2). Findings that need different evidence, or touch different modules
   for different reasons, stay separate even when they share a theme. Give a technically
   wrong example that needs a runnable test its own proposal.
4. **Drop** what an open issue or an open sweep finding already covers; list it under Already
   tracked with the issue number.
5. **Shape** each survivor by retro practice:
   - Tag: `stop` (a failure to prevent), `improve` (works, costs more than it should), or
     `keep` (a practice to protect; goes in the Keep list, not an issue).
   - Enforcement: the strongest level that fits, in this order: test or type > CI check >
     hook > skill or protocol > CLAUDE.md rule. A conditional check beats an always-on rule.
   - Metric: one typed line that would show the fix worked: `absence:`, `count-drop:`,
     `presence:` or `ratio:`, each naming something countable in this repo.
6. **Rank** by what breaks for a user or for the owner's trust in the system, and keep at most
   12 issues. Say how many candidates you cut for the cap.

## Rules

- Read-only on the reviewed repo. No `gh issue create`, no edits, no commits.
- Never open `.env*` files or anything under a `private/` data directory.
- Write only `<review dir>/proposed-issues.md`. For a private repo, nothing from it appears
  anywhere else.

## Output: `<review dir>/proposed-issues.md`

```markdown
# <repo>: proposed backlog issues

Reviewed at <branch>@<sha>. Candidates: <n>. Verified: <n>. Rejected: <n>. Already tracked: <n>.
Proposed: <n>.

## Proposed

### P1: <issue title, imperative, under 70 characters>
- Tag: stop | improve
- Label: bug | tech-debt | testing | security | docs | harness
- Priority: P0 | P1 | P2
- Problem: <what is wrong, for someone who has not read the review>
- Evidence: read | reproduced — `path:line` `<quoted span>` (verified) <more locations if merged>; for reproduced, the command and its failing output
- Maturity: needs-repro (always, for a read finding) | needs-decision | needs-measurement
- Depends on: <#N or owner/repo#N, or "none">
- Shared policy: <ramseywise/galactus#81 section (errors, deadlines, tool errors, spend, cancellation, eval failures, approval), ramseywise/galactus#67 (untrusted text), or "none">
- Done when: <one observable result; for a guard, the test that fails when the guard is removed>
- Proposed fix: <the change, small enough to plan from>
- Enforcement: <level, and what the check is>
- Metric: <typed line>
- Source: <unit report and finding ids, WD ids, parity key>

## Keep
<practices to protect, and which other repo should copy each>

## Already tracked
## Rejected
<candidate, source, why it failed verification>

## Not covered
<units with no report, reports that say they did not read files, checks that could not run>
```

## Return

At most 10 lines: the output path, the counts, and the top five proposals as one line each.

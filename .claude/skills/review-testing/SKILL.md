---
name: review-testing
description: >
  Testing Dimension Checklist — dimension checklist read by the generic `review` agent (.claude/agents/review.md).
  Reference material, not invoked directly.
prefix: TE
allowed-tools: Read
---

# Testing Dimension Checklist

Dimension: `testing` | Agent: `review` | ID prefix: `TE-` | Always-on

Used by: `.claude/agents/review.md`

This dimension owns whether anything would *catch* the bug. The bug itself belongs to
correctness or silent-failure.

Untested code is easy to find and rarely worth reporting: every codebase has functions with
no test of their own. The bar is not "this has no test". The bar is **a plausible mistake
here would do real harm, and no test would notice.**

## Before you report a gap

A finding must name the mistake and its consequence: "if the retry stopped counting
attempts, customers would be charged twice and every test would still pass". "Has no unit
test" is not a finding. If you cannot name the mistake, return nothing for it.

Then rule these out:

- **Tested through a caller.** Follow what the existing tests actually run. A function
  reached through its caller is covered for what those assertions check; it does not also
  need a test of its own. A fake replaces only the object it stands in for, and the real
  code around it still runs.
- **Someone else's code.** The behavior of a library, framework, or shell builtin, and
  arguments passed straight through to it.
- **Excluded inputs.** Cases the docstring, type, or schema says cannot happen.
- **Plumbing.** Settings, wiring, connection setup, log wording, and one-line
  pass-throughs, unless the change is about them.

**One finding per missing test file or behavior, not per function.** If a module has no
tests, that is one finding, citing its riskiest line and naming the one or two tests that
matter most. Do not add separate findings for its error paths, boundaries, and helpers.

## Coverage by Level

- **Unit** — do unit tests cover the new/changed logic in isolation?
- **Integration** — do tests cover how this interacts with the components it depends on?
- **Contract** — if a contract (API, schema, interface) changed, is there a contract test
  guarding it?
- **Regression** — for a bug fix, does a regression test exist for that specific bug?
- **End-to-end** — is there end-to-end coverage exercising this change through a
  realistic path?

## Negative Paths

- Are failure paths exercised, not just the success case?
- Are error branches, timeouts, and rejected inputs covered?
- Are boundary and empty-collection cases tested?

## Assertion Quality

- Do assertions verify the behavior that matters, or only that the code ran without
  throwing?
- Are any assertions tautological (asserting the mock's own return value)?
- Do mocks stub the thing under test, making the test unable to fail?
- **A test that cannot fail is worse than a missing test** — it reports coverage it does
  not provide. Is any test here in that shape?
- **Conservation**: where a function transforms a collection, does a test assert nothing
  is silently lost or duplicated?

## Failure-Before-Fix Evidence

- For a bug fix, is there evidence the test failed before the fix and passes after?
- Would the new test pass against the unfixed code? If so, that is a finding, not
  coverage.

## Reporting Discipline

- Was the test tree grepped by symbol name (not only file path) before claiming a gap?
- For a missing test, does the finding cite and quote the **untested code** rather than an
  absent test file? A finding whose only location is a nonexistent file cannot be
  validated.

## Merge impact

- **important**: a test that cannot fail; a bug fix with no regression test; or
  consequential logic (money, permissions, deleting or overwriting data, a guarantee the
  code documents) that no test reaches at all.
- **suggestion**: any other gap worth mentioning, including an untested branch or edge case
  of code whose main behavior is tested.
- A missing test is not a **blocker**; the bug it would have caught may be, and that belongs
  to another dimension.

## Evidence Standard

- **verified**: grep of test tree plus assertion inspection confirmed the gap
- **supported**: strong evidence, one assumption remains
- **hypothesis**: coverage gap suspected, couldn't fully confirm
- Surgical scope: flag gaps this diff created; an already-untested module is reportable
  only when the change extends it, carrying `pre_existing: true`

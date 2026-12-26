"""The definition and calculation version of every registered signal (#195).

`signals.py` attaches each entry here to the `Signal` of the same name, beside its
resolver. `docs/signals.md` is rendered from the result (`uv run telemetry --signal-docs`),
and `tests/telemetry/test_signal_definitions.py` fails when a registered signal has no
entry, when an entry names no signal, or when the page differs from the registry.

When a resolver's meaning changes, raise `version` and add a line to `changes` in the same
commit. Readings are stored with the version that produced them (`experiment_verdicts.versions`),
graduation does not count a streak across a version change, and the trajectory shows a break.

"The store" below is the session fact store, `sessions.db`. A signal is rebuildable when
a past reading can be computed again from the store alone.
"""

from __future__ import annotations

from telemetry.signal_types import PER_100_SESSIONS, PER_100_TOOL_CALLS, PERCENT, Definition

_SESSIONS = "`sessions` rows in the window"
_NO_AUTOMATED = (
    "(2026-12-26): sessions no person ran (review driver, sweep, eval, temp directory) are "
    "left out. They were most of the store's new sessions from 2026-12-17."
)
_NO_FIXTURES = "(2026-12-26): rows that hook tests wrote are left out."
_NO_SESSIONS = "None when the window has no sessions with the column filled."
_NOT_CAPTURED = (
    "The columns were added on 2026-12-26. PRs and issues are filled again on each collection "
    "(the newest 300 per repo); a session only while its transcript is kept, so the oldest branch is from 2026-10-02."
)
_ISSUE_WINDOW = (
    " In a window, an issue or a PR counts by the day it was opened, a session by the day it ran."
)
_FILES_TODAY = (
    "Reads files as they are when it runs. A past reading cannot be computed again unless "
    "the repo is checked out at that date."
)
_HOOK_LOG = (
    "Reads `.sounding/telemetry/.hook-log.jsonl`, which is outside the store. A past reading "
    "can be computed again only while the log keeps those rows."
)


def _file_claim(where: str, pattern: str, counted: str) -> Definition:
    """The definition shared by the repo-file signals: files matching a pattern."""
    return Definition(
        sources=f"Files at {where} in the workspace, as they are today.",
        calculation=f"Number of those files whose text matches `{pattern}` (any case): {counted}.",
        denominator="None: a count of files.",
        count=True,
        missing=(
            "None when the workspace or the repo folder is absent, or when no file matches "
            "the path. A file that cannot be read is skipped."
        ),
        rebuildable=False,
        rebuild_note=_FILES_TODAY,
    )


def _hook_block(hook: str) -> Definition:
    return Definition(
        sources=f"`.hook-log.jsonl` rows whose `hook` is `{hook}`.",
        calculation="Number of those rows with `exit_code` 2 (a block).",
        denominator="None: a count of events.",
        count=True,
        missing=(
            "None when the hook wrote no rows in the window, even if other hooks did: a hook "
            "that is not installed is silent in the same way as one with nothing to block."
        ),
        rebuildable=False,
        rebuild_note=_HOOK_LOG,
        version=2,
        changes=(f"v2 {_NO_FIXTURES}",),
    )


def _unlinked_prs(population: str) -> Definition:
    return Definition(
        sources=f"`prs` rows with `merged` = 1{population}; the `body` column.",
        calculation="Number of those PRs whose body has no `Closes #N` or `Fixes #N` (any case).",
        denominator="None: a count of PRs.",
        count=True,
        missing="None when the window has no such merged PR.",
        rebuildable=True,
        rebuild_note="From the `prs` table, which keeps each PR's body as last collected.",
    )


DEFINITIONS: dict[str, Definition] = {
    "bash-antipatterns": Definition(
        sources=f"{_SESSIONS}; the `bash_antipatterns` column.",
        calculation=(
            "The value at position n // 2 of the sorted per-session counts: the median, "
            "taking the upper of the two middle values when n is even."
        ),
        denominator="None: a per-session statistic over sessions with the column filled.",
        missing=f"{_NO_SESSIONS} A session with a NULL count is left out, not counted as 0.",
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
    ),
    "p90-output-tokens": Definition(
        sources=f"{_SESSIONS}; the `output_tokens` column.",
        calculation="The value at position round(0.9 × (n − 1)) of the sorted per-session totals.",
        denominator="None: a per-session statistic over every session in the window.",
        missing="None when the window has no sessions. A NULL total counts as 0.",
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
    ),
    "execution-sessions-with-skills": Definition(
        sources=(
            f"{_SESSIONS} with `session_intent` = execution; the skills each one ran "
            "(`skill_costs`), classified by `catalogue.is_guardrail_skill`."
        ),
        calculation="100 × sessions that ran at least one guardrail skill ÷ execution sessions.",
        denominator="Execution sessions in the window.",
        missing="None when the window has no execution session.",
        rebuildable=True,
        rebuild_note=(
            "The list of guardrail skills lives in code, so a rebuild gives the current "
            "version's reading for past sessions."
        ),
        version=3,
        changes=(
            (
                "v2 (2026-12-24): `proto-*` skills and `workflow-build` count as guardrail skills. "
                "Readings before and after are not comparable."
            ),
            f"v3 {_NO_AUTOMATED}",
        ),
        unit=PERCENT,
    ),
    "top-session-cost-concentration": Definition(
        sources=f"{_SESSIONS} with `max_context` filled; the `cost_units` column.",
        calculation="100 × cost of sessions whose `max_context` is 150,000 or more ÷ total cost.",
        denominator="Total `cost_units` of sessions with `max_context` filled.",
        missing=(
            "None when no session has `max_context`, or when the total cost is 0. Sessions "
            "from before the column existed are left out of both sides."
        ),
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
        unit=PERCENT,
    ),
    "fable-tokens-in-non-verdict-skills": Definition(
        sources=(
            f"{_SESSIONS}; the `model_tokens_buckets` column (JSON, model name to tokens by "
            "input, output, cache read, 5-minute and 1-hour cache write), priced in USD with "
            "librarian's price table (`src/librarian/pricing.py`)."
        ),
        calculation=(
            "100 × USD on models whose name contains `fable` ÷ USD on all models. The name "
            "is historical: the value is a share of all cost, not of non-verdict skills."
        ),
        denominator="Total USD of the fully priced sessions in the window.",
        missing=(
            "None when no session in the window is fully priced, or the total is 0. A session "
            "without buckets (parsed before 2026-12-26) is left out, and so is a session with "
            "any model the price table does not list (its `unpriced_models`): it is counted "
            "as unpriced, never priced at 0."
        ),
        rebuildable=True,
        rebuild_note=(
            "Prices are read when the signal runs, so a rebuild prices past sessions at "
            "today's table. Buckets exist only for sessions parsed from 2026-12-26."
        ),
        version=3,
        changes=(
            f"v2 {_NO_AUTOMATED}",
            (
                "v3 (2026-12-26): USD from token buckets. Until v2 the `models` column held "
                "request counts, so the value was Fable's share of requests, not of cost."
            ),
        ),
        unit=PERCENT,
    ),
    "file-not-found-errors": Definition(
        sources=f"{_SESSIONS}; the `tool_errors` column (JSON, error kind to count).",
        calculation="Sum of the counts under every error kind containing `file_not_found`.",
        denominator="None: an absolute count, so it grows with the window.",
        count=True,
        missing=(
            "None when no session in the window has a readable `tool_errors` value. A "
            "session with none recorded adds nothing."
        ),
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
    ),
    "file-not-found-per-100-sessions": Definition(
        sources=f"{_SESSIONS}; the `tool_errors` column.",
        calculation="100 × `file-not-found-errors` ÷ sessions that recorded any tool error.",
        denominator=(
            "Sessions with a non-empty `tool_errors` value. Sessions with no tool error at "
            "all are not in it, so the rate is per session that had an error."
        ),
        missing="None when no session in the window recorded a tool error.",
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
        unit=PER_100_SESSIONS,
    ),
    "agent-calls-model-set": Definition(
        sources=f"{_SESSIONS}; the `agent_calls` and `agent_calls_model_set` columns.",
        calculation="100 × Agent calls that passed `model:` ÷ Agent calls.",
        denominator="Agent calls in sessions where `agent_calls` is filled.",
        missing=(
            "None when no such session made an Agent call. Sessions parsed before the "
            "columns existed carry NULL and are left out."
        ),
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
        unit=PERCENT,
    ),
    "unique-hooks-in-pass-log": Definition(
        sources="Rows of `.sounding/telemetry/.hook-pass-log.jsonl`; the `hook` field.",
        calculation="Number of distinct hook names.",
        denominator="None: a count of hooks.",
        count=True,
        missing="None when the log has no rows in the window. It has had none since 2026-09-01.",
        rebuildable=False,
        rebuild_note="Reads a log outside the store.",
        version=2,
        changes=(f"v2 {_NO_FIXTURES}",),
    ),
    "unique-hooks-in-hook-log": Definition(
        sources="Rows of `.sounding/telemetry/.hook-log.jsonl`; the `hook` field.",
        calculation="Number of distinct hook names.",
        denominator="None: a count of hooks.",
        count=True,
        missing="None when the log has no rows in the window.",
        rebuildable=False,
        rebuild_note=_HOOK_LOG,
        version=2,
        changes=(f"v2 {_NO_FIXTURES}",),
    ),
    "co-authored-by-in-drafted-commits": Definition(
        sources="`git_activity` rows in the window; the `commits_claude_trailer` column.",
        calculation="Sum of the column: commits carrying a Claude co-author trailer.",
        denominator="None: a count of commits.",
        count=True,
        missing="None when no row in the window has the column filled.",
        rebuildable=True,
        rebuild_note="From the `git_activity` table.",
    ),
    "silent-swallow-findings": Definition(
        sources="`findings` rows in the window; the `title` and `category` columns.",
        calculation="Number of findings whose title or category contains `silent` or `swallow`.",
        denominator="None: a count of findings, so it grows with how much was reviewed.",
        count=True,
        missing="None when the window has no findings at all.",
        rebuildable=True,
        rebuild_note="From the `findings` table.",
    ),
    "worktree-commit-blocks": _hook_block("risky_git_guard"),
    "stop-hook-e2e-false-blocks": _hook_block("task_complete_check"),
    "bash-antipatterns-mean": Definition(
        sources=f"{_SESSIONS}; the `bash_antipatterns` column.",
        calculation="Sum of the per-session counts ÷ sessions, rounded to 1 decimal.",
        denominator="Sessions with the column filled.",
        missing=f"{_NO_SESSIONS} A session with a NULL count is left out, not counted as 0.",
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
    ),
    "file-not-found-per-100-tool-calls": Definition(
        sources=f"{_SESSIONS}; the `tool_counts` and `tool_errors` columns (JSON).",
        calculation="100 × `file_not_found` errors ÷ tool calls, over sessions with a tool call.",
        denominator="Tool calls: the sum of every count in `tool_counts`.",
        missing=(
            "None when no session in the window has tool counts. A session with tool calls "
            "and no recorded errors counts as zero errors."
        ),
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
        unit=PER_100_TOOL_CALLS,
    ),
    "agent-calls-on-session-default": Definition(
        sources=(
            f"{_SESSIONS}; the `agent_spawns` column (JSON, one entry per Agent call) and the "
            "`project` column. Also the agent files of each session's project "
            "(`.claude/agents/`) and of `~/.claude/agents/`, as they are today."
        ),
        calculation=(
            "100 × calls with no `model:` on the call and no `model:` pinned in the agent "
            "file ÷ resolvable calls. `model: inherit` is not a pin."
        ),
        denominator=(
            "Resolvable Agent calls: those that pass `model:`, plus those whose session "
            "project folder still exists. Forks are left out; their model is not a choice."
        ),
        missing=(
            "None when no call in the window can be resolved. A call with no `model:` whose "
            "project folder is gone is left out of both sides."
        ),
        rebuildable=False,
        rebuild_note=(
            "The agent files are read as they are today, so a pin added later counts for "
            "earlier calls."
        ),
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
        unit=PERCENT,
    ),
    "heavy-sessions-without-todowrite": Definition(
        sources=f"{_SESSIONS}; the `tool_counts` column.",
        calculation="100 × heavy sessions with no TodoWrite call ÷ heavy sessions.",
        denominator="Heavy sessions: 100 or more tool calls.",
        missing=(
            "None when the window has no heavy session, or when no session in it calls "
            "TodoWrite at all: the store cannot tell an unused tool from a missing one."
        ),
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
        unit=PERCENT,
    ),
    "non-event-action-rows-per-day": Definition(
        sources="Rows of `.sounding/telemetry/actions.jsonl`; the `ts` and `outcome` fields.",
        calculation="Rows with outcome `declined` ÷ days, rounded to 1 decimal.",
        denominator="Days that have at least one action row. Days with none are not counted.",
        missing=(
            "None when the window has no action rows, so a stopped scheduler does not read "
            "as an improvement. A row with no `ts` is left out."
        ),
        rebuildable=False,
        rebuild_note="Reads a log outside the store; rebuildable from the log while it is kept.",
    ),
    "update-ref-coverage-in-galactus-destructive_cmd_guard": _file_claim(
        "`galactus/.claude/hooks/destructive_cmd_guard.sh`",
        "update-ref",
        "1 when the guard names the command, 0 when it does not",
    ),
    "co-authored-by-rule-in-claude.md": _file_claim(
        "`*/CLAUDE.md` (one per repo folder)", "Co-Authored-By", "repos whose file states the rule"
    ),
    "re-derive-clause-in-retro-step-0": _file_claim(
        "`guacamayo/.claude/skills/meta-retro/SKILL.md`",
        "re-derive",
        "1 when the clause is present",
    ),
    "update-ref-coverage-in-risky_git_guard": _file_claim(
        "`.claude/hooks/*.sh` at the workspace root",
        "update-ref",
        "hook files naming the command. The hook this was written for is retired",
    ),
    "prose-gate-instructions-in-skills": _file_claim(
        "`guacamayo/.claude/skills/*/SKILL.md`",
        "gate|unskippable",
        "skill files that still carry a prose gate",
    ),
    "daily-telemetry-capture-in-guacamayo": _file_claim(
        "`guacamayo/logs/telemetry-facts.log`", ".", "1 when the log exists and is not empty"
    ),
    "duplicate-active-ledger-signals": Definition(
        sources="`guacamayo/.sounding/tooling-ledger.md`, as it is today: every table line.",
        calculation="Number of signal names that appear in the typed metric of more than one line.",
        denominator="None: a count of signal names.",
        count=True,
        missing="None when the workspace or the ledger file is absent.",
        rebuildable=False,
        rebuild_note="Reads the ledger as it is today; the file is not under version control.",
    ),
    "todowrite-in-heavy-sessions": Definition(
        sources=f"{_SESSIONS}; the `tool_counts` column.",
        calculation="Number of heavy sessions (100 or more tool calls) with no TodoWrite call.",
        denominator="None: an absolute count, so it grows with the window.",
        count=True,
        missing="None when the window has no heavy session.",
        rebuildable=True,
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
    ),
    "meta-feedback-run-age-days": Definition(
        sources="`guacamayo/.sounding/telemetry/feedback-log.md`: its `# Feedback Run — <date>` headers.",
        calculation="Days from the newest header date to today (UTC).",
        denominator="None: a number of days.",
        missing="None when the workspace or the log is absent, or the log has no run header.",
        rebuildable=False,
        rebuild_note="Depends on the clock and on a file outside the store.",
    ),
    "skill-candidate-patterns": Definition(
        sources=f"{_SESSIONS}; the `tool_sequence` column, through `skill_candidates.py`.",
        calculation=(
            "Number of reported skill candidates, at most 10: step sequences of length 3 to 5 "
            "seen in 5 or more execution sessions that ran no skill, overlaps merged."
        ),
        denominator="None: a count of patterns.",
        count=True,
        missing=(
            "None when the window has no sessions, or when every session's `tool_sequence` "
            "is NULL (not yet migrated)."
        ),
        rebuildable=True,
        rebuild_note="The detection thresholds live in code, so a rebuild uses today's.",
        version=2,
        changes=(f"v2 {_NO_AUTOMATED}",),
    ),
    "merged-prs-without-closing-links": _unlinked_prs(""),
    "human-merged-prs-without-closing-links": _unlinked_prs(" and `is_bot` = 0"),
    "human-merged-prs-with-closing-link-pct": Definition(
        sources="`pull_requests` rows with `merged` = 1 and `is_bot` = 0; the `closes` column.",
        calculation="100 × those PRs whose `closes` lists at least one issue ÷ those PRs.",
        denominator="Human-merged PRs whose closing references were captured.",
        missing=f"None when no such PR has `closes` filled. {_NOT_CAPTURED}",
        rebuildable=True,
        rebuild_note="From `closes` as last collected.",
        unit=PERCENT,
    ),
    "cost-per-closed-issue": Definition(
        sources=(
            "`issues` rows with `state` = CLOSED; `pull_requests.closes` and `head_ref`; "
            "`sessions.branch` and `cost_units`." + _ISSUE_WINDOW
        ),
        calculation=(
            "Sum of `cost_units` of the sessions joined to closed issues ÷ those issues. A "
            "session joins the PR whose branch it worked on and that was still open that day. "
            "When the PR closes several issues, the session's cost is split evenly between them."
        ),
        denominator="Closed issues with at least one joined session.",
        missing=(
            "None when no closed issue has a joined session. An issue with none is left out "
            f"and counted as not joined, never as zero cost. {_NOT_CAPTURED} Work on `main`, "
            "and sessions no person ran, are not in the cost."
        ),
        rebuildable=True,
        rebuild_note="From the three tables, once the columns above are filled.",
        unit="cost units",
    ),
    "issue-open-to-close-hours-p50": Definition(
        sources="`issues` rows with `state` = CLOSED; `created_at` and `closed_at`."
        + _ISSUE_WINDOW,
        calculation="Median of `closed_at` − `created_at` in hours.",
        denominator="Closed issues with both timestamps.",
        missing=(
            "None when no closed issue has both timestamps. The day-only `created_date` and "
            "`closed_date` are not used: an issue closed the day it opened would read 0 hours. "
            f"{_NOT_CAPTURED}"
        ),
        rebuildable=True,
        rebuild_note="From the `issues` table, once the timestamps are filled.",
        unit="hours",
    ),
    "sessions-ending-without-passing-check-pct": Definition(
        sources=(
            f"{_SESSIONS}; the `check_grade` column, and `pull_requests` rows (`head_ref`, "
            "`checks`) joined on the session's repo and `branch`."
        ),
        calculation=(
            "100 × sessions graded `claimed` or `none` ÷ sessions graded `externally_verified`, "
            "`self_checked`, `claimed` or `none`. A session is `externally_verified` when the PR "
            "its branch belonged to on that day passed CI; else `self_checked` when a test, lint "
            "or type check command ran and passed after its last edit; else `claimed` when the "
            "assistant said the work passes; else `none`."
        ),
        denominator="Sessions in the window that edited a file and carry a grade.",
        missing=(
            "None when no session in the window carries a grade. A session with no edit (`n/a`) "
            "is left out, and so is one parsed before 2026-12-26 (no grade). A session whose "
            "branch or PR checks were not captured keeps its own grade."
        ),
        rebuildable=False,
        rebuild_note=(
            "The grade comes from the transcript, which is kept for about 5 days, and the PR's "
            "CI result is read as last collected, so a past reading can change."
        ),
        unit=PERCENT,
    ),
    "closed-issues-with-follow-up-pr-14d-pct": Definition(
        sources=(
            "`issues` rows with `state` = CLOSED; `pull_requests` rows: `closes`, `title`, "
            "`body` and the dates." + _ISSUE_WINDOW
        ),
        calculation=(
            "100 × issues with a later human PR ÷ issues judged. A later PR is opened 1 to 14 "
            "days after the first PR that closed the issue was merged. It closes the issue "
            "again, or its title or body says follow-up, reopens, reverts or regression just "
            "before the number of the issue or of that first PR."
        ),
        denominator="Closed issues with a merged closing PR at least 14 days before the last row.",
        missing=(
            "None when no issue can be judged. A PR opened on the merge day is not counted, "
            f"because the dates do not say which came first. {_NOT_CAPTURED}"
        ),
        rebuildable=True,
        rebuild_note="From the two tables, once `closes` is filled.",
        unit=PERCENT,
    ),
    "cross-repo-prefix-mismatch-branches": Definition(
        sources="`branches` rows (remote branches at the last collection); `name` and `repo`.",
        calculation=(
            "Number of branches named `PREFIX-<number>…` whose prefix is not the one "
            "expected for their repo. Branches with no such prefix, and repos with no "
            "expected prefix, are skipped."
        ),
        denominator="None: a count of branches.",
        count=True,
        missing="None when the `branches` table is empty.",
        rebuildable=False,
        rebuild_note="The table holds the branches of the last collection only, with no history.",
    ),
    "stale-merged-branches": Definition(
        sources="`branches` rows (remote branches at the last collection); the `merged` column.",
        calculation="Number of branches whose PR was merged and whose remote ref still exists.",
        denominator="None: a count of branches.",
        count=True,
        missing="None when the `branches` table is empty.",
        rebuildable=False,
        rebuild_note="The table holds the branches of the last collection only, with no history.",
    ),
    "slug-derived-pr-titles": Definition(
        sources="`prs` rows with `state` = OPEN; the `title` column.",
        calculation="Number of those PRs whose title starts `PREFIX-<number> ` and a capital letter.",
        denominator="None: a count of PRs.",
        count=True,
        missing="None when the window has no open PR.",
        rebuildable=False,
        rebuild_note="A PR's state is the state at the last collection; closed PRs drop out.",
    ),
    "shipped-scheduler-dod-in-workflow-execute": _file_claim(
        "`guacamayo/.claude/skills/workflow-execute/SKILL.md`",
        "scheduler|launchctl",
        "1 when the clause is present",
    ),
    "sweep-records-in-reviews-dir": _file_claim(
        "`guacamayo/.claude/docs/reviews/*.md`", ".", "review records that are not empty"
    ),
}

"""Declared signal namespace for ledger hypotheses (GUA telemetry, 2026-08-19).

`verdicts.py` scores a metric clause; this module owns *what a signal name means*
and whether it can be measured at all. Both the scorer and the `/track`
authoring skill import from here so a hypothesis cannot be written against a name
the system will silently fail to resolve.

Why a registry rather than a pattern match
------------------------------------------
Naively grepping a signal slug against session text would either always return 0
(a false "confirmed" for an absence claim) or require unbounded heuristics. Only
names with a declared resolver are scorable; everything else reports *why* it is
not -- which is the whole point, because "unscorable" has four distinct causes
that were previously indistinguishable.

The four states
---------------
    REGISTERED        resolver exists; scores normally.
    NEEDS_COLLECTION  observable in principle, but the field is not captured yet.
                      The fix is upstream of this registry -- a collection change,
                      named in `remedy`. NOT the author's fault, and NOT
                      unobservable.
    UNOBSERVABLE      no event stream could record this claim. The fix is to
                      rewrite the hypothesis into a countable form.
    (absent)          unregistered -- an authoring gap.

The registry has two parts: ``_ENTRIES`` (Signal objects with REGISTERED /
NEEDS_COLLECTION / UNOBSERVABLE states) and ``_UNOBSERVABLE`` (names that have
no conceivable event stream). Together they cover every slug an author might
write. Run ``python -m telemetry.signals`` for the live count; as of 2026-12-17:
32 ``_ENTRIES`` (30 REGISTERED) + 37 ``_UNOBSERVABLE`` names = 69 declared; as of
2026-12-26: 42 ``_ENTRIES`` (40 REGISTERED) + 37 = 79.

Source bundle
-------------
Resolvers receive a `SignalSources` bundle rather than only `sessions` rows,
because the answerable signals live across five stores (session facts, git
tables, the hook logs, the actions log, and repo file content). A resolver returns `None` when its
source has no data for the window -- distinct from a genuine zero, so an absence
claim is never confirmed by silence.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from telemetry import check_grade, issue_cost
from telemetry.signal_definitions import DEFINITIONS
from telemetry.signal_resolvers import (
    FileClaim,
    _agent_calls_model_set_pct,
    _agent_calls_on_session_default_pct,
    _bash_antipatterns_mean,
    _bash_antipatterns_p50,
    _co_authored_by_in_drafted_commits,
    _cost_over_150k_share_pct,
    _cross_repo_prefix_mismatch_branches,
    _duplicate_ledger_signals,
    _execution_skill_compliance_pct,
    _fable_share_of_cost_pct,
    _feedback_run_age_days,
    _file_not_found_errors,
    _file_not_found_per_100_sessions,
    _file_not_found_per_100_tool_calls,
    _heavy_sessions_without_todowrite_pct,
    _hook_blocks,
    _human_merged_prs_without_closing_links,
    _merged_prs_without_closing_links,
    _non_event_action_rows_per_day,
    _output_tokens_p90,
    _repofile_resolver,
    _silent_swallow_findings,
    _skill_candidate_count,
    _slug_derived_pr_titles,
    _stale_merged_branches,
    _todowrite_in_heavy_sessions,
    _unique_hooks_in_hook_log,
    _unique_hooks_in_pass_log,
)
from telemetry.signal_types import (
    KIND_ACTIONS,
    KIND_FINDINGS,
    KIND_GIT,
    KIND_HOOKLOG,
    KIND_REPOFILE,
    KIND_SESSION,
    NEEDS_COLLECTION,
    REGISTERED,
    UNOBSERVABLE,
    UNREGISTERED,
    Signal,
    SignalSources,
    normalize,
)

# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

_ENTRIES: list[Signal] = [
    # --- session facts (pre-existing, behaviour unchanged) ---
    Signal(
        "bash-antipatterns",
        REGISTERED,
        KIND_SESSION,
        _bash_antipatterns_p50,
        "Median (p50) bash antipattern count per session. This is NOT the mean — "
        "insights prose must say 'median', never 'average' (feedback-log 2026-08-20, C2).",
    ),
    Signal(
        "p90-output-tokens",
        REGISTERED,
        KIND_SESSION,
        _output_tokens_p90,
        "90th-percentile output tokens across sessions.",
    ),
    Signal(
        "execution-sessions-with-skills",
        REGISTERED,
        KIND_SESSION,
        _execution_skill_compliance_pct,
        "Percent of execution sessions that invoked at least one guardrail skill "
        "(workflow-execute/build/review, code-review/debug/refactor, any proto-*). "
        "Identity and meta skills are excluded (feedback-log 2026-08-20, C5). proto-* and "
        "workflow-build count from 2026-12-24: readings before and after are not comparable.",
    ),
    Signal(
        "top-session-cost-concentration",
        REGISTERED,
        KIND_SESSION,
        _cost_over_150k_share_pct,
        "Share of total cost from sessions above 150k context.",
    ),
    Signal(
        "fable-tokens-in-non-verdict-skills",
        REGISTERED,
        KIND_SESSION,
        _fable_share_of_cost_pct,
        "Fable's share of USD cost, over fully priced sessions (v3, 2026-12-26: was a "
        "share of requests).",
    ),
    # --- Class A: store-backed, verified 2026-08-19 ---
    Signal(
        "file-not-found-errors",
        REGISTERED,
        KIND_SESSION,
        _file_not_found_errors,
        "Total file_not_found tool errors (192 of 1356 at registration). Absolute "
        "over the window — prefer file-not-found-per-100-sessions for targets.",
    ),
    Signal(
        "file-not-found-per-100-sessions",
        REGISTERED,
        KIND_SESSION,
        _file_not_found_per_100_sessions,
        "file_not_found tool errors per 100 scored sessions (63.5 at registration, "
        "2026-11-20). Window-independent successor to file-not-found-errors.",
    ),
    Signal(
        "agent-calls-model-set",
        REGISTERED,
        KIND_SESSION,
        _agent_calls_model_set_pct,
        "Percent of Agent tool calls with model: set (2.6% at registration, "
        "2026-11-20). Reads agent_calls / agent_calls_model_set columns; None until "
        "--facts has re-parsed at least one session that made an Agent call.",
    ),
    Signal(
        "unique-hooks-in-pass-log",
        REGISTERED,
        KIND_HOOKLOG,
        _unique_hooks_in_pass_log,
        "Distinct hooks calling log_pass (2 at registration). DEAD LOGGER since "
        "2026-09-01 — the pass log receives no rows; see unique-hooks-in-hook-log.",
    ),
    Signal(
        "unique-hooks-in-hook-log",
        REGISTERED,
        KIND_HOOKLOG,
        _unique_hooks_in_hook_log,
        "Distinct hooks writing .hook-log.jsonl via log_event (10 at registration, "
        "2026-11-20). The live hook-breadth signal.",
    ),
    Signal(
        "co-authored-by-in-drafted-commits",
        REGISTERED,
        KIND_GIT,
        _co_authored_by_in_drafted_commits,
        "Commits carrying a Claude co-author trailer (14 at registration).",
    ),
    Signal(
        "silent-swallow-findings",
        REGISTERED,
        KIND_FINDINGS,
        _silent_swallow_findings,
        "Review findings naming silent/swallowed errors (88 at registration).",
    ),
    Signal(
        "worktree-commit-blocks",
        REGISTERED,
        KIND_HOOKLOG,
        _hook_blocks("risky_git_guard"),
        "risky_git_guard block events (exit 2).",
    ),
    Signal(
        "stop-hook-e2e-false-blocks",
        REGISTERED,
        KIND_HOOKLOG,
        _hook_blocks("task_complete_check"),
        "task_complete_check block events (exit 2).",
    ),
    # --- registered 2026-12-24 (#187): the signals retro R16 could not track ---
    Signal(
        "bash-antipatterns-mean",
        REGISTERED,
        KIND_SESSION,
        _bash_antipatterns_mean,
        "Mean Bash anti-patterns per session (25.7 on 2026-12-24, when the median was 0). "
        "Successor to bash-antipatterns for targets: the median no longer moves.",
    ),
    Signal(
        "file-not-found-per-100-tool-calls",
        REGISTERED,
        KIND_SESSION,
        _file_not_found_per_100_tool_calls,
        "file_not_found tool errors per 100 tool calls. Successor to "
        "file-not-found-per-100-sessions, which rises as sessions get longer.",
    ),
    Signal(
        "agent-calls-on-session-default",
        REGISTERED,
        KIND_SESSION,
        _agent_calls_on_session_default_pct,
        "Percent of Agent calls with no model on the call and none pinned in the agent "
        "file, so they ran on the session's model. Successor to agent-calls-model-set. "
        "Reads agent_spawns and today's agent files; forks are left out.",
    ),
    Signal(
        "heavy-sessions-without-todowrite",
        REGISTERED,
        KIND_SESSION,
        _heavy_sessions_without_todowrite_pct,
        "Percent of heavy sessions (100 or more tool calls) with no TodoWrite call. None "
        "while no session calls TodoWrite at all, which was every month on record at "
        "registration: do not write a row on it until the tool is back.",
    ),
    Signal(
        "non-event-action-rows-per-day",
        REGISTERED,
        KIND_ACTIONS,
        _non_event_action_rows_per_day,
        "Declined rows in actions.jsonl per day that has any row: jobs that looked and "
        "did nothing.",
    ),
    Signal(
        "update-ref-coverage-in-galactus-destructive_cmd_guard",
        REGISTERED,
        KIND_REPOFILE,
        _repofile_resolver(
            FileClaim("galactus", ".claude/hooks/destructive_cmd_guard.sh", r"update-ref")
        ),
        "galactus's destructive_cmd_guard covering `git update-ref -d`. The R16 rewrite of "
        "the risky_git_guard row named this signal before it was registered.",
        snapshot=True,
    ),
    # --- Class B: repo-file content ---
    Signal(
        "co-authored-by-rule-in-claude.md",
        REGISTERED,
        KIND_REPOFILE,
        _repofile_resolver(FileClaim("", "*/CLAUDE.md", r"Co-Authored-By")),
        "CLAUDE.md files stating the co-author rule.",
        snapshot=True,
    ),
    Signal(
        "re-derive-clause-in-retro-step-0",
        REGISTERED,
        KIND_REPOFILE,
        _repofile_resolver(
            FileClaim("guacamayo", ".claude/skills/meta-retro/SKILL.md", r"re-derive")
        ),
        "meta-retro Step 0 carrying the re-derive clause.",
        snapshot=True,
    ),
    Signal(
        "update-ref-coverage-in-risky_git_guard",
        REGISTERED,
        KIND_REPOFILE,
        _repofile_resolver(FileClaim("", ".claude/hooks/*.sh", r"update-ref")),
        "risky_git_guard covering update-ref.",
        snapshot=True,
    ),
    Signal(
        "prose-gate-instructions-in-skills",
        REGISTERED,
        KIND_REPOFILE,
        _repofile_resolver(
            FileClaim("guacamayo", ".claude/skills/*/SKILL.md", r"gate|unskippable")
        ),
        "Skills still carrying prose gate instructions.",
        snapshot=True,
    ),
    Signal(
        "daily-telemetry-capture-in-guacamayo",
        REGISTERED,
        KIND_REPOFILE,
        _repofile_resolver(FileClaim("guacamayo", "logs/telemetry-facts.log", r".")),
        "Presence of the daily telemetry capture log.",
        snapshot=True,
    ),
    # --- registered by the 2026-08-19 backlog audit ---
    Signal(
        "duplicate-active-ledger-signals",
        REGISTERED,
        KIND_REPOFILE,
        _duplicate_ledger_signals,
        "Signals claimed by more than one active ledger row (0 after the audit).",
        snapshot=True,
    ),
    Signal(
        "todowrite-in-heavy-sessions",
        REGISTERED,
        KIND_SESSION,
        _todowrite_in_heavy_sessions,
        "Heavy sessions (>100 tool calls) with no TodoWrite call. Heavy is pinned "
        "here at 100 so the metric resolves; it was unobservable only because the "
        "threshold lived per-hypothesis and was never stored.",
    ),
    Signal(
        "meta-feedback-run-age-days",
        REGISTERED,
        KIND_REPOFILE,
        _feedback_run_age_days,
        "Days since the last /meta-feedback run (None when never run — the gate is "
        "manual, so absence means unfired, never fresh).",
        snapshot=True,
    ),
    # --- added in GUA-164 (skill auto-extraction) ---
    Signal(
        "skill-candidate-patterns",
        REGISTERED,
        KIND_SESSION,
        _skill_candidate_count,
        "Count of reported skill candidates, at most 10: step sequences (length 3–5) over the "
        "detection threshold (≥5 execution sessions, no skill invocation). "
        "Zero = no candidates; positive = retro finding warranted. "
        "None = pre-migration (all tool_sequence rows NULL — not a genuine zero). "
        "Reads the tool_sequence column.",
    ),
    # --- needs-collection: observable, but the field is not captured ---
    Signal(
        "merged-prs-without-closing-links",
        REGISTERED,
        KIND_GIT,
        _merged_prs_without_closing_links,
        "Merged PRs whose body carries no Closes #N or Fixes #N link.",
    ),
    Signal(
        "human-merged-prs-without-closing-links",
        REGISTERED,
        KIND_GIT,
        _human_merged_prs_without_closing_links,
        "Merged PRs by a human author whose body carries no Closes #N or Fixes #N link. "
        "Prefer this over the all-authors count, which dependency bots dominate.",
    ),
    Signal(
        "human-merged-prs-with-closing-link-pct",
        REGISTERED,
        KIND_GIT,
        issue_cost._closing_link_pct,
        "Share of human-merged PRs that close an issue, by GitHub's own closing references.",
        coverage=issue_cost.closing_link_coverage,
    ),
    Signal(
        "cost-per-closed-issue",
        REGISTERED,
        KIND_GIT,
        issue_cost._cost_per_closed_issue,
        "Mean session cost of a closed issue, joined through the PR that closes it.",
        coverage=issue_cost.issue_coverage,
    ),
    Signal(
        "issue-open-to-close-hours-p50",
        REGISTERED,
        KIND_GIT,
        issue_cost._issue_open_hours_p50,
        "Median hours from opening an issue to closing it.",
        coverage=issue_cost.hours_coverage,
    ),
    Signal(
        "sessions-ending-without-passing-check-pct",
        REGISTERED,
        KIND_SESSION,
        check_grade._unchecked_pct,
        "Share of sessions that changed files and ended with no passing check: no test, "
        "lint or type check passed after the last edit, and the branch's PR did not pass CI.",
    ),
    Signal(
        "closed-issues-with-follow-up-pr-14d-pct",
        REGISTERED,
        KIND_GIT,
        issue_cost._follow_up_pr_pct,
        "Share of closed issues that needed another PR within 14 days: one that closes the "
        "issue again, or says it follows up, reopens, reverts or fixes a regression from it.",
        coverage=issue_cost.follow_up_coverage,
    ),
    Signal(
        "cross-repo-prefix-mismatch-branches",
        REGISTERED,
        KIND_GIT,
        _cross_repo_prefix_mismatch_branches,
        "Branches whose prefix (e.g. GUA-) does not match their repo.",
        snapshot=True,
    ),
    Signal(
        "stale-merged-branches",
        REGISTERED,
        KIND_GIT,
        _stale_merged_branches,
        "Merged branches (PR merged) whose remote ref still exists.",
        snapshot=True,
    ),
    Signal(
        "slug-derived-pr-titles",
        REGISTERED,
        KIND_GIT,
        _slug_derived_pr_titles,
        "Open PRs whose title looks derived from the branch slug (PREFIX-NUM WORD).",
    ),
    Signal(
        "unverified-agent-counts-in-promoted-issue-bodies",
        NEEDS_COLLECTION,
        None,
        None,
        "Promoted issue bodies citing unverified agent counts.",
        remedy="Issue bodies are stored (`issues.body`), but nothing marks a count in one as "
        "verified. Add a marker when an issue is promoted, then count the bodies without it.",
    ),
    Signal(
        "flat-sibling-issues-without-parent-link",
        NEEDS_COLLECTION,
        None,
        None,
        "Sub-issues filed without a parent link.",
        remedy="The parent is stored (`issues.parent`), but nothing marks an issue as filed to be "
        "a sub-issue. Record that when it is filed, then count those with no parent.",
    ),
    Signal(
        "shipped-scheduler-dod-in-workflow-execute",
        REGISTERED,
        "presence",
        _repofile_resolver(
            FileClaim(
                "guacamayo", ".claude/skills/workflow-execute/SKILL.md", r"scheduler|launchctl"
            )
        ),
        "workflow-execute SKILL.md carrying the shipped-scheduler DoD clause.",
    ),
    Signal(
        "sweep-records-in-reviews-dir",
        REGISTERED,
        "presence",
        _repofile_resolver(FileClaim("guacamayo", ".claude/docs/reviews/*.md", r".")),
        "Review sweep records present in the reviews directory.",
    ),
]


# Class C -- structurally unobservable. Each carries the reason it cannot be seen,
# so /hypothesis can quote it back to an author proposing the same claim again.
_UNOBSERVABLE: dict[str, str] = {
    "land-verification-by-message-alone": "No record distinguishes verifying a landing "
    "by message from verifying it by inspection.",
    "variable-cd-misresolution": "Shell variable resolution is not captured in any log.",
    "design-skill-invoked": "Skill invocations are recorded per session, but this claim "
    "is about a design-heavy session judgement no field encodes.",
    "autocompact-non-firing-reports": "A non-firing autocompact leaves no event.",
    "merges-into-red-main": "CI state at merge time is not captured.",
    "model-claim-settings-mismatch": "Requires comparing prose claims against settings; "
    "no structured claim source exists.",
    "precommit-ci-lint-skew": "Requires paired local/CI lint runs; only one side is logged.",
    "ref-without-commit-push-events": "Ref-level push events are not collected.",
    "wrong-branch-ship-events": "No ship-event stream records the branch.",
    "sync-churn-from-unversioned-source": "Unversioned sources leave no diff history.",
    "lint-mirror-config-omission-incidents": "Config-mirror omissions are only found by "
    "manual diff; no incident stream.",
    "stale-verdict-cli-references": "Requires prose-vs-CLI cross-reference; no source.",
    "writes-to-sounding-dashboard.html": "File writes are not attributed per target path.",
    "writes-to-sounding-root-reports": "File writes are not attributed per target path.",
    "double-dated-report-filenames": "Report filenames are not collected.",
    "heredoc-prose-false-positives": "Hook false-positive judgements are not labelled.",
    "stop-hook-blocks-on-vendored-code": "Block events carry no vendored/authored label.",
    "update-ref-bypass-events": "Bypass events leave no trace by construction.",
    "insights-agent-spawn-protocol": "Protocol adherence is a prose property of the spawn.",
    "bash-stratified-taxonomy": "Taxonomy completeness is a judgement about a report.",
    "major-update-review-path": "No event marks a 'major update' review path.",
    "repo-rename-checklist": "Checklist completion is not recorded.",
    "perf-scale-findings": "Requires findings labelled by dimension provenance.",
    "static-analysis-section-in-review-reports": "Report sections are not indexed.",
    "otel-spans-in-new-projects": "New-project scaffolding is not inventoried.",
    "token-budget-utility-in-new-projects": "New-project scaffolding is not inventoried.",
    "verification-loop-in-new-projects": "New-project scaffolding is not inventoried.",
    "portfolio-avg-score": "Portfolio scores are hand-assessed, not collected.",
    "fable-token-premium-vs-quality-delta": "Requires a quality measure per phase; none exists.",
    "dispatches-ending-staged": "Dispatch outcomes are not recorded as events.",
    "unmatched-promotable-groups": "Requires recurrence-group match state across runs.",
    "parse-error-dimension-runs": "Dimension run parse errors are not persisted.",
    "falsely-claimed-applied-rows": "Requires re-deriving each ledger row's presence metric; not automated.",
    "hardcoded-not-configurable-findings": "Recurrence-group count; computed per retro, not per session.",
    "lint-findings-in-merged-findings": "Review finding categories are not indexed by session.",
    "vague-dimension-findings": "Review finding vagueness is not scored automatically.",
    "writes-to-sounding-dashboard": "File write targets are not tracked per session.",
}

# Each entry gets its definition and calculation version from `signal_definitions.py` (#195).
_REGISTRY: dict[str, Signal] = {
    s.name: replace(s, definition=DEFINITIONS.get(s.name)) for s in _ENTRIES
}
for _name, _reason in _UNOBSERVABLE.items():
    _REGISTRY[_name] = Signal(
        _name,
        UNOBSERVABLE,
        None,
        None,
        "",
        remedy=f"{_reason} Rewrite the hypothesis into a countable form.",
    )


def lookup(name: str) -> Signal | None:
    """Return the Signal for `name`, or None when unregistered."""
    return _REGISTRY.get(normalize(name))


def state_of(name: str) -> str:
    """Return the registry state for `name` (UNREGISTERED when absent)."""
    sig = lookup(name)
    return sig.state if sig else UNREGISTERED


def unit_of(name: str) -> str:
    """The unit a reading of `name` is printed with; empty for a plain number."""
    sig = lookup(name)
    return sig.definition.unit if sig and sig.definition else ""


def coverage_of(name: str, sources: SignalSources) -> str:
    """What a reading of `name` covers and leaves out; empty when the signal joins nothing."""
    sig = lookup(name)
    return sig.coverage(sources) if sig and sig.coverage else ""


def is_scorable(name: str) -> bool:
    """True when `name` has a resolver that can produce a value."""
    sig = lookup(name)
    return bool(sig and sig.state == REGISTERED and sig.resolver)


def resolve(name: str, sources: SignalSources) -> float | None:
    """Measure `name` against `sources`; None when unresolvable or no data."""
    sig = lookup(name)
    if sig is None or sig.resolver is None:
        return None
    return sig.resolver(sources)


def all_signals() -> list[Signal]:
    """Every declared signal, sorted by name -- the authoring surface."""
    return sorted(_REGISTRY.values(), key=lambda s: s.name)


def registered_names() -> list[str]:
    """Names with a working resolver."""
    return sorted(s.name for s in _REGISTRY.values() if s.state == REGISTERED and s.resolver)


def version_of(name: str) -> int | None:
    """The calculation version of `name`, or None when it has no definition."""
    sig = lookup(name)
    return sig.definition.version if sig and sig.definition else None


def versions_text(names: Iterable[str]) -> str:
    """`name=version` for each defined signal in `names`, comma-joined, in the order given.

    This is what a stored reading carries (`experiment_verdicts.versions`). A name with
    no definition is left out, so the text is empty for a metric that scores nothing.
    """
    parts: list[str] = []
    for name in names:
        key = normalize(name)
        version = version_of(key)
        if version is not None and f"{key}={version}" not in parts:
            parts.append(f"{key}={version}")
    return ",".join(parts)


def same_calculation(a: str | None, b: str | None) -> bool:
    """False only when two readings both record their versions and the versions differ.

    A reading stored before versions were recorded says nothing either way, so it is
    not treated as a change.
    """
    return not a or not b or a == b

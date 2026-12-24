"""The one table of dashboard regions: name, render function, inputs.

`REGIONS` maps each marker name in the page layout, `docs/dashboard.html`, to the function that
renders it from a `RegionInputs`. Adding a region is one entry here plus its
marker pair in the page. Entry order is render and injection order.

Renderers are imported from the tab module that owns them, so adding a tile
touches that tab file and this table. `telemetry.dashboard` must not import this
module back; callers import `telemetry.dashboard.registry` directly.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telemetry.actions import read_actions
from telemetry.dashboard.charts import (
    render_data_block_region,
)
from telemetry.dashboard.scope import (
    SCOPE_TAILS,
    render_portfolio_repos_region,
    render_scope_line,
)
from telemetry.dashboard.tabs.activity import (
    render_activity_region,
    render_retro_loop_region,
    render_skill_stages_region,
)
from telemetry.dashboard.tabs.context_health import (
    render_context_health_kpi_region,
    render_failure_kinds_region,
    render_hook_activity_card,
    render_skill_economics_card,
    render_tool_trends_card,
)
from telemetry.dashboard.tabs.cost_efficiency import (
    render_cost_efficiency_region,
)
from telemetry.dashboard.tabs.experiments import (
    render_cadence_region,
    render_experiments_region,
    render_loop_closure_card,
    render_measurement_gap_region,
    render_proposal_sightings_card,
    render_runway_region,
    render_verdict_trajectories_region,
)
from telemetry.dashboard.tabs.loop_health import (
    render_decision_log_region,
    render_harness_region,
    render_pipeline_health_region,
    render_plane_counts_regions,
    render_scope_decisions_region,
)
from telemetry.dashboard.tabs.loop_health_tables import (
    render_automated_actions_region,
    render_eval_results_region,
    render_friction_regroup_card,
    render_loop_region,
    render_review_findings_region,
)
from telemetry.dashboard.tabs.overview import (
    render_context_orchestration_card,
    render_input_tokens_card,
    render_insights_kpi_region,
    render_subagent_windows_card,
    render_token_grid_region,
)
from telemetry.dashboard.tabs.retro import (
    render_insights_region,
    render_insights_tab_region,
    render_retro_region,
)
from telemetry.dashboard.tabs.session_health import (
    render_session_context_region,
    render_session_health_region,
)
from telemetry.factstore import read_verdicts
from telemetry.gitstore import read_issues
from telemetry.loop import collect_plan_docs
from telemetry.loop_status import STATUS_FILENAME
from telemetry.portfolio import (
    render_attention_strip,
    render_judge_card,
    render_portfolio_card,
)

# Regions the v2 board declares but no longer displays. Context Health ends at tool
# failures there, and the windowed COST-EFFICIENCY region absorbed the token/KPI cards.
# v1 still renders all six, so the renderers stay wired; only the v2 injection skips
# them. The markers stay declared on v2 (parked in the hidden block) so the
# board-completeness test still passes, but nothing is ever written into them.
_V2_RETIRED_REGIONS: frozenset[str] = frozenset(
    {
        "CONTEXT-ORCHESTRATION",
        "SUBAGENT-WINDOWS",
        "INSIGHTS-CONTEXT",
        "INPUT-TOKENS",
        "TOKEN-GRID",
        "INSIGHTS-KPI",
        "INSIGHTS-COST",
    }
)

# Hidden-region audit (GUA-154, 2026-08-19): the eight display:none attic regions,
# each labeled dup/superseded/moved by its own data-hidden attribute, are retired
# from injection on the canonical dashboard. Their bodies were blanked once; the
# markers stay declared so the completeness test holds. Verdict trajectories are
# preserved as a JSON sink (verdict-trajectories.json) instead of a 225KB hidden
# table. Un-retiring = remove from this set; the next run re-fills the region.
RETIRED_REGIONS: frozenset[str] = frozenset(
    {
        "VERDICT-TRAJECTORIES",
        "FRICTION-REGROUP",
        "EXPERIMENTS-LIFECYCLE",
        "REVIEW-FINDINGS",
        "SKILL-EVALS",
        "LOOP",
        "RETRO",
        "AUTOMATED-ACTIONS",
    }
)


@dataclass(frozen=True)
class RegionInputs:
    """Everything a region may read. Paths are already expanded.

    The four parsed inputs are None when their source file is absent, which each
    renderer shows as "no data" rather than as an empty result.
    """

    store: Path
    page: Path
    repo_root: Path
    ledger: Path
    ledger_log: Path | None
    actions_log: Path
    hook_log: Path
    hook_pass_log: Path
    plans_root: Path
    today: str
    experiments: list[Any] | None = None
    review_findings: list[dict] | None = None
    eval_results: Any = None
    action_records: Any = None

    @property
    def ledger_log_or_default(self) -> Path:
        """The ledger log named on the command line, else the one beside the ledger."""
        return self.ledger_log or self.ledger.parent / "tooling-ledger-log.md"

    @property
    def insights_report(self) -> Path:
        return self.page.parent / "insights" / "insights-report.html"

    @property
    def telemetry_dir(self) -> Path:
        return self.actions_log.parent


def _plane_counts(i: RegionInputs) -> dict[str, str]:
    return render_plane_counts_regions(
        i.store,
        consistency_path=i.telemetry_dir / "consistency.json",
        experiments=i.experiments or None,
        ledger_log_path=i.ledger_log_or_default,
        reflections_dir=i.repo_root / ".sounding" / "reflections",
        hook_log=i.hook_log,
    )


def _loop_status(sounding_root: Path) -> dict[str, Any] | None:
    """loop-status.json as written, or None when it is missing or unreadable."""
    try:
        return json.loads((sounding_root / "telemetry" / STATUS_FILENAME).read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _loop_health_top(store: Path, sounding_root: Path) -> str:
    """The needs-attention strip, the stage cards, the judge's agreement with the decisions
    made, the per-repo table, then how long each board proposal has gone undecided. The
    strip and the table read loop-status.json as written: the page derives nothing itself."""
    status = _loop_status(sounding_root)
    return (
        render_attention_strip(status)
        + render_pipeline_health_region(store, sounding_root=sounding_root)
        + render_judge_card(status)
        + render_portfolio_card(status)
        + render_proposal_sightings_card(sounding_root / "telemetry" / "proposal-sightings.jsonl")
    )


Renderer = Callable[[RegionInputs], str]

REGIONS: dict[str, Renderer] = {
    "OVERVIEW-ACTIVITY": lambda i: render_activity_region(
        i.store, _loop_status(i.ledger.parent), read_actions(i.actions_log), i.today
    ),
    "SKILL-STAGES": lambda i: render_skill_stages_region(i.store),
    "RETRO-LOOP": lambda i: render_retro_loop_region(
        _loop_status(i.ledger.parent), read_actions(i.actions_log), i.ledger_log_or_default
    ),
    "REVIEW-FINDINGS": lambda i: render_review_findings_region(i.review_findings),
    "EXPERIMENTS-LIFECYCLE": lambda i: render_experiments_region(i.experiments or None, i.store),
    "LOOP-CLOSURE": lambda i: render_loop_closure_card(i.ledger_log_or_default),
    "PIPELINE-HEALTH": lambda i: _loop_health_top(i.store, i.ledger.parent),
    "SCOPE-DECISIONS": lambda i: render_scope_decisions_region(
        i.telemetry_dir / "scope-decisions.jsonl"
    ),
    "INPUT-TOKENS": lambda i: render_input_tokens_card(i.store),
    "SKILL-ECONOMICS": lambda i: render_skill_economics_card(i.store),
    "HOOK-ACTIVITY": lambda i: render_hook_activity_card(i.hook_log, i.hook_pass_log),
    "TOOL-TRENDS": lambda i: render_tool_trends_card(i.store),
    "FAILURE-KINDS": lambda i: render_failure_kinds_region(i.store),
    "FRICTION-REGROUP": lambda i: render_friction_regroup_card(i.store),
    "SKILL-EVALS": lambda i: render_eval_results_region(i.eval_results),
    "LOOP": lambda i: render_loop_region(collect_plan_docs(i.plans_root), read_issues(i.store)),
    "AUTOMATED-ACTIONS": lambda i: render_automated_actions_region(i.action_records),
    "SUBAGENT-WINDOWS": lambda i: render_subagent_windows_card(i.store),
    "INSIGHTS-KPI": lambda i: render_insights_kpi_region(i.store),
    "SESSION-HEALTH": lambda i: render_session_health_region(i.store),
    "SESSION-CONTEXT": lambda i: render_session_context_region(i.store),
    "COST-EFFICIENCY": lambda i: render_cost_efficiency_region(i.store),
    "CONTEXT-HEALTH-KPI": lambda i: render_context_health_kpi_region(i.store),
    "TOKEN-GRID": lambda i: render_token_grid_region(i.store),
    "INSIGHTS-COST": lambda i: render_insights_tab_region(i.insights_report, "cost"),
    "INSIGHTS-CONTEXT": lambda i: render_insights_tab_region(i.insights_report, "context"),
    "CONTEXT-ORCHESTRATION": lambda i: render_context_orchestration_card(i.store),
    "RETRO": lambda i: render_retro_region(
        findings=i.review_findings,
        experiments=i.experiments or None,
        verdict_rows=read_verdicts(i.store),
        store=i.store,
    ),
    "OVERVIEW": lambda i: render_insights_region(i.insights_report, today=i.today),
    "VERDICT-TRAJECTORIES": lambda i: render_verdict_trajectories_region(read_verdicts(i.store)),
    "MEASUREMENT-GAP": lambda i: render_measurement_gap_region(read_verdicts(i.store)),
    "HARNESS": lambda i: render_harness_region(i.repo_root / "logs", i.hook_log, i.store),
    "RUNWAY": lambda i: render_runway_region(i.experiments or None, i.store),
    "DECISION-LOG": lambda i: render_decision_log_region(read_actions(i.actions_log)),
    "CADENCE": lambda i: render_cadence_region(i.ledger_log_or_default, i.experiments or None),
    # The three plane-count regions come from one computation; see build_renderers.
    "PLANE-COUNTS-WORK": lambda i: _plane_counts(i)["PLANE-COUNTS-WORK"],
    "PLANE-COUNTS-META": lambda i: _plane_counts(i)["PLANE-COUNTS-META"],
    "PLANE-COUNTS-CONTROL": lambda i: _plane_counts(i)["PLANE-COUNTS-CONTROL"],
    "PORTFOLIO-REPOS": lambda i: render_portfolio_repos_region(i.store),
    "DATA-BLOCK": lambda i: render_data_block_region(i.store),
}

_PLANE_COUNT_REGIONS = ("PLANE-COUNTS-WORK", "PLANE-COUNTS-META", "PLANE-COUNTS-CONTROL")

# The first region on each tab opens with the scope line (`scope.SCOPE_TAILS`), so no tab
# shows a figure without saying which repos, how many sessions and which dates it covers.
SCOPED_REGIONS = tuple(SCOPE_TAILS)


def build_renderers(inputs: RegionInputs) -> dict[str, Callable[[], str]]:
    """Bind every live region to `inputs`, ready for `render_regions`.

    Retired regions are left out, so nothing is ever written into them. The three
    plane-count regions share one computation, cached for this call only, and so do the
    scope lines that open `SCOPED_REGIONS`.
    """
    plane_counts = functools.cache(lambda: _plane_counts(inputs))
    scope = functools.cache(
        lambda tail: render_scope_line(inputs.store, today=inputs.today, tail=tail)
    )
    renderers: dict[str, Callable[[], str]] = {}
    for name, render in REGIONS.items():
        if name in _V2_RETIRED_REGIONS or name in RETIRED_REGIONS:
            continue
        if name in _PLANE_COUNT_REGIONS:
            renderers[name] = lambda name=name: plane_counts()[name]
        elif name in SCOPED_REGIONS:
            renderers[name] = lambda render=render, name=name: (
                scope(SCOPE_TAILS[name]) + render(inputs)
            )
        else:
            renderers[name] = functools.partial(render, inputs)
    return renderers

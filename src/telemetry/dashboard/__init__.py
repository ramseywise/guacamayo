"""Render the context-engineering dashboard from the fact table.

Reads `factstore` rows only — never rescans the corpus, so charts are recomputed
from stored history rather than an ever-shrinking JSONL window (local retention
is ~5 days).

Two metric classes render differently, and the distinction is load-bearing (Q0):

  * **Per-session properties** (cost, cache hit-rate, tokens) are comparable
    across instrumentation regimes -> one continuous trend line, regime bands
    shaded behind it.
  * **Population rates** (compaction %, sessions/week) are NOT comparable. In the
    Apr-Jun regime a session produced a note *only because it compacted*, so a
    rate line crossing that boundary plots the note-writing hook's behaviour, not
    Ramsey's. They must never be drawn as one continuous line across it.

The code lives in the modules below; this file only re-exports their names so
existing `from telemetry.dashboard import ...` callers keep working.

  * `sources`  — parsers for the ledger, findings, evals, actions and hook logs
  * `series`   — fences, Point/Panel/Series, per-period metric values
  * `style`    — formatting and HTML building blocks
  * `charts`   — shared SVG and the data block the page scripts read
  * `tabs/*`   — one module per tab (Loop Health's hidden tables sit in
                 `tabs/loop_health_tables`)
  * `inject`   — markers and the safe write
  * `registry` — the one table of regions (imports the tabs; not imported here)
"""

from __future__ import annotations

from telemetry.dashboard.charts import (  # noqa: F401 — moved; re-exported until callers import from there
    _ANNOTATION_COLOR,
    _DATA_BLOCK_SERIES,
    _SPARK_BAR_W,
    _SPARK_GAP,
    _SPARK_H,
    _SPARK_MAX_BUCKETS,
    _TREND_H,
    _TREND_PAD,
    _TREND_W,
    _annotation_x,
    _dual_chart_svg,
    _experiment_trend,
    _period_sparkline,
    _render_annotations,
    _series_to_js_points,
    _sparkline_svg,
    _svg_line,
    render_data_block_region,
    trend_7d,
)
from telemetry.dashboard.inject import (  # noqa: F401 — moved; re-exported until callers import from there
    _MARKER_END_TMPL,
    inject_regions,
    render_regions,
)
from telemetry.dashboard.series import (  # noqa: F401 — moved; re-exported until callers import from there
    _CONTEXT_LIMIT,
    _CONTEXT_PRESSURE_FLOOR,
    _INSIGHTS_DEFAULT_WINDOW,
    _MUTATION_TOOLS,
    _READ_TOOLS,
    _SCORED_ROW,
    _TOP_TOOLS_N,
    COMPACT_METRICS,
    INSIGHTS_WINDOWS,
    JULY_BOUNDARY,
    JULY_ONLY_METRICS,
    RATE_METRICS,
    SAMPLING_FRAME,
    Panel,
    Point,
    Series,
    _frame,
    _iso_week,
    _metric_value,
    _percentile,
    _period_key,
    _period_points,
    _regime_bands,
    _scored_count,
    _spawn_records,
    _subagent_totals,
    _tool_call_total,
    _tool_counts,
    _work_sessions,
    build_series,
    build_tool_trends,
)
from telemetry.dashboard.sources import (  # noqa: F401 — moved; re-exported until callers import from there
    _DECISIVE_VERDICTS,
    _DUE_RE,
    _HARNESS_HOOK_THRESHOLD,
    _HEADER_CELL,
    _LEDGER_ROW,
    _RETRO_HEADER,
    CONFIRMED_STATUSES,
    EXCLUDED_STATUSES,
    FAILED_STATUSES,
    INCONCLUSIVE_STATUSES,
    KNOWN_HOOKS,
    LEDGER_METRIC_MAPPING,
    OPEN_STATUSES,
    PASS_LOGGING_HOOKS,
    Experiment,
    GraduationRate,
    HookActivity,
    _experiment_due,
    _experiment_signals,
    _gap_bucket,
    _grad_rate_text,
    _latest_verdicts,
    _private_repos,
    _retro_rounds,
    _status_key,
    build_hook_activity,
    compute_graduation,
    parse_actions_log,
    parse_eval_results,
    parse_findings,
    parse_hook_log,
    parse_ledger,
    warn_unmapped_experiments,
)
from telemetry.dashboard.style import (  # noqa: F401 — moved; re-exported until callers import from there
    _MONTH_ABBR,
    _bucket_bars,
    _fmt_duration,
    _fmt_tokens_k,
    _fmt_value,
    _hbar,
    _kpi,
    _short_model,
    _truncate,
    _windowed_region,
)
from telemetry.dashboard.tabs.context_health import (  # noqa: F401 — moved; re-exported until callers import from there
    _AGENT_TYPES,
    _DISPATCH_TIERS,
    _ERROR_KIND_COLORS,
    _FAILURE_KIND_GROUPS,
    _SKILL_ALIASES,
    _SKILL_DOMAINS,
    _SKILL_REPO,
    _canonical_skill,
    _context_health_panel,
    _error_breakdown_card,
    _merge_daily_aliases,
    _merge_skill_aliases,
    _routing_gap_card,
    _skill_domain,
    _skill_economics_tables,
    _skill_table,
    build_failure_kinds,
    build_skill_daily,
    build_skill_economics,
    render_context_health_kpi_region,
    render_failure_kinds_card,
    render_failure_kinds_region,
    render_hook_activity_card,
    render_skill_economics_card,
    render_tool_trends_card,
)
from telemetry.dashboard.tabs.cost_efficiency import (  # noqa: F401 — moved; re-exported until callers import from there
    _cost_efficiency_panel,
    _repo_effort_card,
    _repo_totals_card,
    render_cost_efficiency_region,
    weekly_commits_by_repo,
    weekly_cost_by_repo,
)
from telemetry.dashboard.tabs.experiments import (  # noqa: F401 — moved; re-exported until callers import from there
    _GAP_BUCKETS,
    _GRAD_ROW,
    _RETRO_HEAD,
    _STATUS_ORDER,
    _TRAJECTORY_BADGE_CLASS,
    _TRAJECTORY_EVIDENCE_CHARS,
    _TRAJECTORY_MAX_STEPS,
    _VERDICT_BADGE,
    _metric_prefix,
    _render_experiments,
    _render_verdict_trajectories,
    _runway_dot_class,
    render_cadence_region,
    render_experiments_card,
    render_experiments_region,
    render_loop_closure_card,
    render_measurement_gap_region,
    render_proposal_sightings_card,
    render_runway_region,
    render_verdict_trajectories_region,
)
from telemetry.dashboard.tabs.loop_health import (  # noqa: F401 — moved; re-exported until callers import from there
    _FEEDBACK_RUN_HEADER,
    _HARNESS_WINDOW_DAYS,
    _INSIGHTS_DATE,
    _JOB_FINISHED,
    _OUTCOME_PILL,
    _PLANE_LABEL,
    _PLANE_ORDER,
    _age_label,
    _cell_style,
    _consistency_counts,
    _decision_target,
    _effect_cell,
    _findings_totals,
    _gap_days_label,
    _harness_cell,
    _job_runs,
    _job_type_color,
    _last_spawn_failure,
    _scope_color,
    render_decision_log_region,
    render_harness_region,
    render_pipeline_health_region,
    render_plane_counts_regions,
    render_scope_decisions_region,
)
from telemetry.dashboard.tabs.loop_health_tables import (  # noqa: F401 — moved; re-exported until callers import from there
    _DIRECTION_STYLE,
    _FRICTION_HARNESS_ENG,
    _FRICTION_LOOP_ENG,
    _FRICTION_PROMPT_ENG,
    _REVIEW_ROW_CAP,
    _SEVERITY_COLOR,
    _SEVERITY_ORDER,
    _direction_badge,
    _render_automated_actions,
    _render_eval_results,
    _render_loop,
    _render_review_findings,
    _review_row,
    _sev_style,
    render_automated_actions_region,
    render_eval_results_region,
    render_friction_regroup_card,
    render_loop_region,
    render_review_card,
    render_review_findings_region,
)
from telemetry.dashboard.tabs.overview import (  # noqa: F401 — moved; re-exported until callers import from there
    _CACHE_READ_DISCOUNT,
    _CONTEXT_BUCKETS,
    _DURATION_BUCKETS,
    _RESPONSE_BUCKETS,
    _SPAWN_BUCKETS,
    SUBAGENT_WINDOWS,
    _insights_panel,
    _share_rows,
    _window_cutoff,
    render_context_orchestration_card,
    render_input_tokens_card,
    render_insights_kpi_region,
    render_subagent_windows_card,
    render_token_grid_region,
)
from telemetry.dashboard.tabs.retro import (  # noqa: F401 — moved; re-exported until callers import from there
    _INSIGHTS_SCOPE,
    INSIGHTS_DROPPED_SECTIONS,
    INSIGHTS_TAB_SECTIONS,
    _drop_div_block,
    _matching_brace,
    _retro_funnel,
    _scope_css,
    _split_report_sections,
    _strip_report_chrome,
    _verdict_mix,
    render_insights_region,
    render_insights_tab_region,
    render_retro_region,
)
from telemetry.dashboard.tabs.session_health import (  # noqa: F401 — moved; re-exported until callers import from there
    _session_health_panel,
    _session_health_viz,
    render_session_context_region,
    render_session_health_region,
)

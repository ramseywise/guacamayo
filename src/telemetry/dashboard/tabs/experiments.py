"""Experiments tab: measurement gap, runway, the experiments lifecycle card and table, loop closure, verdict trajectories and cadence."""

from __future__ import annotations

import html
import re
from collections import Counter
from datetime import UTC, timedelta
from datetime import date as _date
from datetime import datetime as _datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

from telemetry.dashboard.charts import (
    _experiment_trend,
)
from telemetry.dashboard.sources import (
    CONFIRMED_STATUSES,
    FAILED_STATUSES,
    INCONCLUSIVE_STATUSES,
    Experiment,
    _experiment_due,
    _gap_bucket,
    _grad_rate_text,
    _latest_verdicts,
    _retro_rounds,
    _status_key,
    compute_graduation,
    parse_ledger,
)
from telemetry.dashboard.style import (
    _truncate,
)
from telemetry.signals import same_calculation
from telemetry.verdicts import relabel_units

_STATUS_ORDER = {
    "confirmed": 0,
    "verified": 0,
    "partial-verified": 0,
    "fixed-pending-commit": 0,
    "failed": 1,
    "made-worse": 1,
    "trending": 2,
    "hypothesis": 3,
    "applied": 3,
    "fixed": 3,
    "inconclusive": 4,
    "superseded": 5,
    "dropped": 5,
    "duplicate": 5,
    "failed-lever-gone": 5,
}


def render_experiments_card(
    experiments: list[Experiment] | None,
    ledger_path: Path | None = None,
    ledger_log_path: Path | None = None,
) -> str:
    """Render the experiments lifecycle card for the canonical guacamayo dashboard.

    Reads from ledger when provided (Step 7). Falls back to the passed experiments
    list for backward compatibility. Renders verdict counts + top-10 table matching
    the hand-maintained card idiom.
    """
    if ledger_path is not None and experiments is None:
        experiments = parse_ledger(ledger_path, ledger_log_path)
    if not experiments:
        return (
            '<div class="card">\n'
            '      <div class="card-title">Experiment verdicts</div>\n'
            '      <p class="card-note">No experiments tracked. Add hypothesis rows to the '
            "tooling ledger.</p>\n"
            "    </div>"
        )
    grad = compute_graduation(experiments)
    confirmed, failed = grad.confirmed, grad.failed
    pending = grad.open_count

    _BADGE = {
        "confirmed": ("confirmed", "var(--good)"),
        "verified": ("confirmed", "var(--good)"),
        "partial-verified": ("partial", "var(--good)"),
        "fixed-pending-commit": ("fixed", "var(--good)"),
        "failed": ("failed", "var(--bad)"),
        "made-worse": ("made worse", "var(--bad)"),
        "failed-lever-gone": ("lever gone", "var(--text-3)"),
        "inconclusive": ("inconclusive", "var(--warn)"),
        "hypothesis": ("open", "var(--text-3)"),
        "trending": ("trending", "var(--text-3)"),
        "applied": ("applied", "var(--text-3)"),
        "fixed": ("fixed", "var(--text-3)"),
        "superseded": ("superseded", "var(--text-3)"),
        "dropped": ("dropped", "var(--text-3)"),
        "duplicate": ("duplicate", "var(--text-3)"),
    }

    def _badge(status: str) -> str:
        key = _status_key(status)
        label, color = _BADGE.get(key, (status[:10], "var(--text-3)"))
        return f'<span class="badge" style="color:{color}">{html.escape(label)}</span>'

    top = sorted(
        experiments,
        key=lambda e: (_STATUS_ORDER.get(_status_key(e.status), 9), e.date),
    )[:10]
    rows = "".join(
        f"<tr>"
        f'<td title="{html.escape(e.name)}">{html.escape(e.name[:50])}</td>'
        f'<td style="font-family:\'DM Mono\',monospace;font-size:11px" title="{html.escape(e.metric)}">{html.escape(e.metric[:30])}</td>'
        f"<td>{_badge(e.status)}</td>"
        f"<td>{html.escape(e.date)}</td>"
        f"</tr>"
        for e in top
    )
    cap = ""
    if len(experiments) > 10:
        cap = (
            f'\n      <p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
            f"Showing top 10 of {len(experiments)}. Full list in tooling-ledger.md.</p>"
        )
    return (
        '<div class="card">\n'
        '      <div class="card-title">Experiment verdicts</div>\n'
        f'      <p class="card-note">{confirmed} confirmed, {failed} failed, '
        f"{grad.inconclusive} inconclusive &mdash; {_grad_rate_text(grad)}. "
        f"{pending} still open (untested hypotheses, excluded from the rate).</p>\n"
        '      <div class="stat-row" style="margin-bottom:16px">\n'
        f'        <div class="stat"><span class="value" style="color:var(--good)">{confirmed}</span>'
        '<span class="label">confirmed</span></div>\n'
        f'        <div class="stat"><span class="value" style="color:var(--bad)">{failed}</span>'
        '<span class="label">failed</span></div>\n'
        f'        <div class="stat"><span class="value" style="color:var(--text-3)">{pending}</span>'
        '<span class="label">pending</span></div>\n'
        "      </div>\n"
        '      <div class="overflow-x">\n'
        '      <table class="exp-table">\n'
        "        <thead><tr><th>Change</th><th>Metric</th><th>Status</th><th>Date</th></tr></thead>\n"
        f"        <tbody>{rows}</tbody>\n"
        f"      </table>\n"
        f"      </div>{cap}\n"
        "    </div>"
    )


_GRAD_ROW = re.compile(r"^\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|", re.MULTILINE)
_RETRO_HEAD = re.compile(r"^## (R\d+)\b.*$", re.MULTILINE)


# Archive verdict word (by prefix, first match wins) -> the closure card's bucket.
# `failed-lever-gone` is about the lever, not the change, so it counts as superseded.
_CLOSURE_BUCKETS = (
    (("verified", "confirmed"), "verified"),
    (("failed-lever-gone", "superseded"), "superseded"),
    (("made-worse",), "made-worse"),
    (("failed",), "failed"),
)


def _closure_bucket(verdict_cell: str) -> str:
    """The bucket one archive Verdict cell counts in; "" for a header or an empty cell."""
    cell = verdict_cell.strip().lower()
    word = re.sub(r"[^a-z/-]", "", cell.split()[0]) if cell else ""
    if not word or word.startswith(("verdict", "---")):
        return ""
    if "verified" in word and "failed" in word:  # "verified/failed" rollup cell
        return "rollup"
    for prefixes, bucket in _CLOSURE_BUCKETS:
        if word.startswith(prefixes):
            return bucket
    return "inconclusive"


def render_loop_closure_card(log_path: Path) -> str:
    """Graduation throughput from the append-only tooling-ledger archive.

    The active ledger says what is being tried; this says what actually landed.
    A verdict alone does not close the loop — graduating the row out of the
    active ledger does, so this counts the archive rather than the verdicts.
    """
    if not log_path.exists():
        return ""
    text = log_path.read_text(encoding="utf-8", errors="replace")

    verdicts: Counter[str] = Counter()
    for _date_cell, _change, _area, verdict_cell, _evidence in _GRAD_ROW.findall(text):
        if bucket := _closure_bucket(verdict_cell):
            verdicts[bucket] += 1

    graduated = sum(verdicts.values())
    if not graduated:
        return ""
    rounds = len(_RETRO_HEAD.findall(text))
    called = verdicts["verified"] + verdicts["failed"] + verdicts["made-worse"]
    hit_rate = verdicts["verified"] / called * 100 if called else 0.0
    # An archive with rows but no `## R<n>` header has no rounds to average over.
    per_round = f"{graduated / rounds:.1f}" if rounds else "—"

    return (
        '<div class="card"><div class="card-title">Loop closure</div>'
        '<p class="card-note">Experiments graduated out of the active ledger into '
        "<code>tooling-ledger-log.md</code>. This is the loop actually closing — a "
        "verdict is a measurement, graduation is a decision.</p>"
        f'<div class="stat-row">'
        f'<div class="stat"><span class="value">{graduated}</span>'
        f'<span class="label">graduated</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--good)">'
        f'{verdicts["verified"]}</span><span class="label">verified</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--bad)">'
        f'{verdicts["failed"]}</span><span class="label">failed</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--bad)">'
        f'{verdicts["made-worse"]}</span><span class="label">made worse</span></div>'
        f'<div class="stat"><span class="value">{hit_rate:.0f}%</span>'
        f'<span class="label">hit rate (of called)</span></div>'
        f'<div class="stat"><span class="value">{rounds}</span>'
        f'<span class="label">retro rounds</span></div>'
        f'<div class="stat"><span class="value">{per_round}</span>'
        f'<span class="label">per round</span></div></div>'
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        "A failed experiment still closes the loop — it is a question answered. "
        "Hit rate is verified out of verified, failed and made worse. Inconclusive and "
        "superseded rows, and rows closed because their lever was removed, are left out "
        "of it.</p></div>"
    )


def render_proposal_sightings_card(sightings_path: Path | None = None) -> str:
    """Delegate to telemetry.sightings — kept here so dashboard.py is the one-stop render import."""
    from telemetry.sightings import render_proposal_sightings_card as _render

    return _render(sightings_path)


_VERDICT_BADGE = {
    "confirmed": "exp-confirmed",
    "trending": "exp-trending",
    "failed": "exp-failed",
    "inconclusive": "exp-pending",
    "unscored": "exp-other",
}


def _render_experiments(experiments: list[Experiment] | None, store: Path | None = None) -> str:
    if not experiments:
        return (
            '<section class="chart"><h3>Experiments</h3>'
            '<p class="note">No experiments tracked. Add hypothesis rows to the '
            "tooling ledger.</p></section>"
        )
    # The ledger's Status: text is hand-written and rarely updated after the row
    # is added, so reading it alone reported "107 pending" while the scorer held
    # 1,395 verdict rows. The scored verdict wins where it exists; the ledger
    # status is the fallback for rows the scorer never reached.
    latest = _latest_verdicts(store)
    # Overdue is judged against the newest observation, not the wall clock: the
    # store is refreshed in batches, so anchoring to the data keeps a render
    # reproducible and stops a stale store from inventing overdue rows.
    today = max(
        (str(r.get("run_at") or "")[:10] for r in latest.values()),
        default=max((e.date for e in experiments), default=""),
    )

    def _verdict_of(e: Experiment) -> str:
        row = latest.get(e.name)
        if row:
            return str(row.get("verdict") or "inconclusive")
        key = _status_key(e.status)
        if key in CONFIRMED_STATUSES:
            return "confirmed"
        if key in FAILED_STATUSES:
            return "failed"
        if key in INCONCLUSIVE_STATUSES:
            return "inconclusive"
        return "unscored"

    tally = Counter(_verdict_of(e) for e in experiments)
    scored = len(experiments) - tally["unscored"]
    decisive = tally["confirmed"] + tally["failed"]
    inconclusive_share = tally["inconclusive"] / scored * 100 if scored else 0.0

    order = {"failed": 0, "trending": 1, "confirmed": 2, "inconclusive": 3, "unscored": 4}
    grouped = sorted(experiments, key=lambda e: (order.get(_verdict_of(e), 9), e.name))

    rows = ""
    overdue_n = 0
    for e in grouped:
        verdict = _verdict_of(e)
        due = _experiment_due(e)
        # Only an undecided experiment can be overdue — a called one is done.
        overdue = bool(due and due < today and verdict in ("inconclusive", "unscored"))
        overdue_n += overdue
        due_cell = (
            f'<span style="color:var(--bad);font-weight:600">{html.escape(due)}</span>'
            if overdue
            else html.escape(due or "—")
        )
        row = latest.get(e.name)
        evidence = relabel_units(str(row.get("evidence") or "")) if row else ""
        title_attr = (
            f' title="{html.escape(_truncate(evidence, 200), quote=True)}"' if evidence else ""
        )
        rows += (
            f"<tr><td>{html.escape(e.name)}</td><td>{html.escape(e.metric)}</td>"
            f'<td><span class="exp-badge {_VERDICT_BADGE.get(verdict, "exp-other")}"'
            f"{title_attr}>"
            f"{html.escape(verdict)}</span></td>"
            f"<td>{html.escape(e.date)}</td><td>{due_cell}</td>"
            f'<td class="trend-cell">{_experiment_trend(e, store)}</td></tr>'
        )

    kpis = (
        f'<div class="stat-row" style="margin-bottom:12px">'
        f'<div class="stat"><span class="value" style="color:var(--good)">{tally["confirmed"]}</span>'
        f'<span class="label">confirmed</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--bad)">{tally["failed"]}</span>'
        f'<span class="label">failed</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--s3)">{tally["trending"]}</span>'
        f'<span class="label">trending</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--warn)">'
        f"{inconclusive_share:.0f}%</span>"
        f'<span class="label">inconclusive of scored</span></div>'
        f'<div class="stat"><span class="value">{tally["unscored"]}</span>'
        f'<span class="label">never scored</span></div>'
        f'<div class="stat"><span class="value" style="color:var(--bad)">{overdue_n}</span>'
        f'<span class="label">overdue</span></div></div>'
    )

    diagnosis = (
        f"{decisive} of {len(experiments)} experiments reached a decisive call. "
        f"The bottleneck is measurability, not outcome: {inconclusive_share:.0f}% of "
        f"scored experiments came back <em>inconclusive</em>, and {tally['unscored']} "
        f"carry no scorable metric at all. An unfalsifiable hypothesis cannot close "
        f"the loop."
    )

    return (
        f'<section class="chart"><h3>Experiments</h3>'
        f"{kpis}"
        f'<p class="note">{diagnosis}</p>'
        f'<div class="table-view"><table>'
        f"<thead><tr><th>Change</th><th>Metric</th><th>Verdict</th><th>Opened</th>"
        f"<th>Due</th><th>7-day trend</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
        f'<p class="frame">Verdict is the scorer\'s latest call from '
        f"<code>experiment_verdicts</code> where the ledger name joins "
        f"({len(latest)} scored experiments); otherwise the ledger's own status. "
        f"Hover a badge for the scoring evidence.</p></section>"
    )


# ---------------------------------------------------------------------------
# Verdict trajectories (LIB-58) — deterministic verdict history per experiment
# ---------------------------------------------------------------------------
#
# `experiment_verdicts` is append-only: every insights run that scores an
# experiment's metric adds a row, so the same experiment accumulates one
# verdict per run over time. That history is the trajectory this section
# renders — hypothesis date, then the ordered sequence of (run_at, verdict)
# observations — so a reader can see an experiment move from `inconclusive`
# to `trending` to `confirmed` across runs, rather than only its latest call.

# Caps on what one trajectory row renders. Without them the region injected
# 302KB into dashboard.html (GUA-137) — 66 experiments' entire scored
# history, each step carrying its full evidence string in a title attribute.
_TRAJECTORY_MAX_STEPS = 12
_TRAJECTORY_EVIDENCE_CHARS = 160


_TRAJECTORY_BADGE_CLASS = {
    "confirmed": "exp-confirmed",
    "trending": "exp-trending",
    "inconclusive": "exp-pending",
    "failed": "exp-failed",
}


def _joiner(previous: dict[str, Any], current: dict[str, Any]) -> str:
    """What joins two steps: an arrow, or a break where the calculation changed (#195).

    Each verdict row carries the calculation version of the signals it read. Two steps
    with different versions measured different things, so no arrow is drawn between them.
    """
    before, after = previous.get("versions"), current.get("versions")
    if same_calculation(before, after):
        return '<span class="verdict-arrow">&rarr;</span>'
    return (
        '<span class="verdict-break" title="calculation changed: '
        f"{html.escape(str(before))} to {html.escape(str(after))}. "
        'Readings on either side are not comparable.">&#8214; calculation changed &#8214;</span>'
    )


def _render_verdict_trajectories(verdict_rows: list[dict[str, Any]] | None) -> str:
    """Render one trajectory (date -> ordered verdict sequence) per experiment.

    `verdict_rows` is the shape returned by `factstore.read_verdicts()`: dicts
    with `experiment`, `date`, `metric`, `verdict`, `evidence`, `run_at`. Rows
    are grouped by experiment name and sorted by `run_at` within each group,
    oldest first, so the sequence reads left-to-right as it happened.
    """
    if not verdict_rows:
        return (
            '<section class="chart"><h3>Verdict trajectories</h3>'
            '<p class="note">No scored verdicts yet. Verdicts accumulate one row '
            "per insights run against the tooling ledger.</p></section>"
        )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in verdict_rows:
        grouped.setdefault(row["experiment"], []).append(row)

    def _steps(runs: list[dict[str, Any]]) -> str:
        """The trailing `_TRAJECTORY_MAX_STEPS` runs, with an elision marker.

        GUA-137: uncapped, this rendered 302KB into the page — every run's full
        evidence string inlined as a title attribute. The recent steps are what
        a trajectory is read for; the elision marker keeps the truncation
        visible rather than silently showing a shorter history than exists.
        """
        ordered = sorted(runs, key=lambda r: r.get("run_at") or "")
        shown = ordered[-_TRAJECTORY_MAX_STEPS:]
        steps = ""
        for previous, r in zip([None, *shown], shown, strict=False):
            if previous is not None:
                steps += _joiner(previous, r)
            steps += (
                f'<span class="verdict-step '
                f'{_TRAJECTORY_BADGE_CLASS.get(r["verdict"], "exp-other")}" '
                f'title="{html.escape(r.get("run_at", ""))}: '
                f'{html.escape(_truncate(relabel_units(str(r.get("evidence") or "")), _TRAJECTORY_EVIDENCE_CHARS))}">'
                f"{html.escape(r['verdict'])}</span>"
            )
        if len(ordered) > len(shown):
            elided = len(ordered) - len(shown)
            steps = (
                f'<span class="verdict-elided" title="{elided} earlier run(s) not shown">'
                f"+{elided}&hellip;</span>"
                '<span class="verdict-arrow">&rarr;</span>' + steps
            )
        return steps

    rows_html = "".join(
        f"<tr><td>{html.escape(name)}</td>"
        f"<td>{html.escape(runs[0].get('date', ''))}</td>"
        f'<td class="verdict-trajectory">{_steps(runs)}</td></tr>'
        for name, runs in sorted(grouped.items(), key=lambda kv: kv[1][0].get("date", ""))
    )
    return (
        '<section class="chart"><h3>Verdict trajectories</h3>'
        f'<p class="note">{len(grouped)} experiment(s) with scored history — '
        "each step is one insights run, oldest to newest.</p>"
        '<div class="table-view"><table>'
        "<thead><tr><th>Experiment</th><th>Hypothesis date</th><th>Verdict sequence</th></tr></thead>"
        f"<tbody>{rows_html}</tbody></table></div></section>"
    )


def render_experiments_region(
    experiments: list[Experiment] | None, store: Path | None = None
) -> str:
    """Return the injectable HTML for the EXPERIMENTS-LIFECYCLE marker region."""
    return _render_experiments(experiments, store)


def render_verdict_trajectories_region(verdict_rows: list[dict[str, Any]] | None) -> str:
    """Return the injectable HTML for a VERDICT-TRAJECTORIES marker region.

    Not wired into any marker set yet — no VERDICT-TRAJECTORIES comment pair
    exists in dashboard.html today. Exposed so a future region-
    injection wire-up (in __main__.py, alongside EXPERIMENTS-LIFECYCLE) can
    reuse this rather than re-deriving the render.
    """
    return _render_verdict_trajectories(verdict_rows)


_GAP_BUCKETS: list[tuple[str, str, str]] = [
    ("decisive", "decisive", "var(--good)"),
    ("needs-collection", "needs a collection", "var(--warn)"),
    ("unobservable", "unobservable by design", "var(--text-3)"),
    ("no-typed-metric", "no typed metric", "var(--stale)"),
    ("unregistered", "unregistered signal", "var(--bad)"),
    ("other", "other inconclusive", "var(--s4)"),
]


def _metric_prefix(metric: str) -> str:
    """The typed-metric prefix of a ledger metric string, or "no-typed"."""
    m = re.match(r"\s*`?(absence|presence|ratio|count-drop):", str(metric or ""))
    return m.group(1) if m else "no-typed"


def render_measurement_gap_region(verdict_rows: list[dict[str, Any]] | None) -> str:
    """MEASUREMENT-GAP region: four-way split of the newest scoring run.

    Replaces the hand-set measurable-vs-blind binary (49 "no factstore
    signal") with the typed reasons the registry now emits. Only the newest
    `run_at` is counted — earlier runs are trajectory, not current state.
    """
    if not verdict_rows:
        return (
            '<div class="card"><div class="card-title">The measurement gap</div>'
            '<p class="card-note">No verdict rows in <code>experiment_verdicts</code> yet. '
            "Run <code>uv run telemetry --facts</code> to score the ledger.</p></div>"
        )

    newest_run = max(str(r.get("run_at") or "") for r in verdict_rows)
    rows = [r for r in verdict_rows if str(r.get("run_at") or "") == newest_run]
    total = len(rows)
    counts = Counter(_gap_bucket(r) for r in rows)

    # Stat row + mix bar over the four-way split (plus residuals when present).
    stats, segments = [], []
    for key, label, color in _GAP_BUCKETS:
        n = counts.get(key, 0)
        if n == 0 and key in {"unregistered", "other"}:
            continue
        stats.append(
            f'<div class="stat"><span class="value" style="color:{color}">{n}</span>'
            f'<span class="label">{label}</span></div>'
        )
        if n:
            segments.append(
                f'<div class="mix-seg" style="width:{100 * n / total:.1f}%;background:{color}" '
                f'title="{label}: {n} of {total}"></div>'
            )

    # Scorable-per-prefix bars: decisive / total per typed-metric prefix,
    # recomputed from the same run rather than hand-tallied.
    prefix_total = Counter(_metric_prefix(r.get("metric", "")) for r in rows)
    prefix_decisive = Counter(
        _metric_prefix(r.get("metric", "")) for r in rows if _gap_bucket(r) == "decisive"
    )
    prefix_rows = ""
    widest = max(prefix_total.values(), default=1)
    for prefix in ("absence", "presence", "ratio", "count-drop", "no-typed"):
        n_total = prefix_total.get(prefix, 0)
        if not n_total:
            continue
        n_dec = prefix_decisive.get(prefix, 0)
        color = "var(--s1)" if n_dec else "var(--bad)"
        prefix_rows += (
            f'<div class="rec-row"><div class="rec-name">{prefix}:</div>'
            f'<div class="rec-track"><div class="rec-fill" '
            f'style="width:{100 * n_total / widest:.0f}%;background:{color};opacity:.6"></div></div>'
            f'<div class="rec-n">{n_dec}/{n_total}</div></div>'
        )

    run_day = html.escape(newest_run[:10])
    return (
        '<div class="card">'
        '<div class="card-title">The measurement gap</div>'
        f'<p class="card-note">Latest scoring run ({run_day}): <strong>{total} hypotheses '
        f"scored, {counts.get('decisive', 0)} decisive</strong>. The rest carry a typed "
        "reason — a claim awaiting a collection change, a claim no telemetry could ever "
        "see, and a claim with no countable metric are different problems with different "
        "fixes.</p>"
        f'<div class="mix-bar">{"".join(segments)}</div>'
        f'<div class="stat-row">{"".join(stats)}</div>'
        f'<div class="rec">{prefix_rows}</div>'
        f'<p style="font-size:11px;color:var(--text-3);margin-top:10px">Computed from the '
        f"{total} <code>experiment_verdicts</code> rows of run {html.escape(newest_run)}; "
        f"decisive = confirmed / failed / trending. Bars show decisive/total per "
        f"typed-metric prefix.</p>"
        "</div>"
    )


# GUA-151 step 5: the runway. Dot position from the row's due date, fill from
# its newest verdict, clusters when rows share a deadline. Rows with no due
# date cannot age, so they are counted out loud rather than dropped.


def _runway_dot_class(verdict: str) -> tuple[str, str]:
    """(css background, legend bucket) for a ledger row's newest verdict."""
    return {
        "confirmed": ("var(--good)", "confirmed"),
        "failed": ("var(--bad)", "failed"),
        "trending": ("var(--s1)", "trending"),
    }.get(verdict, ("var(--stale)", "inconclusive"))


def render_runway_region(
    experiments: list[Experiment] | None,
    store: Path | None = None,
    *,
    today: str | None = None,
) -> str:
    """RUNWAY region: every live ledger row on a due-date axis."""
    if not experiments:
        return (
            '<div class="card"><div class="card-title">The runway</div>'
            '<p class="card-note">No live rows in <code>tooling-ledger.md</code>.</p></div>'
        )
    today = today or _datetime.now(UTC).astimezone().date().isoformat()
    latest = _latest_verdicts(store)

    dated: dict[str, list[tuple[Experiment, str]]] = {}
    undated: list[Experiment] = []
    for exp in experiments:
        due = _experiment_due(exp)
        if due is None:
            undated.append(exp)
        else:
            dated.setdefault(due, []).append((exp, due))

    if not dated:
        return (
            '<div class="card"><div class="card-title">The runway</div>'
            f'<p class="card-note"><b>{len(undated)}</b> live rows, none carrying a '
            "due date — nothing can age, so nothing can surface as late.</p></div>"
        )

    axis_min = min(min(dated), today)
    axis_max = max(max(dated), today)
    span = max((_date.fromisoformat(axis_max) - _date.fromisoformat(axis_min)).days, 1)

    def pos(day: str) -> float:
        return 100 * (_date.fromisoformat(day) - _date.fromisoformat(axis_min)).days / span

    today_pos = pos(today)
    overdue_total = 0
    marks = ""
    for due in sorted(dated):
        rows = dated[due]
        is_over = due < today
        if is_over:
            overdue_total += len(rows)
        verdicts = [str((latest.get(exp.name) or {}).get("verdict") or "") for exp, _ in rows]
        if len(rows) > 1:
            names = "; ".join(_truncate(exp.name, 60) for exp, _ in rows[:6])
            more = f" (+{len(rows) - 6} more)" if len(rows) > 6 else ""
            title = (
                f"{len(rows)} hypotheses due {due}"
                f"{' — overdue' if is_over else ''}. {html.escape(names)}{more}"
            )
            marks += (
                f'<div class="rw-cluster" style="left:{pos(due):.1f}%'
                f'{";border-color:var(--bad)" if is_over else ""}" '
                f'title="{title}">{len(rows)}{" &#9873;" if is_over else ""}</div>'
            )
        else:
            exp, _ = rows[0]
            color, bucket = _runway_dot_class(verdicts[0])
            title = html.escape(
                f"{_truncate(exp.name, 80)} — {_truncate(exp.metric, 60)}. "
                f"{bucket}{', overdue' if is_over else ''}. Due {due}."
            )
            marks += (
                f'<div class="rw-dot" style="left:{pos(due):.1f}%;background:{color}'
                f'{";outline:1.5px solid var(--bad)" if is_over else ""}" title="{title}"></div>'
            )

    # Verdict mix over the dated rows, for the legend counts.
    buckets = Counter(
        _runway_dot_class(str((latest.get(exp.name) or {}).get("verdict") or ""))[1]
        for rows in dated.values()
        for exp, _ in rows
    )
    dated_total = sum(len(rows) for rows in dated.values())
    legend = "".join(
        f'<span><i class="rw-sw" style="background:{color}"></i> {bucket} ({buckets[bucket]})</span>'
        for bucket, color in (
            ("confirmed", "var(--good)"),
            ("trending", "var(--s1)"),
            ("failed", "var(--bad)"),
            ("inconclusive", "var(--stale)"),
        )
        if buckets.get(bucket)
    )

    # Quarter-point axis ticks keep the scale readable at any span.
    ticks = "".join(
        f"<span>{(_date.fromisoformat(axis_min) + timedelta(days=round(span * f))).strftime('%b %d')}</span>"
        for f in (0, 0.25, 0.5, 0.75, 1)
    )

    return (
        '<div class="card">'
        f'<div class="card-title">The runway &mdash; {len(experiments)} hypotheses by due date</div>'
        f'<p class="card-note">Each mark is one live ledger row at its due date; clusters '
        f"share a deadline. Fill is the row's newest verdict. "
        f"<strong>{overdue_total} of {dated_total} dated rows are overdue</strong> as of {today}.</p>"
        '<div class="runway">'
        f'<div class="rw-scale"><span></span><div class="rw-ticks">{ticks}</div></div>'
        '<div class="rw-band first"><div class="rw-label">all rows</div>'
        f'<div class="rw-track"><div class="rw-past" style="width:{today_pos:.1f}%"></div>'
        f'<div class="rw-today" style="left:{today_pos:.1f}%"></div>{marks}</div></div>'
        f'<div class="rw-legend">{legend}</div>'
        "</div>"
        f'<p style="font-size:11px;color:var(--text-3);margin-top:10px">'
        f"<b>{len(undated)}</b> rows carry no due date — they cannot age and will never "
        f"surface as late. Derived from <code>tooling-ledger.md</code> + "
        f"<code>experiment_verdicts</code> at render time.</p>"
        "</div>"
    )


# GUA-151: cadence. In the plan's inventory (Tier 2) and required by its
# verification clause (no hand-maintained numbers left on Experiments): the
# retro gaps and the due horizon drift as rounds land, so they are derived
# from the same sources every render.


def render_cadence_region(
    ledger_log_path: Path | None,
    experiments: list[Experiment] | None,
) -> str:
    """CADENCE region: actual retro cadence vs the due horizon rows are given."""
    rounds = [(num, day) for num, day in _retro_rounds(ledger_log_path) if day]
    rounds.sort(key=lambda r: r[1])

    gap_rows = ""
    gaps: list[int] = []
    if len(rounds) >= 2:
        pairs = list(pairwise(rounds))[-6:]
        widest = max(
            ((_date.fromisoformat(b[1]) - _date.fromisoformat(a[1])).days for a, b in pairs),
            default=1,
        )
        for (num_a, day_a), (num_b, day_b) in pairs:
            gap = (_date.fromisoformat(day_b) - _date.fromisoformat(day_a)).days
            gaps.append(gap)
            width = 100 * gap / max(widest, 1)
            gap_rows += (
                f'<div class="rec-row"><div class="rec-name">R{num_a} &rarr; R{num_b} '
                f"<small>{day_a[5:]} &rarr; {day_b[5:]}</small></div>"
                f'<div class="rec-track"><div class="rec-fill" '
                f'style="width:{width:.0f}%;background:var(--s3)"></div></div>'
                f'<div class="rec-n">{gap}d</div></div>'
            )

    horizons = [
        (_date.fromisoformat(due) - _date.fromisoformat(exp.date)).days
        for exp in experiments or []
        if (due := _experiment_due(exp)) and re.match(r"\d{4}-\d{2}-\d{2}$", exp.date or "")
    ]
    horizon_row = ""
    if horizons:
        horizons.sort()
        typical = horizons[len(horizons) // 2]
        horizon_row = (
            f'<div class="rec-row"><div class="rec-name">typical due horizon '
            f"<small>median over {len(horizons)} dated rows</small></div>"
            f'<div class="rec-track"><div class="rec-fill" '
            f'style="width:100%;background:var(--s4)"></div></div>'
            f'<div class="rec-n">{typical}d</div></div>'
        )

    if not gap_rows and not horizon_row:
        return (
            '<div class="card"><div class="card-title">Cadence &mdash; the due-date question</div>'
            '<p class="card-note">No dated retro rounds in the ledger log yet.</p></div>'
        )

    typical_gap = sorted(gaps)[len(gaps) // 2] if gaps else None
    note = (
        f"Retro actually fires every <strong>{min(gaps)}&ndash;{max(gaps)} days</strong> "
        f"(median {typical_gap}d over the last {len(gaps)} intervals)."
        if gaps
        else ""
    )
    if gaps and typical_gap and max(gaps) > 4 * typical_gap:
        # One long gap is a stretch when no retro ran, not the cadence; say which it is.
        note += (
            f" The {max(gaps)}-day interval is a stretch in which no retro ran; "
            f"the median is the usual cadence."
        )
    return (
        '<div class="card">'
        '<div class="card-title">Cadence &mdash; the due-date question</div>'
        f'<p class="card-note">Due dates written far beyond the actual retro cadence pile '
        f"up unaudited. {note} <code>/hypothesis</code> computes new due dates at 2 retro "
        f"rounds from creation; rows predating it keep their hand-typed horizon.</p>"
        f'<div class="rec">{gap_rows}{horizon_row}</div>'
        f'<p style="font-size:11px;color:var(--text-3);margin-top:8px">Derived from '
        f"retro-round dates in <code>tooling-ledger-log.md</code> and due dates in "
        f"<code>tooling-ledger.md</code> at render time.</p>"
        "</div>"
    )

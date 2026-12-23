"""Loop Health tab: pipeline stage liveness, scope decisions, the harness row, plane counts and the decision log."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections import Counter
from datetime import UTC, timedelta
from datetime import datetime as _datetime
from pathlib import Path
from typing import Any

from telemetry.dashboard.sources import (
    _HARNESS_HOOK_THRESHOLD,
    _RETRO_HEADER,
    Experiment,
    _gap_bucket,
    _private_repos,
    _retro_rounds,
    parse_hook_log,
)
from telemetry.dashboard.style import (
    _truncate,
)
from telemetry.factstore import (
    read_all,
    read_verdicts,
)
from telemetry.gitstore import read_issues

_INSIGHTS_DATE = re.compile(r"^## \d{4}-\d{2}-\d{2}", re.MULTILINE)
_FEEDBACK_RUN_HEADER = re.compile(r"^# Feedback Run\s*[—-]\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)


def _age_label(dt: _datetime | None, *, now: _datetime) -> tuple[str, str]:
    """Return (glyph, text) describing how long ago *dt* was.

    Freshness thresholds:
      green  ✓  < 24 h
      yellow ⚠  1–7 d
      red    ✗  > 7 d  or never seen
    """
    if dt is None:
        return "✗", "never"
    delta = now - dt
    hours = delta.total_seconds() / 3600
    if hours < 24:
        if hours < 1:
            mins = int(delta.total_seconds() / 60)
            return "✓", f"{mins}m ago"
        return "✓", f"{int(hours)}h ago"
    days = int(hours / 24)
    if days == 1:
        return "⚠", "1d ago"
    if days <= 7:
        return "⚠", f"{days}d ago"
    return "✗", f"{days}d ago"


def _cell_style(glyph: str) -> str:
    if glyph == "✓":
        return "color:var(--good)"
    if glyph == "⚠":
        return "color:var(--warn)"
    return "color:var(--bad)"


def _last_spawn_failure(actions_log: Path, action: str) -> str | None:
    """Reason the newest *action* spawn failed, or None if it did not fail.

    Declines are skipped: "already ran today" says nothing about whether the last real
    attempt worked.
    """
    if not actions_log.exists():
        return None
    for line in reversed(actions_log.read_text(encoding="utf-8", errors="replace").splitlines()):
        if action not in line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("action") != action or rec.get("outcome") == "declined":
            continue
        if rec.get("outcome") == "failed":
            return str(rec.get("reason") or "no reason recorded")
        return None
    return None


def render_pipeline_health_region(store: Path, sounding_root: Path | None = None) -> str:
    """Compact pipeline-health card for the Loop Health tab.

    Reads five sources to answer whether each stage of the metacognition
    pipeline last ran recently:

    * Capture  — ``sessions.db`` mtime  (librarian-owned; guacamayo reads it)
    * Insights — ``insights-log.md`` max date header
    * Feedback — ``feedback-log.md`` last ``# Feedback Run`` header (grey when never run)
    * Retro    — ``tooling-ledger-log.md`` last ``## R<N>`` header
    * Config   — ``tooling-ledger.md`` open hypothesis count

    Color coding: green (<24 h), yellow (1–7 d), red (>7 d or absent). Insights and Retro
    are also red when their last unattended run failed, whatever the age of their output:
    a fresh file written by hand must not hide a dead scheduler.
    Each cell also renders the row count used so the frame is always visible.

    Only Capture comes from *store*; the other four live under guacamayo's
    ``.sounding/``. Per D1 the store default points at librarian's DB, so
    deriving the sounding root from *store* resolves into librarian and every
    stage but Capture silently reads a non-existent path and renders "never" —
    a dead-looking loop that is actually alive. Callers pass *sounding_root*
    explicitly; the store-relative fallback is kept only for the co-located
    layout used by tests.
    """
    now = _datetime.now(UTC)
    if sounding_root is None:
        sounding_root = store.parent.parent / ".sounding"

    # ── Capture: sessions.db mtime ──────────────────────────────────────────
    cap_dt: _datetime | None = None
    cap_rows: int = 0
    if store.exists():
        mtime = store.stat().st_mtime
        cap_dt = _datetime.fromtimestamp(mtime, tz=UTC)
        # Row count from the factstore (already loaded elsewhere; cheap re-read here)
        try:
            rows = read_all(store)
            cap_rows = len(rows)
        except (OSError, ValueError):
            cap_rows = 0
    cap_glyph, cap_label = _age_label(cap_dt, now=now)

    # ── Insights: latest date header in insights-log.md ─────────────────────
    ins_dt: _datetime | None = None
    ins_path = sounding_root / "insights" / "insights-log.md"
    if ins_path.exists():
        text = ins_path.read_text(encoding="utf-8", errors="replace")
        dates = _INSIGHTS_DATE.findall(text)
        if dates:
            latest = max(d.lstrip("# ").strip() for d in dates)
            try:
                ins_dt = _datetime.fromisoformat(latest).replace(tzinfo=UTC)
            except ValueError:
                pass
    ins_glyph, ins_label = _age_label(ins_dt, now=now)

    # ── Retro: last ## R<N> header in tooling-ledger-log.md ─────────────────
    retro_dt: _datetime | None = None
    retro_label_text = "never"
    ledger_log = sounding_root / "tooling-ledger-log.md"
    if ledger_log.exists():
        text = ledger_log.read_text(encoding="utf-8", errors="replace")
        headers = _RETRO_HEADER.findall(text)
        if headers:
            # tooling-ledger-log.md sections are NOT chronological (R0, R1, R10, R11, R9…R2).
            # Pick the header whose date is latest; fall back to highest round number.
            best_header = None
            best_dt: _datetime | None = None
            best_round = -1
            for hdr in headers:
                idx = text.find(hdr)
                snippet = text[idx : idx + 120]
                date_m = re.search(r"\d{4}-\d{2}-\d{2}", snippet)
                round_m = re.search(r"## R(\d+)", hdr)
                round_n = int(round_m.group(1)) if round_m else -1
                if date_m:
                    try:
                        dt = _datetime.fromisoformat(date_m.group()).replace(tzinfo=UTC)
                        if best_dt is None or dt > best_dt:
                            best_dt = dt
                            best_header = hdr
                            best_round = round_n
                    except ValueError:
                        pass
                if best_dt is None and round_n > best_round:
                    best_round = round_n
                    best_header = hdr
            last_header = best_header  # e.g. "## R11"
            # Find the matching occurrence to extract date
            idx = text.find(last_header)
            snippet = text[idx : idx + 120]
            date_match = re.search(r"\d{4}-\d{2}-\d{2}", snippet)
            if date_match:
                try:
                    retro_dt = _datetime.fromisoformat(date_match.group()).replace(tzinfo=UTC)
                    retro_label_text = f"{last_header.strip()} · {date_match.group()}"
                except ValueError:
                    retro_label_text = last_header.strip()
            else:
                retro_label_text = last_header.strip()
    retro_glyph, retro_age = _age_label(retro_dt, now=now)

    # ── Config: open hypothesis count in tooling-ledger.md ──────────────────
    hyp_count = 0
    ledger_active = sounding_root / "tooling-ledger.md"
    if ledger_active.exists():
        text = ledger_active.read_text(encoding="utf-8", errors="replace")
        # Count non-header table rows (hypothesis rows start with |)
        rows_found = [
            ln
            for ln in text.splitlines()
            if ln.startswith("|") and not re.match(r"\|[-\s|]+\|", ln)
        ]
        # Subtract the header row
        hyp_count = max(0, len(rows_found) - 1)

    # ── Feedback: last # Feedback Run header in feedback-log.md ─────────────
    # Manual gate, but still observable: a gate that never fires is exactly what
    # a "healthy" pipeline would otherwise hide. Absent log renders grey "never
    # run" rather than red, so an unfired gate reads as awaiting its first run.
    fb_dt: _datetime | None = None
    fb_path = sounding_root / "telemetry" / "feedback-log.md"
    if fb_path.exists():
        dates = _FEEDBACK_RUN_HEADER.findall(fb_path.read_text(encoding="utf-8", errors="replace"))
        if dates:
            try:
                fb_dt = _datetime.fromisoformat(max(dates)).replace(tzinfo=UTC)
            except ValueError:
                fb_dt = None
    if fb_dt is None:
        fb_glyph, fb_label = "—", "never run"
        fb_detail, fb_style = "manual gate — not yet run", "color:var(--text-3)"
    else:
        fb_glyph, fb_label = _age_label(fb_dt, now=now)
        fb_detail, fb_style = "manual gate", _cell_style(fb_glyph)

    def _stage(name: str, glyph: str, label: str, detail: str, style: str) -> str:
        return (
            f'<div class="ph-cell" style="{style}">'
            f'<div class="ph-name">{html.escape(name)}</div>'
            f'<div class="ph-glyph">{glyph}</div>'
            f'<div class="ph-label">{html.escape(label)}</div>'
            f'<div class="ph-detail" style="font-size:11px;color:var(--text-3)">'
            f"{html.escape(detail)}</div>"
            f"</div>"
        )

    ins_detail = ins_path.name if ins_path.exists() else "not found"
    actions_log = sounding_root / "telemetry" / "actions.jsonl"
    if reason := _last_spawn_failure(actions_log, "spawn_insights"):
        ins_glyph, ins_detail = "✗", f"last auto-run failed: {reason}"
    if reason := _last_spawn_failure(actions_log, "spawn_retro"):
        retro_glyph, retro_label_text = "✗", f"last auto-run failed: {reason}"

    config_label = f"{hyp_count} pending" if hyp_count else "0 pending"
    config_style = "color:var(--warn)" if hyp_count > 5 else "color:var(--text-2)"

    cells = "".join(
        [
            _stage("Capture", cap_glyph, cap_label, f"{cap_rows} rows", _cell_style(cap_glyph)),
            _stage(
                "Insights",
                ins_glyph,
                ins_label,
                ins_detail,
                _cell_style(ins_glyph),
            ),
            _stage("Feedback", fb_glyph, fb_label, fb_detail, fb_style),
            _stage("Retro", retro_glyph, retro_age, retro_label_text, _cell_style(retro_glyph)),
            _stage("Config", "·", config_label, "open hypotheses", config_style),
        ]
    )

    return (
        '<div class="card">'
        '<div class="card-title">Pipeline health</div>'
        '<p class="card-note">Each stage of the metacognition pipeline — last run time '
        "and freshness. Green &lt;24 h, yellow 1–7 d, red &gt;7 d, never, or last automatic run failed. "
        "Feedback is a permanent human gate — manual, but still aged, so a gate "
        "that never fires cannot hide behind a healthy loop.</p>"
        f'<div class="ph-grid" style="display:flex;gap:12px;flex-wrap:wrap;margin-top:12px">'
        f"{cells}</div>"
        '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'
        "Capture = sessions.db mtime; Insights = insights-log.md max date; "
        "Feedback = feedback-log.md last run header; "
        "Retro = tooling-ledger-log.md last R# header; Config = open hypothesis rows.</p>"
        "</div>"
    )


def render_scope_decisions_region(scope_log: Path | None) -> str:
    """Render the triage pipeline card from scope-decisions.jsonl."""
    if not scope_log or not scope_log.exists():
        return (
            '<div class="card">'
            '<div class="card-title">Triage pipeline</div>'
            '<p class="card-note">No scope decisions yet. '
            "Run <code>/workflow-scope &lt;issue#&gt;</code> to triage a backlog issue.</p>"
            "</div>"
        )

    records = []
    for line in scope_log.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    if not records:
        return (
            '<div class="card">'
            '<div class="card-title">Triage pipeline</div>'
            '<p class="card-note">No scope decisions recorded yet.</p>'
            "</div>"
        )

    total = len(records)
    outcomes = [r for r in records if r.get("outcome")]
    ready = sum(1 for r in outcomes if r["outcome"] == "ready")
    blocked = sum(1 for r in outcomes if r["outcome"] == "blocked")
    retries = sum(int(r.get("retries") or 0) for r in outcomes)

    entry_points: dict[str, int] = {}
    for r in records:
        ep = r.get("entry_point", "unknown")
        entry_points[ep] = entry_points.get(ep, 0) + 1

    ep_bar = "".join(
        f'<div style="flex:{cnt};background:{_scope_color(ep)};display:flex;'
        f"align-items:center;justify-content:center;font-size:10px;color:white;"
        f'font-weight:600;min-width:30px;border-radius:3px">{ep}</div>'
        for ep, cnt in sorted(entry_points.items(), key=lambda kv: -kv[1])
    )

    job_types: dict[str, int] = {}
    for r in records:
        jt = r.get("job_type", "unknown")
        job_types[jt] = job_types.get(jt, 0) + 1

    jt_bar = "".join(
        f'<div style="flex:{cnt};background:{_job_type_color(jt)};display:flex;'
        f"align-items:center;justify-content:center;font-size:10px;color:white;"
        f'font-weight:600;min-width:30px;border-radius:3px">{jt}</div>'
        for jt, cnt in sorted(job_types.items(), key=lambda kv: -kv[1])
    )

    return (
        '<div class="card">'
        '<div class="card-title">Triage pipeline</div>'
        f'<p class="card-note">{total} issues scoped. '
        f"{ready} reached READY, {blocked} blocked, {retries} total retries.</p>"
        f'<div style="display:flex;height:24px;border-radius:5px;overflow:hidden;'
        f'margin:12px 0;gap:2px">{ep_bar}</div>'
        '<div style="display:flex;gap:16px;font-size:11px;color:var(--text-2);margin-bottom:8px">'
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--s3)"></span>'
        "plan (research skipped)</span>"
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--s1)"></span>'
        "research</span>"
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--s4)"></span>'
        "refine</span></div>"
        f'<div style="display:flex;height:24px;border-radius:5px;overflow:hidden;'
        f'margin:8px 0;gap:2px">{jt_bar}</div>'
        '<div style="display:flex;gap:16px;font-size:11px;color:var(--text-2);margin-bottom:8px">'
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--bad)"></span>'
        "debug</span>"
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--s1)"></span>'
        "new-feature</span>"
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--ac-violet)"></span>'
        "refactor</span>"
        '<span style="display:flex;align-items:center;gap:4px">'
        '<span style="width:8px;height:8px;border-radius:50%;background:var(--text-3)"></span>'
        "chore</span></div>"
        "</div>"
    )


def _scope_color(entry_point: str) -> str:
    return {
        "research": "var(--s1)",
        "plan": "var(--s3)",
        "refine": "var(--s4)",
    }.get(entry_point, "var(--text-3)")


def _job_type_color(job_type: str) -> str:
    return {
        "debug": "var(--bad)",
        "new-feature": "var(--s1)",
        "refactor": "var(--ac-violet)",
        "chore": "var(--text-3)",
    }.get(job_type, "var(--text-3)")


# GUA-151 step 3: the harness card. The rule the static card stated becomes
# the assertion — a cell's state derives from *recency* (gap since the last
# successful run vs the job's cadence) and *breadth* (unique hooks in the pass
# log vs threshold), never from exit codes: every stalled job also exits 0.
_JOB_FINISHED = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) --- run finished \(exit (\d+)\)$", re.MULTILINE
)
_HARNESS_WINDOW_DAYS = 14


def _job_runs(log_path: Path) -> list[_datetime]:
    """Timestamps of successful (exit 0) run completions in a telemetry log.

    Timestamps are naive local time as the cron wrapper writes them; callers
    compare against a naive `now` in the same clock.
    """
    if not log_path.exists():
        return []
    runs: list[_datetime] = []
    for day, clock, exit_code in _JOB_FINISHED.findall(
        log_path.read_text(encoding="utf-8", errors="replace")
    ):
        if exit_code != "0":
            continue
        try:
            runs.append(_datetime.fromisoformat(f"{day}T{clock}"))
        except ValueError:
            continue
    return sorted(runs)


def _gap_days_label(delta_days: float) -> str:
    if delta_days < 1:
        hours = delta_days * 24
        return f"{hours:.0f}h" if hours >= 1 else f"{hours * 60:.0f}m"
    return f"{delta_days:.0f}d"


def _harness_cell(
    name: str,
    cadence: str,
    runs: list[_datetime],
    *,
    now: _datetime,
    warn_after_h: float,
    bad_after_h: float,
    detail_extra: str = "",
) -> str:
    """One hz-cell: state from the gap since the last successful run."""
    if not runs:
        state, color, bg = "&#10007; never ran", "var(--bad)", "var(--bad-bg)"
        detail = "No successful run in the log window."
        day_bar = ""
    else:
        last = runs[-1]
        gap_h = (now - last).total_seconds() / 3600
        if gap_h <= warn_after_h:
            state, color, bg = "&#10003; healthy", "var(--good)", "var(--good-bg)"
        elif gap_h <= bad_after_h:
            state, color, bg = (
                f"~ {_gap_days_label(gap_h / 24)} since last",
                "var(--warn)",
                "var(--warn-bg)",
            )
        else:
            state, color, bg = (
                f"&#10007; {_gap_days_label(gap_h / 24)} gap",
                "var(--bad)",
                "var(--bad-bg)",
            )

        # Longest silence between consecutive runs (and trailing silence to now)
        # over the whole log — how the 08-04 -> 08-17 facts gap stays visible
        # even after the job recovers.
        gaps = [(runs[i + 1] - runs[i], runs[i], runs[i + 1]) for i in range(len(runs) - 1)]
        longest = max(gaps, default=None, key=lambda g: g[0])
        detail = f"Last successful run <b>{last.strftime('%m-%d %H:%M')}</b>."
        if longest and longest[0].days >= 2:
            detail += (
                f" Longest gap <b>{longest[0].days}d</b> "
                f"({longest[1].strftime('%m-%d')} &rarr; {longest[2].strftime('%m-%d')})."
            )
        if detail_extra:
            detail += f" {detail_extra}"

        # One block per day, newest right: filled when >=1 successful run.
        days = [
            (now - timedelta(days=offset)).date()
            for offset in range(_HARNESS_WINDOW_DAYS - 1, -1, -1)
        ]
        ran = {r.date() for r in runs}
        day_bar = (
            '<div style="display:flex;gap:2px;margin-top:6px" title="one block per day, '
            f'oldest left, {_HARNESS_WINDOW_DAYS} days">'
            + "".join(
                f'<span style="flex:1;height:8px;border-radius:2px;'
                f"background:{'var(--good)' if d in ran else 'var(--bad)'};"
                f'opacity:{"0.8" if d in ran else "0.35"}" title="{d.isoformat()}: '
                f'{"ran" if d in ran else "no successful run"}"></span>'
                for d in days
            )
            + "</div>"
        )

    return (
        f'<div class="hz-cell" style="--hc:{color}">'
        f'<div class="hz-name">{html.escape(name)}</div><div class="hz-sub">{html.escape(cadence)}</div>'
        f'<span class="hz-state" style="background:{bg};color:{color}">{state}</span>'
        f'<div class="hz-detail">{detail}</div>{day_bar}'
        "</div>"
    )


def render_harness_region(
    logs_dir: Path,
    hook_log: Path,
    store: Path,
    *,
    now: _datetime | None = None,
    hook_threshold: int = _HARNESS_HOOK_THRESHOLD,
) -> str:
    """HARNESS region: collection-job liveness from the logs themselves.

    Cells: board (10-min tick), facts (daily), verdict scoring (newest
    `run_at` in the store), hook-log breadth (unique hooks vs threshold).

    `hook_log` is `.hook-log.jsonl` (the `log_event` stream), not the pass log:
    no hook has written to `.hook-pass-log.jsonl` since 2026-09-01, so the
    breadth cell measured a dead logger for 80 days (retro R14, F2).
    """
    # Naive *local* wall-clock, to match the clock the cron wrapper stamps the
    # logs with (structlog lines in the same files are UTC; those are not the
    # lines parsed here).
    now = now or _datetime.now(UTC).astimezone().replace(tzinfo=None)

    board_cell = _harness_cell(
        "board",
        "every 10 min",
        _job_runs(logs_dir / "telemetry-board.log"),
        now=now,
        warn_after_h=1,
        bad_after_h=6,
    )
    facts_cell = _harness_cell(
        "facts",
        "daily 09:00",
        _job_runs(logs_dir / "telemetry-facts.log"),
        now=now,
        warn_after_h=36,
        bad_after_h=72,
        detail_extra="Local JSONL rotates in ~5 days; a multi-day gap loses sessions.",
    )

    # Verdict scoring: recency of the newest run_at, not a log file — the
    # store is the artifact the job exists to write.
    verdict_rows = read_verdicts(store)
    if verdict_rows:
        newest_run = max(str(r.get("run_at") or "") for r in verdict_rows)
        run_count = len({str(r.get("run_at") or "") for r in verdict_rows})
        scored = sum(1 for r in verdict_rows if str(r.get("run_at") or "") == newest_run)
        try:
            newest_dt = _datetime.fromisoformat(newest_run).replace(tzinfo=None)
            gap_h = (now - newest_dt).total_seconds() / 3600
        except ValueError:
            gap_h = float("inf")
        if gap_h <= 36:
            v_state, v_color, v_bg = "&#10003; healthy", "var(--good)", "var(--good-bg)"
        elif gap_h <= 72:
            v_state, v_color, v_bg = "~ aging", "var(--warn)", "var(--warn-bg)"
        else:
            v_state, v_color, v_bg = "&#10007; stale", "var(--bad)", "var(--bad-bg)"
        v_detail = (
            f"Scored <b>{scored}</b> hypotheses in the newest run "
            f"({html.escape(newest_run[:16])}) across <b>{run_count}</b> recorded runs."
        )
    else:
        v_state, v_color, v_bg = "&#10007; no runs", "var(--bad)", "var(--bad-bg)"
        v_detail = "No rows in <code>experiment_verdicts</code>."
    verdict_cell = (
        f'<div class="hz-cell" style="--hc:{v_color}">'
        '<div class="hz-name">verdict scoring</div><div class="hz-sub">per insights run</div>'
        f'<span class="hz-state" style="background:{v_bg};color:{v_color}">{v_state}</span>'
        f'<div class="hz-detail">{v_detail}</div></div>'
    )

    # Hook breadth: unique hooks writing the event log vs the threshold. Narrow
    # breadth means most hooks exit 0 without calling log_event — unobservable,
    # not absent.
    hook_events = parse_hook_log(hook_log)
    hook_counts = Counter(str(e.get("hook") or "") for e in hook_events if e.get("hook"))
    breadth = len(hook_counts)
    if breadth >= hook_threshold:
        h_state, h_color, h_bg = "&#10003; healthy", "var(--good)", "var(--good-bg)"
    elif hook_events:
        h_state, h_color, h_bg = (
            f"~ {breadth} of {hook_threshold} hooks",
            "var(--warn)",
            "var(--warn-bg)",
        )
    else:
        h_state, h_color, h_bg = "&#10007; empty log", "var(--bad)", "var(--bad-bg)"
    top = ", ".join(f"<code>{html.escape(k)}</code> {v}" for k, v in hook_counts.most_common(3))
    h_detail = (
        f"<b>{breadth}</b> unique hooks across {len(hook_events)} hook events"
        f"{' (' + top + ')' if top else ''}. Breadth below {hook_threshold} means "
        "hooks exit 0 without logging — unobservable, not absent."
    )
    hooks_cell = (
        f'<div class="hz-cell" style="--hc:{h_color}">'
        '<div class="hz-name">hook log</div><div class="hz-sub">per tool call</div>'
        f'<span class="hz-state" style="background:{h_bg};color:{h_color}">{h_state}</span>'
        f'<div class="hz-detail">{h_detail}</div></div>'
    )

    return (
        f'<div class="hz">{board_cell}{facts_cell}{verdict_cell}{hooks_cell}</div>'
        f'<p style="font-size:11px;color:var(--text-3);margin-top:10px">Derived from '
        f"<code>logs/telemetry-*.log</code> (exit-0 completions only), "
        f"<code>experiment_verdicts</code>, and <code>.hook-log.jsonl</code> at render time. "
        f"Cell state asserts on recency and breadth, never exit code.</p>"
    )


# GUA-151 step 4: plane-strip body counts. Only the stat line under each
# plane is derived; stage verdicts and break sentences are architectural
# judgements and stay hand-set (a partial `promote` stage is a judgement no
# query returns). Three marker pairs, one per plane, because the stat lines
# are not contiguous in the markup.


def _findings_totals(store: Path) -> tuple[int, int]:
    """(total findings, blocker findings) from the store's findings table.

    factstore exposes only the writer for this table; the count query lives
    here rather than widening factstore's API for one caller.
    """
    if not store.exists():
        return 0, 0
    conn = sqlite3.connect(store)
    try:
        # Rows without a finding_uid are copies: see factstore.read_findings.
        total = conn.execute(
            "SELECT COUNT(*) FROM findings WHERE finding_uid IS NOT NULL"
        ).fetchone()[0]
        blockers = conn.execute(
            "SELECT COUNT(*) FROM findings"
            " WHERE finding_uid IS NOT NULL AND merge_impact = 'blocker'"
        ).fetchone()[0]
    except sqlite3.OperationalError:
        return 0, 0
    finally:
        conn.close()
    return int(total), int(blockers)


def _consistency_counts(consistency_path: Path | None) -> tuple[int | None, int | None]:
    """(open inconsistencies, unmatchable plans) from consistency.json."""
    if not consistency_path or not consistency_path.exists():
        return None, None
    try:
        data = json.loads(consistency_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None, None
    total = data.get("total")
    unmatchable = data.get("unmatchable_plans")
    return (
        int(total) if isinstance(total, int) else None,
        int(unmatchable) if isinstance(unmatchable, int) else None,
    )


def render_plane_counts_regions(
    store: Path,
    *,
    consistency_path: Path | None,
    experiments: list[Experiment] | None,
    ledger_log_path: Path | None,
    reflections_dir: Path | None,
    hook_log: Path,
    hook_threshold: int = _HARNESS_HOOK_THRESHOLD,
) -> dict[str, str]:
    """The three PLANE-COUNTS-* regions, keyed ready for the injection dict."""
    missing = '<span style="color:var(--text-3)">?</span>'

    findings_total, blockers = _findings_totals(store)
    issues = len(read_issues(store))
    inconsistencies, unmatchable = _consistency_counts(consistency_path)
    work = (
        f"<b>{findings_total:,}</b> findings &middot; <b>{blockers}</b> blockers &middot; "
        f"<b>{issues}</b> issues &middot; "
        f"<b>{inconsistencies if inconsistencies is not None else missing}</b> open inconsistencies &middot; "
        f"<b>{unmatchable if unmatchable is not None else missing}</b> plans unmatchable to an issue"
    )

    sessions = len(read_all(store))
    reflections = (
        len(list(reflections_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*.md")))
        if reflections_dir and reflections_dir.is_dir()
        else None
    )
    rounds = _retro_rounds(ledger_log_path)
    verdict_rows = read_verdicts(store)
    decisive = 0
    live = len(experiments) if experiments else 0
    if verdict_rows:
        newest_run = max(str(r.get("run_at") or "") for r in verdict_rows)
        decisive = sum(
            1
            for r in verdict_rows
            if str(r.get("run_at") or "") == newest_run and _gap_bucket(r) == "decisive"
        )
    meta = (
        f"<b>{sessions:,}</b> sessions &middot; "
        f"<b>{reflections if reflections is not None else missing}</b> reflections &middot; "
        f"<b>{len(rounds)}</b> retro rounds &middot; <b>{live}</b> live hypotheses &middot; "
        f"<b>{decisive}</b> decisive in the latest run"
    )

    hook_events = parse_hook_log(hook_log)
    breadth = len({str(e.get("hook") or "") for e in hook_events if e.get("hook")})
    control = (
        f"<b>{breadth}</b> unique hooks in the hook log (threshold <b>{hook_threshold}</b>) "
        f"&middot; <b>{len(hook_events)}</b> hook events recorded"
    )

    return {
        "PLANE-COUNTS-WORK": work,
        "PLANE-COUNTS-META": meta,
        "PLANE-COUNTS-CONTROL": control,
    }


# GUA-151 step 6: the decision log. Render-only — telemetry/actions.py already
# carries planes, `reverted`, and `effect_measured` (merged to main the same
# day); this region just reads the normalised records.

_PLANE_ORDER = ("work", "metacognition", "control")
_PLANE_LABEL = {
    "work": "1 &middot; work",
    "metacognition": "2 &middot; metacog",
    "control": "3 &middot; control",
}
_OUTCOME_PILL = {
    "acted": "acc",
    "accepted": "acc",
    "proposed": "pend",
    "deferred": "pend",
    "reverted": "rev",
    "declined": "dec",
    "failed": "rev",
    "rejected": "dec",
}


def _decision_target(rec: dict[str, Any]) -> str:
    """Compact human-readable target: repo#issue, repo:branch, or the raw str."""
    target = rec.get("target")
    if isinstance(target, dict):
        repo = str(target.get("repo") or "")
        if target.get("issue_num") is not None:
            return html.escape(f"{repo}#{target.get('issue_num')}")
        if target.get("branch"):
            return html.escape(f"{repo}:{target.get('branch')}")
        return html.escape(repo) or "&mdash;"
    return html.escape(str(target)) if target else "&mdash;"


def _effect_cell(rec: dict[str, Any]) -> str:
    effect = rec.get("effect_measured")
    if not effect:
        return '<span style="color:var(--text-3)">not re-read</span>'
    if isinstance(effect, dict):
        verdict = html.escape(str(effect.get("verdict") or ""))
        metric = html.escape(_truncate(str(effect.get("metric") or ""), 40))
        color = {
            "confirmed": "var(--good)",
            "trending": "var(--warn)",
            "failed": "var(--bad)",
        }.get(str(effect.get("verdict") or ""), "var(--text-2)")
        return (
            f'<span style="color:{color}">{verdict}{" &mdash; " + metric if metric else ""}</span>'
        )
    return html.escape(_truncate(str(effect), 60))


def render_decision_log_region(records: list[dict[str, Any]] | None) -> str:
    """DECISION-LOG region: one row per decision, grouped by plane."""
    if not records:
        return (
            '<div class="card"><div class="card-title">What the loops decided</div>'
            '<p class="card-note">No decisions in '
            "<code>.sounding/telemetry/actions.jsonl</code> yet.</p></div>"
        )

    # Effect write-backs share their origin's proposal_id; fold each onto the
    # newest decision row so the effect shows on the decision, not as a
    # duplicate line.
    effects: dict[str, dict[str, Any]] = {}
    decisions: list[dict[str, Any]] = []
    private = _private_repos()
    for rec in records:
        target = rec.get("target")
        if isinstance(target, dict) and target.get("repo") in private:
            continue
        pid = str(rec.get("proposal_id") or "")
        if rec.get("effect_measured") and pid:
            effects[pid] = rec
        else:
            decisions.append(rec)
    rows_html = ""
    plane_counts: Counter[str] = Counter()
    ordered = sorted(
        decisions,
        key=lambda r: (
            _PLANE_ORDER.index(str(r.get("plane")))
            if str(r.get("plane")) in _PLANE_ORDER
            else len(_PLANE_ORDER),
            str(r.get("ts") or ""),
        ),
    )
    for rec in ordered:
        plane = str(rec.get("plane") or "work")
        plane_counts[plane] += 1
        outcome = str(rec.get("outcome") or "unknown")
        pill = _OUTCOME_PILL.get(outcome, "pend")
        reason = _truncate(str(rec.get("reason") or ""), 90)
        pid = str(rec.get("proposal_id") or "")
        effect_rec = rec if rec.get("effect_measured") else effects.get(pid, rec)
        rows_html += (
            "<tr>"
            f"<td>{html.escape(str(rec.get('action') or ''))} &mdash; "
            f"{_decision_target(rec)}"
            f'<div style="font-size:11px;color:var(--text-3)">{html.escape(reason)}</div></td>'
            f"<td>{_PLANE_LABEL.get(plane, html.escape(plane))}</td>"
            f'<td><span class="pill {pill}">{html.escape(outcome)}</span></td>'
            f"<td>{_effect_cell(effect_rec)}</td>"
            "</tr>"
        )

    plane_note = " &middot; ".join(
        f"{_PLANE_LABEL[p]}: <b>{plane_counts[p]}</b>" for p in _PLANE_ORDER if plane_counts[p]
    )
    return (
        '<div class="card">'
        '<div class="card-title">What the loops decided &mdash; and what got measured</div>'
        f'<p class="card-note">One row per decision in '
        f"<code>actions.jsonl</code>, grouped by plane ({plane_note}). "
        f'"Effect measured" distinguishes a decision that was re-read from one that '
        f"was never looked at again.</p>"
        '<div class="overflow-x"><table class="dl">'
        "<thead><tr><th>Decision</th><th>Plane</th><th>Disposition</th>"
        "<th>Effect measured?</th></tr></thead>"
        f"<tbody>{rows_html}</tbody>"
        "</table></div>"
        f'<p style="font-size:11px;color:var(--text-3);margin-top:8px">Computed from '
        f"{len(decisions)} decision records ({len(effects)} effect write-backs folded in) "
        f"at render time.</p>"
        "</div>"
    )

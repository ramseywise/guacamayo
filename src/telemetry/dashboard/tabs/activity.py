"""The first screen, the stage table and the Retro tab's own numbers (#184 Phases 4 and 5).

Three regions, all computed from sources another part of the system already writes:

* OVERVIEW-ACTIVITY: activity by repo, the busiest repo, the most-used skill and agent, what
  needs attention, and one table of the background jobs.
* SKILL-STAGES: skill runs grouped by pipeline stage and family.
* RETRO-LOOP: retro rounds, proposals and their decisions, the judge's labels.

Stage dates and the attention list come from `loop-status.json` as written; nothing here
derives a stage date. A private repo's cost, pull requests and findings are withheld, and a
skill no public repo defines is counted and never named: the page is public.
"""

from __future__ import annotations

import html
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from telemetry.catalogue import (
    AGENT,
    NO_STAGE,
    OTHER,
    SKILL,
    SKILL_RUNS_SINCE,
    STAGES,
    Entry,
    Usage,
    agent_usage,
    discover,
    family_of,
    owners,
    primary_repo,
    skill_usage,
    stage_of,
)
from telemetry.dashboard.series import (
    _INSIGHTS_DEFAULT_WINDOW,
    INSIGHTS_WINDOWS,
    _work_sessions,
)
from telemetry.dashboard.sources import _retro_rounds
from telemetry.dashboard.style import _fmt_value
from telemetry.dashboard.tabs.context_health import _SKILL_ALIASES
from telemetry.factstore import read_all
from telemetry.gitstore import read_prs
from telemetry.portfolio import render_attention_strip
from telemetry.repos import Repo, load_repos, mentions_private, repo_labels

RECENT_DAYS = 30
MIN_RUNS = 10
_PRIVATE = '<td style="color:var(--text-3)">private</td>'
_FOOT = '<p style="font-size:11px;color:var(--text-3);margin-top:8px;font-style:italic">'


def _since(newest: str, days: int | None) -> str | None:
    if not days or not newest:
        return None
    return (date.fromisoformat(newest) - timedelta(days=days)).isoformat()


def _newest(rows: Iterable[dict[str, Any]]) -> str:
    return max((str(r.get("date") or "") for r in rows), default="")


def _public_names(entries: Iterable[Entry], kind: str) -> set[str]:
    return {
        name for name, defs in owners(entries, kind).items() if any(not d.private for d in defs)
    }


def _top(usage: dict[str, Usage], public: set[str]) -> tuple[str, Usage] | None:
    """The public name with the most runs; ties go to the name."""
    ranked = sorted(
        ((n, u) for n, u in usage.items() if n in public), key=lambda kv: (-kv[1].runs, kv[0])
    )
    return ranked[0] if ranked else None


# ---------------------------------------------------------------------------
# OVERVIEW-ACTIVITY
# ---------------------------------------------------------------------------


def _open_prs(store: Path) -> Counter[str]:
    return Counter(
        str(pr.get("repo"))
        for pr in read_prs(store)
        if str(pr.get("state") or "").upper() == "OPEN"
    )


def _attention_count(lines: list[str], repo: str) -> int:
    return sum(1 for line in lines if line.startswith(f"{repo}:") or f" {repo} " in f" {line} ")


def _activity_table(
    recent: list[dict[str, Any]],
    repos: tuple[Repo, ...],
    status: dict[str, Any] | None,
    prs: Counter[str],
) -> str:
    names = frozenset(repo.name for repo in repos)
    sessions: Counter[str] = Counter()
    cost: dict[str, float] = defaultdict(float)
    for row in recent:
        owner = primary_repo(row, names)
        sessions[owner] += 1
        cost[owner] += float(row.get("cost_units") or 0)
    portfolio = (status or {}).get("portfolio") or {}
    swept = {r["repo"]: r for r in portfolio.get("repos") or []}
    attention = (status or {}).get("attention") or []
    labels = repo_labels(repos)
    folded = False
    body = ""
    for repo in sorted(repos, key=lambda r: (-sessions[r.name], r.name)):
        sweep = swept.get(repo.name)
        if repo.visibility == "private":
            # Folded into Other so the Cost tab's total minus these rows does not give it.
            cost[OTHER] += cost[repo.name]
            folded = folded or sessions[repo.name] > 0
            cells = _PRIVATE * 3
            label = html.escape(labels[repo.name])
        else:
            if sweep is None:
                findings = "no sweep record"
            elif not sweep.get("reviewed"):
                findings = "not reviewed"
            else:
                findings = f"{sweep['open_findings']} open, {sweep['open_blockers']} blocking"
            cells = (
                f"<td>{_fmt_value(cost[repo.name], 'cost')}</td><td>{prs[repo.name]}</td>"
                f"<td>{findings}</td>"
            )
            label = html.escape(repo.name) + ("" if repo.cloned else " (not cloned)")
        waiting = _attention_count(attention, repo.name)
        body += (
            f"<tr><td>{label}</td><td>{sessions[repo.name]:,}</td>{cells}"
            f"<td>{waiting or ''}</td></tr>"
        )
    body += (
        f"<tr><td>Other (no registered repo)</td><td>{sessions[OTHER]:,}</td>"
        f"<td>{_fmt_value(cost[OTHER], 'cost')}</td><td>\u2014</td><td>\u2014</td><td></td></tr>"
    )
    return (
        '<div class="table-view"><table><thead><tr><th>Repo</th>'
        f"<th>Work sessions ({RECENT_DAYS}d)</th><th>Cost units ({RECENT_DAYS}d)</th>"
        "<th>Open PRs</th><th>Last sweep</th><th>Needs attention</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
        f"{_FOOT}Sessions and cost are counted under one repo per session. Last sweep "
        f"{html.escape(str(portfolio.get('last_sweep') or 'never'))}; its findings and the "
        "attention counts come from loop-status.json. Other is every session launched outside "
        "the repos in <code>repos.toml</code>."
        + (" Its cost includes the private repo sessions." if folded else "")
        + "</p>"
    )


def _headline(
    recent: list[dict[str, Any]],
    repos: tuple[Repo, ...],
    entries: tuple[Entry, ...],
    since: str | None,
    status: dict[str, Any] | None,
) -> str:
    names = frozenset(repo.name for repo in repos)
    counts = Counter(primary_repo(row, names) for row in recent)
    registered = sorted(((n, c) for n, c in counts.items() if n != OTHER), key=lambda kv: -kv[1])
    busiest = (
        f"<b>{html.escape(repo_labels(repos)[registered[0][0]])}</b> ({registered[0][1]:,} work sessions; "
        f"{counts[OTHER]:,} more ran outside any registered repo)"
        if registered
        else f"none ({counts[OTHER]:,} sessions ran outside any registered repo)"
    )
    skill = _top(skill_usage(recent, since, _SKILL_ALIASES), _public_names(entries, SKILL))
    agent = _top(agent_usage(recent, since), _public_names(entries, "agent"))

    def _named(top: tuple[str, Usage] | None, noun: str) -> str:
        if not top:
            return f"no {noun} from a public repo ran"
        return f"<code>{html.escape(top[0])}</code> ({top[1].runs:,} {noun}s)"

    lines = (status or {}).get("attention") or []
    private = {repo.name for repo in repos if repo.visibility == "private"}
    shown = [line for line in lines if not mentions_private(line, private)]
    if status is None:
        problem = "loop-status.json is missing, so nothing is known"
    elif not lines:
        problem = "nothing is waiting"
    elif shown:
        problem = f"{html.escape(shown[0])} ({len(lines)} items in all, listed below)"
    else:
        problem = f"{len(lines)} items, all on private repos"
    return (
        f'<p class="card-note">In the last {RECENT_DAYS} days: busiest repo {busiest}. '
        f"Most-used skill {_named(skill, 'run')}; most-used agent {_named(agent, 'spawn')}. "
        f"First on the attention list: {problem}.</p>"
    )


_SESSION_SKILLS = ("meta-wake", "meta-grow", "meta-dream")
_JOBS = (("insights", "spawn_insights"), ("feedback", "spawn_feedback"), ("retro", "spawn_retro"))


def _automation_block(
    status: dict[str, Any] | None,
    actions: list[dict[str, Any]],
    every_session: list[dict[str, Any]],
    today: str,
) -> str:
    """Scheduled jobs and the three session skills in one table: last run, last success,
    failures. A session skill records no outcome, and the table says so."""
    since = (date.fromisoformat(today) - timedelta(days=RECENT_DAYS)).isoformat()
    stages = (status or {}).get("stages") or {}
    body = ""
    capture = stages.get("capture") or {}
    body += (
        "<tr><td>Session capture (librarian sync)</td><td>scheduled</td>"
        f"<td>{html.escape(str(capture.get('last') or 'unknown')[:10])}</td>"
        "<td>same</td><td>not recorded</td><td></td></tr>"
    )
    for stage, action in _JOBS:
        record = stages.get(stage) or {}
        spawn = record.get("last_spawn") or {}
        ran = f"{str(spawn.get('ts', ''))[:10]} ({spawn.get('outcome')})" if spawn else ""
        done = record.get("last") or record.get("last_report_date") or "never"
        if not ran:
            # The stage has output but the scheduler has never started it: a person ran it.
            ran = "not yet by the scheduler" if done != "never" else "never"
        failed = sum(
            1
            for row in actions
            if row.get("action") == action
            and row.get("outcome") == "failed"
            and str(row.get("ts") or "")[:10] >= since
        )
        due = record.get("next_due") or "\u2014"
        if record.get("overdue"):
            due = f'<span style="color:var(--bad)">{html.escape(str(due))} (overdue)</span>'
        tone = ' style="color:var(--bad)"' if failed else ""
        body += (
            f"<tr><td>{stage.capitalize()}</td><td>scheduled</td><td>{html.escape(ran)}</td>"
            f"<td>{html.escape(str(done))}</td><td{tone}>{failed}</td><td>{due}</td></tr>"
        )
    used = skill_usage(every_session, None, _SKILL_ALIASES)
    recent = skill_usage(every_session, since, _SKILL_ALIASES)
    for name in _SESSION_SKILLS:
        last = used[name].last if name in used else "never"
        runs = recent[name].runs if name in recent else 0
        body += (
            f"<tr><td><code>/{name}</code></td><td>in a session</td>"
            f"<td>{html.escape(last)} ({runs} runs in {RECENT_DAYS}d)</td>"
            "<td>not recorded</td><td>not recorded</td><td></td></tr>"
        )
    return (
        '<div class="card"><div class="card-title">Background automation</div>'
        '<p class="card-note">What keeps this page and the loop current. The scheduled jobs '
        "run under launchd; wake, grow and dream run inside a session: wake reads this page, "
        "grow refreshes it, dream finalises it and is the only writer of identity files.</p>"
        '<div class="table-view"><table><thead><tr><th>Job</th><th>Runs</th><th>Last run</th>'
        f"<th>Last success</th><th>Failures ({RECENT_DAYS}d)</th><th>Next due</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
        f"{_FOOT}Last run is the scheduler's last attempt and its outcome (acted, declined or "
        "failed, from actions.jsonl); last success is the date of the stage's newest output. "
        "A session skill leaves no outcome record, so its success and failures are not "
        "known. Each stage in detail: Loop Health.</p></div>"
    )


def render_activity_region(
    store: Path,
    status: dict[str, Any] | None,
    actions: list[dict[str, Any]],
    today: str,
    repos: tuple[Repo, ...] | None = None,
    entries: tuple[Entry, ...] | None = None,
) -> str:
    """OVERVIEW-ACTIVITY: what happened, where, and what is waiting."""
    every_session = read_all(store)
    rows = _work_sessions(every_session)
    repos = repos if repos is not None else load_repos()
    entries = entries if entries is not None else discover(repos)
    since = _since(_newest(rows), RECENT_DAYS)
    recent = [r for r in rows if since is None or str(r.get("date") or "") >= since]
    return (
        '<div class="card"><div class="card-title">Activity by repo</div>'
        + _headline(recent, repos, entries, since, status)
        + _activity_table(recent, repos, status, _open_prs(store))
        + "</div>"
        + render_attention_strip(status)
        + _automation_block(status, actions, every_session, today)
    )


# ---------------------------------------------------------------------------
# SKILL-STAGES
# ---------------------------------------------------------------------------


def _stage_rows(
    rows: list[dict[str, Any]], entries: tuple[Entry, ...], since: str | None
) -> tuple[dict[tuple[str, str], dict[str, Any]], int]:
    """(stage, family) -> runs, cost, the sessions that ran one, and the names seen.

    Returns the groups and the number of runs left out because no public repo defines
    the skill."""
    declared = {
        name: next((d for d in defs if not d.private), None)
        for name, defs in owners(entries, SKILL).items()
    }
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    left_out = 0
    for row in rows:
        if since and str(row.get("date") or "") < since:
            continue
        usage = skill_usage([row], None, _SKILL_ALIASES)
        for name, used in usage.items():
            entry = declared.get(name)
            if entry is None:
                left_out += used.runs
                continue
            key = (entry.stage or stage_of(name), entry.family or family_of(name))
            group = groups.setdefault(key, {"runs": 0, "cost": 0.0, "sessions": {}, "names": set()})
            group["runs"] += used.runs
            group["cost"] += used.cost
            group["names"].add(name)
            group["sessions"][str(row.get("session_id") or id(row))] = row
    return groups, left_out


def _stage_table(rows: list[dict[str, Any]], entries: tuple[Entry, ...], since: str | None) -> str:
    groups, left_out = _stage_rows(rows, entries, since)
    if not groups:
        return '<p class="empty">No skill from a public repo ran in this window.</p>'
    order = {stage: n for n, stage in enumerate((*STAGES, NO_STAGE))}
    body = ""
    for (stage, family), group in sorted(
        groups.items(), key=lambda kv: (order.get(kv[0][0], len(order)), -kv[1]["runs"])
    ):
        sessions = list(group["sessions"].values())
        names = ", ".join(sorted(group["names"]))
        head = (
            f"<tr><td>{html.escape(stage)}</td><td>{html.escape(family)}</td>"
            f'<td style="color:var(--text-3);font-size:11px">{html.escape(names)}</td>'
            f"<td>{group['runs']:,}</td>"
        )
        if group["runs"] < MIN_RUNS:
            body += f'{head}<td colspan="4">not enough runs to compare</td></tr>'
            continue
        errors = sum(int(r.get("tool_error_count") or 0) for r in sessions)
        cost = _fmt_value(group["cost"], "cost") if group["cost"] else "not attributed"
        stops = sum(int(r.get("user_interruptions") or 0) for r in sessions)
        body += (
            f"{head}<td>{cost}</td><td>{len(sessions):,}</td>"
            f"<td>{errors / len(sessions):.1f}</td><td>{stops / len(sessions):.2f}</td></tr>"
        )
    note = (
        f"{_FOOT}{left_out:,} runs of skills no public registered repo defines are left out.</p>"
        if left_out
        else ""
    )
    return (
        '<div class="table-view"><table><thead><tr><th>Stage</th><th>Family</th>'
        "<th>Skills</th><th>Runs</th><th>Cost</th><th>Sessions</th>"
        "<th>Tool errors / session</th><th>Interruptions / session</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>{note}"
    )


def _agent_stage_table(
    rows: list[dict[str, Any]], entries: tuple[Entry, ...], since: str | None
) -> str:
    """Agent spawns by pipeline stage: one row per agent a public registered repo defines."""
    declared = {
        name: next((d for d in defs if not d.private), None)
        for name, defs in owners(entries, AGENT).items()
    }
    order = {stage: n for n, stage in enumerate((*STAGES, NO_STAGE))}
    shown, left_out = [], 0
    for name, used in agent_usage(rows, since).items():
        entry = declared.get(name)
        if entry is None:
            left_out += used.runs
            continue
        shown.append((entry.stage or stage_of(name), name, used))
    if not shown and not left_out:
        return '<p class="empty">No agent was started in this window.</p>'
    body = ""
    for stage, name, used in sorted(shown, key=lambda r: (order.get(r[0], len(order)), -r[2].runs)):
        cost = _fmt_value(used.cost, "cost") if used.cost else "not attributed"
        body += (
            f"<tr><td>{html.escape(stage)}</td><td><code>{html.escape(name)}</code></td>"
            f"<td>{used.runs:,}</td><td>{cost}</td><td>{html.escape(used.last)}</td></tr>"
        )
    note = (
        f"{_FOOT}{left_out:,} starts of agents no public registered repo defines "
        "(built-in agents among them) are left out.</p>"
        if left_out
        else ""
    )
    if not shown:
        return f'<p class="empty">No agent from a public repo was started in this window.</p>{note}'
    return (
        '<div class="table-view"><table><thead><tr><th>Stage</th><th>Agent</th>'
        "<th>Starts</th><th>Cost</th><th>Last start</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>{note}"
    )


def render_skill_stages_region(
    store: Path, entries: tuple[Entry, ...] | None = None, repos: tuple[Repo, ...] | None = None
) -> str:
    """SKILL-STAGES: skill runs by pipeline stage and family, one panel per window."""
    rows = _work_sessions(read_all(store))
    if not rows:
        return (
            '<div class="card"><div class="card-title">Skills by stage and family</div>'
            '<p class="card-note">No session data yet.</p></div>'
        )
    if entries is None:
        entries = discover(repos if repos is not None else load_repos())
    newest = _newest(rows)
    declared = sum(1 for e in entries if e.kind == SKILL and e.stage)
    buttons, panels = "", ""
    for key, label, days in INSIGHTS_WINDOWS:
        default = key == _INSIGHTS_DEFAULT_WINDOW
        buttons += (
            f'<button type="button" class="win-btn{" active" if default else ""}" '
            f'data-win="{key}">{label}</button>'
        )
        hidden = "" if default else ' style="display:none"'
        panels += (
            f'<div class="win-panel" data-win="{key}"{hidden}>'
            f"{_stage_table(rows, entries, _since(newest, days))}"
            '<div class="card-title" style="margin-top:14px">Agents by stage</div>'
            f"{_agent_stage_table(rows, entries, _since(newest, days))}</div>"
        )
    return (
        '<div class="card"><div class="card-title">Skills and agents by stage</div>'
        '<p class="card-note">Each skill run is placed in a pipeline stage and a family. '
        "A <code>stage:</code> or <code>family:</code> line in the skill's frontmatter wins "
        f"({declared} skills declare a stage); otherwise the stage comes from the name "
        "(<code>*-scope</code> and <code>*-research</code> are Scope; <code>*-plan</code>, "
        "<code>*-refine</code> and <code>proto-design</code> are Plan; <code>*-build</code>, "
        "<code>*-execute</code> and <code>proto-harden</code> are Build; <code>*-review</code> "
        "is Review) and the family is the name's prefix. "
        "Errors and interruptions are those of the sessions that ran a skill of the row, "
        "not of the skill alone, and a session that ran skills of two rows counts in both. "
        f"A row with fewer than {MIN_RUNS} runs shows its count only. Runs are every run "
        f"of a skill, typed or started by the model, from {SKILL_RUNS_SINCE}; before that "
        "date only typed slash commands were recorded, so earlier counts are low. Cost is "
        "the cost of the typed runs alone. Review findings are not recorded per skill run "
        "and have no column. An agent's stage comes from its file the same way; its cost "
        "is what its own transcripts record, which older ones do not attribute to an "
        "agent.</p>"
        f'<div class="win-toggle" role="group" aria-label="Time window">{buttons}</div>'
        f"{panels}</div>"
    )


# ---------------------------------------------------------------------------
# RETRO-LOOP
# ---------------------------------------------------------------------------


def _decisions(actions: list[dict[str, Any]]) -> dict[str, Counter[str]]:
    """Retro report -> outcome counts, taking the last decision recorded for each finding."""
    last: dict[tuple[str, str], str] = {}
    for row in actions:
        if row.get("action") != "retro_proposal":
            continue
        target = row.get("target") or {}
        last[(str(target.get("report")), str(target.get("finding")))] = str(row.get("outcome"))
    by_report: dict[str, Counter[str]] = {}
    for (report, _), outcome in last.items():
        by_report.setdefault(report, Counter())[outcome] += 1
    return by_report


def render_retro_loop_region(
    status: dict[str, Any] | None,
    actions: list[dict[str, Any]],
    ledger_log: Path | None,
) -> str:
    """RETRO-LOOP: the rounds applied, the proposals made and what was decided on them.

    Counts and dates only. The reports themselves stay in `.sounding/`, which is private.
    """
    rounds = sorted(((n, d) for n, d in _retro_rounds(ledger_log) if d), key=lambda r: r[1])
    retro = ((status or {}).get("stages") or {}).get("retro") or {}
    proposals = (status or {}).get("proposals") or {}
    if rounds:
        recent = ", ".join(f"R{n} {html.escape(d)}" for n, d in rounds[-5:])
        applied = f"{len(rounds)} dated rounds applied; the last five: {recent}."
    else:
        applied = "No dated retro round in the ledger log."
    if proposals.get("report"):
        waiting = (
            f"Newest report {html.escape(str(proposals['report']))}: "
            f"{proposals.get('findings', 0)} findings, {proposals.get('decided', 0)} decided, "
            f"{proposals.get('undecided', 0)} waiting for a decision."
        )
    else:
        waiting = "No unattended retro report on record."
    due = retro.get("next_due")
    next_line = f" Next unattended retro is due {html.escape(str(due))}." if due else ""

    body = ""
    for report, counts in sorted(_decisions(actions).items(), reverse=True)[:8]:
        body += (
            f"<tr><td>{html.escape(report)}</td><td>{sum(counts.values())}</td>"
            f"<td>{counts['accepted']}</td><td>{counts['rejected']}</td>"
            f"<td>{counts['deferred']}</td></tr>"
        )
    table = (
        '<div class="table-view"><table><thead><tr><th>Report</th><th>Findings decided</th>'
        "<th>Accepted</th><th>Rejected</th><th>Deferred</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
        if body
        else '<p class="empty">No decision on a retro proposal has been recorded.</p>'
    )
    labels = Counter(
        str((row.get("target") or {}).get("label"))
        for row in actions
        if row.get("action") == "judge_retro_proposal"
    )
    judged = (
        ", ".join(f"{count} {html.escape(label)}" for label, count in sorted(labels.items()))
        or "none yet"
    )
    graduated = sum(1 for row in actions if row.get("action") == "graduate_ledger_row")
    return (
        '<div class="card"><div class="card-title">Retro rounds and proposals</div>'
        f'<p class="card-note">{applied} {waiting}{next_line}</p>{table}'
        f"{_FOOT}Judge labels written so far: {judged}; they are advice and decide nothing. "
        f"Ledger rows moved to the archive unattended: {graduated}. A finding counts once, "
        "under its last recorded decision. Rounds come from tooling-ledger-log.md, proposals "
        "and decisions from loop-status.json and actions.jsonl; the reports are not published."
        "</p></div>"
    )

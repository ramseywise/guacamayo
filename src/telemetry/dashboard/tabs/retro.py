"""Retro tab: the retro funnel and verdict mix, and the embedded insights report that also feeds the Cost and Context tabs."""

from __future__ import annotations

import html
import re
from datetime import date as _date
from pathlib import Path
from typing import Any

import structlog

from telemetry.dashboard.charts import (
    _experiment_trend,
)
from telemetry.dashboard.sources import (
    Experiment,
)
from telemetry.dashboard.style import (
    _truncate,
)

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Insights embedding (GUA-137) — the Overview tab IS the daily insights report
# ---------------------------------------------------------------------------
#
# The report is a standalone document with its own <style>. Embedding it whole
# would let its rules (body{}, h2{}, .tag{}) rewrite the board around it, so the
# body is extracted and every one of its selectors is scoped under a wrapper
# class. Colours stay as the report authored them — it is a guest document with
# its own palette, not a region that should inherit the board's tokens.

_INSIGHTS_SCOPE = "insights-embed"


def _scope_css(css: str, scope: str) -> str:
    """Prefix every selector in `css` with `.scope`, mapping body/html to the wrapper.

    Skips at-rule preludes (@media, @keyframes) — their inner blocks are still
    walked, so a rule nested inside @media gets scoped like any other.
    """
    out: list[str] = []
    i = 0
    while i < len(css):
        brace = css.find("{", i)
        if brace == -1:
            break
        prelude = css[i:brace].strip()

        if prelude.startswith("@"):
            # Nested block (@media/@supports) — scope its interior, copy the prelude.
            if prelude.split()[0] in ("@media", "@supports"):
                close = _matching_brace(css, brace)
                out.append(f"{prelude}{{{_scope_css(css[brace + 1 : close], scope)}}}")
                i = close + 1
                continue
            close = _matching_brace(css, brace)
            out.append(css[i : close + 1])
            i = close + 1
            continue

        close = _matching_brace(css, brace)
        body = css[brace + 1 : close]
        selectors = []
        for sel in prelude.split(","):
            sel = sel.strip()
            if not sel:
                continue
            if sel in ("body", "html", ":root", "html body"):
                selectors.append(f".{scope}")
            else:
                selectors.append(f".{scope} {sel}")
        if selectors:
            out.append(f"{','.join(selectors)}{{{body}}}")
        i = close + 1
    return "".join(out)


def _matching_brace(text: str, open_idx: int) -> int:
    """Index of the `}` matching the `{` at `open_idx`; len(text) if unbalanced."""
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text)


# Which report sections belong to which board tab. The report is one document;
# the board splits it so a reader looking at cost sees cost charts, not a wall.
# Sections not listed stay on the Overview — the default is "leave it where the
# report put it", so a new section added upstream never silently disappears.
INSIGHTS_TAB_SECTIONS: dict[str, tuple[str, ...]] = {
    "cost": ("section-economics",),
    "context": ("section-ce", "section-pe"),
}

# Report sections the board drops outright. Unlike INSIGHTS_TAB_SECTIONS these
# are not re-homed — they are read on the report itself, not the board.
#   section-work  — the projects roster; portfolio.md and the Overview own that.
#   section-usage — the how-you-use-Claude-Code profile; Context Health owns the
#                   same signals as metrics rather than prose.
# The Retro tab keeps only the narrative four: wins, features, patterns, horizon.
INSIGHTS_DROPPED_SECTIONS: tuple[str, ...] = ("section-work", "section-usage")


def _split_report_sections(inner: str) -> tuple[str, dict[str, str]]:
    """Split report HTML into (overview_remainder, {tab: sections_html}).

    Sections are lifted whole, in document order, so each keeps its own header
    and intro text rather than arriving as orphaned charts.
    """
    taken: dict[str, list[str]] = {}
    for tab, section_ids in INSIGHTS_TAB_SECTIONS.items():
        for sid in section_ids:
            m = re.search(rf'<section id="{re.escape(sid)}">.*?</section>', inner, re.DOTALL)
            if not m:
                log.warning("insights.section_missing", section=sid, tab=tab)
                continue
            taken.setdefault(tab, []).append(m.group(0))
            inner = inner.replace(m.group(0), "", 1)
    for sid in INSIGHTS_DROPPED_SECTIONS:
        m = re.search(rf'<section id="{re.escape(sid)}">.*?</section>', inner, re.DOTALL)
        if not m:
            log.warning("insights.section_missing", section=sid, tab="(dropped)")
            continue
        inner = inner.replace(m.group(0), "", 1)
    return inner, {tab: "".join(parts) for tab, parts in taken.items()}


def _drop_div_block(inner: str, class_name: str) -> str:
    """Remove `<div class="{class_name}">…</div>` including nested divs.

    A non-greedy regex stops at the first `</div>`, which for these blocks is an
    inner one — so match the opening tag, then walk to its true partner.
    """
    open_re = re.compile(rf'<div class="{re.escape(class_name)}"[^>]*>')
    while True:
        m = open_re.search(inner)
        if not m:
            return inner
        depth, pos = 1, m.end()
        tag = re.compile(r"<div\b[^>]*>|</div>")
        while depth:
            t = tag.search(inner, pos)
            if not t:  # unbalanced source — leave it rather than truncate
                log.warning("insights.unbalanced_block", block=class_name)
                return inner
            depth += 1 if t.group(0) != "</div>" else -1
            pos = t.end()
        inner = inner[: m.start()] + inner[pos:]


def _strip_report_chrome(inner: str) -> str:
    """Drop the report's standalone framing: header, KPI cards, glance box,
    pull-quote and footer.

    The board supplies its own header and nav, and the KPI numbers live on Cost
    & Efficiency and Context Health. What remains is the narrative sections.
    """
    for pattern in (r"<header[^>]*>.*?</header>", r"<footer[^>]*>.*?</footer>"):
        inner = re.sub(pattern, "", inner, flags=re.DOTALL)
    for block in ("stat-cards", "glance-box", "quote-box"):
        inner = _drop_div_block(inner, block)
    # stat-cards + glance-box share one .container, quote-box has its own; drop
    # any wrapper left holding nothing but whitespace.
    inner = re.sub(r'<div class="container">\s*</div>', "", inner)
    return inner


def render_insights_region(report_path: Path | None, *, today: str | None = None) -> str:
    """Embed the newest insights report as the Overview's content.

    Renders the report's own charts rather than restating its numbers: the
    report is already the daily read, and a second rendering of the same data
    would be one more thing to keep in sync.
    """
    if report_path is None or not report_path.exists():
        # /meta-insights writes its report under .sounding/, which is never published, so
        # an absent report is the normal state of the page. A card telling the reader to
        # run the skill would never clear (docs/architecture/ownership.md).
        return ""

    raw = report_path.read_text(encoding="utf-8")

    generated = ""
    m = re.search(r"insights-report-(\d{4}-\d{2}-\d{2})", str(report_path.resolve()))
    if m:
        generated = m.group(1)

    age_note = ""
    if generated and today:
        days = (_date.fromisoformat(today) - _date.fromisoformat(generated)).days
        if days > 1:
            tone = "saturated" if days > 7 else "note"
            age_note = (
                f'<p class="{tone}">Report generated {html.escape(generated)} — '
                f"{days} days old. Run <code>/meta-insights</code> to refresh.</p>"
            )

    styles = "".join(
        _scope_css(m.group(1), _INSIGHTS_SCOPE)
        for m in re.finditer(r"<style[^>]*>(.*?)</style>", raw, re.DOTALL)
    )

    body_m = re.search(r"<body[^>]*>(.*)</body>", raw, re.DOTALL)
    inner = body_m.group(1) if body_m else raw
    # The report's own <script> is dropped: its charts are pure CSS, and an
    # embedded script would run against the board's DOM, not its own.
    inner = re.sub(r"<script[^>]*>.*?</script>", "", inner, flags=re.DOTALL)

    overview_inner, _by_tab = _split_report_sections(inner)
    overview_inner = _strip_report_chrome(overview_inner)

    return (
        f"<style>{styles}</style>"
        f'<div class="card">'
        f'<div class="card-title">Daily insights</div>'
        f'<p class="card-note">The <code>/meta-insights</code> report, rendered inline. '
        f"Token economics moved to Cost &amp; Efficiency; context-engineering and "
        f"prompt-engineering health moved to Context Health. "
        f"Source: <code>{html.escape(report_path.name)}</code>.</p>"
        f"{age_note}"
        f"</div>"
        f'<div class="{_INSIGHTS_SCOPE}">{overview_inner}</div>'
    )


def render_insights_tab_region(
    report_path: Path | None, tab: str, *, today: str | None = None
) -> str:
    """The slice of the insights report belonging to `tab`.

    Styles are emitted with each slice: the tabs are independent marker regions
    and a reader may land on any of them, so each must carry the CSS its own
    charts need rather than depending on the Overview having rendered first.
    """
    if report_path is None or not report_path.exists():
        return (
            f'<p class="empty">No insights report — run <code>/meta-insights</code> '
            f"for {html.escape(tab)} charts.</p>"
        )

    raw = report_path.read_text(encoding="utf-8")
    styles = "".join(
        _scope_css(m.group(1), _INSIGHTS_SCOPE)
        for m in re.finditer(r"<style[^>]*>(.*?)</style>", raw, re.DOTALL)
    )
    body_m = re.search(r"<body[^>]*>(.*)</body>", raw, re.DOTALL)
    inner = body_m.group(1) if body_m else raw
    inner = re.sub(r"<script[^>]*>.*?</script>", "", inner, flags=re.DOTALL)

    _overview, by_tab = _split_report_sections(inner)
    section_html = by_tab.get(tab, "")
    if not section_html:
        return f'<p class="empty">The insights report carries no {html.escape(tab)} section.</p>'

    return f'<style>{styles}</style><div class="{_INSIGHTS_SCOPE}">{section_html}</div>'


# ---------------------------------------------------------------------------
# Retro (GUA-137) — does the improvement loop actually close?
# ---------------------------------------------------------------------------
#
# The three table-only tabs (code review, experiments, workflow loop) answered
# separate questions that are really one question: findings arrive, become
# hypotheses, get scored, and a few graduate. Rendered as tables that chain is
# invisible — 59 experiments with 44 still open reads the same as 59 shipped.
# The funnel makes the drop-off the headline and keeps the tables as detail.


def _retro_funnel(
    findings: list[dict[str, Any]] | None,
    experiments: list[Experiment] | None,
    verdict_rows: list[dict[str, Any]] | None,
) -> str:
    """Stage bars for findings → hypotheses → scored → resolved.

    Each bar is scaled to the widest stage, so the shape *is* the attrition.
    A stage with no data renders at zero width with its count stated, never
    omitted — a missing bar would read as a narrower funnel than reality.
    """
    n_findings = len(findings or [])
    exps = experiments or []
    n_hypotheses = len(exps)
    # Scored-but-unknown experiments would make a later stage wider than an
    # earlier one, which a funnel cannot mean. Count only scored rows that
    # correspond to a known hypothesis, and report the orphans separately.
    known = {e.name for e in exps}
    scored_all = {str(r.get("experiment")) for r in (verdict_rows or [])}
    scored = scored_all & known
    orphan_scored = scored_all - known
    n_scored = len(scored)
    resolved = sum(
        1
        for e in exps
        if any(k in e.status.lower() for k in ("verified", "confirmed", "failed", "graduated"))
    )

    stages = [
        ("findings", n_findings, "review findings logged", "var(--s2)"),
        ("hypotheses", n_hypotheses, "ledger rows under test", "var(--s4)"),
        ("scored", n_scored, "experiments with a verdict", "var(--s1)"),
        ("resolved", resolved, "verified, confirmed or failed", "var(--s3)"),
    ]
    peak = max((n for _, n, _, _ in stages), default=0) or 1

    bars = "".join(
        f'<div class="fn-row">'
        f'<div class="fn-head"><span class="fn-name">{html.escape(name)}</span>'
        f'<span class="fn-n">{n:,}</span></div>'
        f'<div class="fn-track"><div class="fn-fill" style="width:{n / peak * 100:.1f}%;'
        f'background:{color}"></div></div>'
        f'<div class="fn-note">{html.escape(note)}</div></div>'
        for name, n, note, color in stages
    )

    # The interesting number is what does NOT make it through.
    open_pct = (n_hypotheses - resolved) / n_hypotheses * 100 if n_hypotheses else 0.0
    verdict = (
        f'<p class="fn-verdict">{n_hypotheses - resolved} of {n_hypotheses} hypotheses '
        f"({open_pct:.0f}%) are still open. A hypothesis that never resolves is not "
        f"evidence of anything — it is a question the loop stopped asking.</p>"
        if n_hypotheses
        else ""
    )
    orphans = (
        f'<p class="fn-orphan">&#9888; {len(orphan_scored)} scored experiment(s) match no '
        f"ledger row — verdicts accumulated against hypotheses that were renamed or "
        f"removed. They are excluded from the funnel above.</p>"
        if orphan_scored
        else ""
    )
    return f'<div class="funnel">{bars}</div>{verdict}{orphans}'


def _verdict_mix(verdict_rows: list[dict[str, Any]] | None) -> str:
    """Latest verdict per experiment, as a proportional bar.

    Latest-per-experiment, not every row: an experiment scored 25 times would
    otherwise outvote one scored twice, and the question is where experiments
    stand now, not how many times the scorer ran.
    """
    if not verdict_rows:
        return '<p class="empty">No scored verdicts yet.</p>'

    latest: dict[str, dict[str, Any]] = {}
    for row in verdict_rows:
        name = str(row.get("experiment"))
        prev = latest.get(name)
        if prev is None or str(row.get("run_at") or "") >= str(prev.get("run_at") or ""):
            latest[name] = row

    counts: dict[str, int] = {}
    for row in latest.values():
        counts[str(row.get("verdict"))] = counts.get(str(row.get("verdict")), 0) + 1

    tone = {
        "confirmed": "var(--good)",
        "trending": "var(--s1)",
        "inconclusive": "var(--text-3)",
        "failed": "var(--bad)",
    }
    total = sum(counts.values()) or 1
    order = sorted(counts.items(), key=lambda kv: -kv[1])

    segs = "".join(
        f'<div class="mix-seg" style="width:{n / total * 100:.1f}%;'
        f'background:{tone.get(v, "var(--s4)")}" '
        f'title="{html.escape(v)}: {n} of {total}"></div>'
        for v, n in order
    )
    legend = "".join(
        f'<span class="mix-key"><i style="background:{tone.get(v, "var(--s4)")}"></i>'
        f"{html.escape(v)} <b>{n}</b></span>"
        for v, n in order
    )
    return (
        f'<div class="mix-bar">{segs}</div><div class="mix-legend">{legend}</div>'
        f'<p class="card-note">Latest verdict per experiment ({total} scored).</p>'
    )


def render_retro_region(
    *,
    findings: list[dict[str, Any]] | None = None,
    experiments: list[Experiment] | None = None,
    verdict_rows: list[dict[str, Any]] | None = None,
    store: Path | None = None,
) -> str:
    """The retro tab: the improvement loop as a funnel, then per-experiment trends."""
    funnel = _retro_funnel(findings, experiments, verdict_rows)
    mix = _verdict_mix(verdict_rows)

    trend_rows = ""
    if experiments:
        scored = {str(r.get("experiment")) for r in (verdict_rows or [])}
        interesting = [e for e in experiments if e.name in scored][:12]
        if interesting:
            trend_rows = "".join(
                f"<tr><td>{html.escape(_truncate(e.name, 70))}</td>"
                f"<td>{html.escape(_truncate(e.status, 60))}</td>"
                f'<td class="trend-cell">{_experiment_trend(e, store)}</td></tr>'
                for e in interesting
            )

    trends = (
        f'<div class="overflow-x"><table class="repo-table">'
        f"<thead><tr><th>Experiment</th><th>Status</th><th>7-day trend</th></tr></thead>"
        f"<tbody>{trend_rows}</tbody></table></div>"
        if trend_rows
        else '<p class="empty">No scored experiments to trend yet.</p>'
    )

    return (
        '<div class="card">\n'
        '      <div class="card-title">Does the loop close?</div>\n'
        '      <p class="card-note">Findings become hypotheses, hypotheses get scored, '
        "a few resolve. The width of each stage is its share of the widest one.</p>\n"
        f"      {funnel}\n"
        "    </div>\n"
        '    <div class="card">\n'
        '      <div class="card-title">Where experiments stand</div>\n'
        f"      {mix}\n"
        "    </div>\n"
        '    <div class="card">\n'
        '      <div class="card-title">Scored experiments — 7-day trend</div>\n'
        '      <p class="card-note">Experiments whose ledger metric has session-data backing. '
        "A blank trend means the metric is a meta-signal nothing can chart.</p>\n"
        f"      {trends}\n"
        "    </div>"
    )

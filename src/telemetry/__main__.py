"""CLI entry point for the guacamayo telemetry pipeline.

Usage:
    uv run telemetry --facts               # Refresh the fact table + inject dashboard regions
    uv run telemetry --consistency         # Emit the board-consistency report /wake renders
    uv run telemetry --board               # Emit the board state snapshot /wake reads

Ported from ramseywise/librarian tools/cartographer/__main__.py:147-458 (`_run_facts`)
@ aa3166e (GUA-93), minus the derive-notes step (stays librarian) and the
--cron/--migrate/--compare/--enrich routes. Path defaults are repo-relative.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from telemetry.signals import SignalSources

from telemetry.board_cli import _run_board, _run_consistency
from telemetry.errors import EmptyInputError
from telemetry.log_config import configure_logging
from telemetry.repos import load_owner, load_repos, publishable


def _assert_store_fresh(store: Path, days: int = 30) -> None:
    """Abort before rendering if the store has no sessions in the last `days` days.

    A decoy store (wrong path, stale copy) renders a silently empty dashboard that is
    byte-for-byte a healthy-looking run (R12 F4; the `data/sessions.db.bak` decoy).
    Same fail-loud rationale as EmptyInputError: exit non-zero rather than render
    from data that cannot be current.
    """
    import sqlite3

    with sqlite3.connect(store) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE date > date('now', ?)",
            (f"-{days} days",),
        ).fetchone()[0]
    if count == 0:
        exc = EmptyInputError(
            f"store at {store} has no sessions in the last {days} days — "
            "likely a decoy or wrong path; refusing to render"
        )
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


def _run_sweep() -> None:
    from telemetry.sweep import main as sweep_main

    sweep_main()


def _run_parity() -> None:
    from telemetry.parity import parity_main

    parity_main()


def _run_review_units() -> None:
    from telemetry.parity import units_main

    units_main()


def _run_shapes() -> None:
    """Check the transcripts on disk for names that are new or gone (#212)."""
    from telemetry import shapes

    raise SystemExit(shapes.main(sys.argv[1:]))


def _commands() -> dict[str, tuple[Callable[[], None], bool]]:
    """Flag -> (handler, whether the flag is removed from argv before the handler parses it).

    Checked in this order; the first flag present wins.
    """
    return {
        "--facts": (_run_facts, True),
        "--consistency": (_run_consistency, True),
        "--board": (_run_board, True),
        "--list-repos": (_list_repos, False),
        "--repo-owner": (_repo_owner, False),
        "--judge-proposals": (_run_judge_proposals, True),
        "--loop-status": (_run_loop_status, True),
        "--loop-evidence": (_run_loop_evidence, True),
        "--signal-docs": (_run_signal_docs, True),
        "--graduate": (_run_graduate, True),
        "--recheck": (_run_recheck, True),
        "--sweep": (_run_sweep, True),
        "--parity": (_run_parity, True),
        "--review-units": (_run_review_units, True),
        "--issue-ready": (_run_issue_ready, True),
        "--issue-status": (_run_issue_status, True),
        "--issue-cost": (_run_issue_cost, True),
        "--check-grades": (_run_check_grades, True),
        "--shapes": (_run_shapes, True),
    }


def main() -> None:
    """Route to the appropriate telemetry subcommand."""
    configure_logging()
    for flag, (handler, strip) in _commands().items():
        if flag in sys.argv:
            if strip:
                sys.argv.remove(flag)
            handler()
            return
    print(
        "usage: telemetry [--facts | --consistency | --board | --sweep | --list-repos"
        " | --repo-owner | --loop-status | --graduate | --recheck | --loop-evidence"
        " | --signal-docs | --judge-proposals | --parity | --review-units"
        " | --issue-ready | --issue-status | --issue-cost | --check-grades | --shapes] [options]",
        file=sys.stderr,
    )
    raise SystemExit(2)


def _run_loop_status() -> None:
    """Write `.sounding/telemetry/loop-status.json`: each loop stage's last run, next
    due date and undecided proposals. Cheap and offline, so the board job runs it on
    every tick."""
    import argparse

    from telemetry import loop_status

    repo_root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description="Write the metacognition-loop status file")
    p.add_argument("--sounding-root", default=str(repo_root / ".sounding"))
    p.add_argument(
        "--store",
        default=str(Path("~/workspace/librarian/data/sessions.db").expanduser()),
        help="Session fact store, read for its mtime only (default: librarian's, per D1)",
    )
    args = p.parse_args()
    path = loop_status.write(Path(args.sounding_root).expanduser(), Path(args.store).expanduser())
    status = json.loads(path.read_text(encoding="utf-8"))
    overdue = [name for name, stage in status["stages"].items() if stage.get("overdue")]
    print(
        f"Loop status -> {path} "
        f"(undecided proposals: {status['proposals']['undecided']}, "
        f"overdue: {', '.join(overdue) or 'none'})"
    )


def _run_judge_proposals() -> None:
    """Label each finding of the newest unattended retro report: is it backed by its
    evidence? (`telemetry/retro_judge.py`.) Labels only; it decides and applies nothing."""
    import argparse

    from telemetry import judge, retro_judge

    sounding = Path(__file__).resolve().parents[2] / ".sounding"
    p = argparse.ArgumentParser(description="Judge the newest retro report's proposals")
    p.add_argument("--sounding-root", default=str(sounding))
    p.add_argument("--dry-run", action="store_true", help="Ask the judge, log nothing")
    p.add_argument(
        "--replay",
        action="store_true",
        help="Judge the findings a person already decided, in every report, to measure agreement",
    )
    args = p.parse_args()

    root = Path(args.sounding_root).expanduser()
    run = retro_judge.replay if args.replay else retro_judge.judge_report
    try:
        judgements = run(
            root, root / "telemetry" / "actions.jsonl", judge.default_judge(), dry_run=args.dry_run
        )
    except judge.JudgeError as exc:
        print(f"Judge: failed: {exc}")
        raise SystemExit(1) from None
    gated = sum(1 for j in judgements if j.gate)
    print(
        f"Judge: labelled {len(judgements)} retro proposals, "
        f"{gated} stopped by the anchor gate before the judge"
    )
    for j in judgements:
        print(f"  {j.finding}: {j.label} ({j.reason})")


def _run_graduate() -> None:
    """Move every active ledger row whose verdict has held to the ledger log.

    The one unattended change the loop makes (see `telemetry/graduation.py`). It reads
    the verdicts `--facts` stored and scores nothing itself.
    """
    import argparse
    from datetime import datetime

    from telemetry import graduation
    from telemetry.factstore import read_verdicts

    sounding = Path(__file__).resolve().parents[2] / ".sounding"
    p = argparse.ArgumentParser(description="Graduate ledger rows whose verdict has held")
    p.add_argument("--ledger", default=str(sounding / "tooling-ledger.md"))
    p.add_argument("--ledger-log", default=str(sounding / "tooling-ledger-log.md"))
    p.add_argument("--actions-log", default=str(sounding / "telemetry" / "actions.jsonl"))
    p.add_argument(
        "--store",
        default=str(Path("~/workspace/librarian/data/sessions.db").expanduser()),
        help="Fact store holding experiment_verdicts (default: librarian's, per D1)",
    )
    p.add_argument("--dry-run", action="store_true", help="Report the decisions, move nothing")
    p.add_argument("--workspace", default="~/workspace")
    p.add_argument(
        "--evidence",
        default=str(sounding / "telemetry" / "graduation-evidence.json"),
        help="Where the before, after and comparison readings of a graduated row are kept",
    )
    args = p.parse_args()

    store = Path(args.store).expanduser()
    if not store.exists():
        print(f"Graduation: skipped — fact store not found at {store}")
        return
    today = datetime.now().astimezone().date()
    sources = _build_signal_sources(
        store,
        Path(args.workspace).expanduser(),
        Path(args.actions_log).expanduser().parent / ".hook-log.jsonl",
        Path(args.actions_log).expanduser().parent / ".hook-pass-log.jsonl",
        Path(args.actions_log).expanduser(),
    )
    decisions = graduation.graduate(
        Path(args.ledger).expanduser(),
        Path(args.ledger_log).expanduser(),
        Path(args.actions_log).expanduser(),
        read_verdicts(store),
        today=today,
        sources=sources,
        dry_run=args.dry_run,
    )
    moved = [d for d in decisions if d.graduate]
    verb = "would graduate" if args.dry_run else "graduated"
    print(f"Graduation: {verb} {len(moved)} of {len(decisions)} active rows")
    for d in decisions:
        mark = verb if d.graduate else "kept"
        print(f"  {mark}: {d.row.date} {d.row.metric[:70]} — {d.reason}")
    if moved and not args.dry_run:
        _record_graduation_evidence(args, store, moved, today)


def _record_graduation_evidence(args: Any, store: Path, moved: list[Any], today: Any) -> None:
    """Store the before, after and comparison readings of each row that just graduated (#194).

    The rows have already moved. A row whose evidence cannot be written is reported and
    the command exits 1, so the scheduler logs it; the table then counts that row as
    graduated without evidence.
    """
    from telemetry import loop_evidence

    telemetry_dir = Path(args.actions_log).expanduser().parent
    sources = _build_signal_sources(
        store,
        Path(args.workspace).expanduser(),
        telemetry_dir / ".hook-log.jsonl",
        telemetry_dir / ".hook-pass-log.jsonl",
        Path(args.actions_log).expanduser(),
    )
    evidence_path = Path(args.evidence).expanduser()
    failed = 0
    for d in moved:
        try:
            loop_evidence.record(
                evidence_path, loop_evidence.collect(d.row, d.verdict, sources, today)
            )
        except (OSError, ValueError) as exc:
            failed += 1
            print(f"  evidence not recorded: {d.row.date} {d.row.metric[:70]} — {exc}")
    print(f"Graduation: evidence recorded for {len(moved) - failed} rows -> {evidence_path}")
    if failed:
        raise SystemExit(1)


def _run_loop_evidence() -> None:
    """Write `docs/loop-evidence.md` from the graduation evidence record (#194).

    `--preview` prints, for each active row, the readings that would be recorded if it
    graduated today, and writes nothing.
    """
    import argparse
    from datetime import datetime

    from telemetry import graduation, loop_evidence

    sounding = Path(__file__).resolve().parents[2] / ".sounding"
    p = argparse.ArgumentParser(description="Publish the evidence table for graduated rows")
    p.add_argument("--evidence", default=str(sounding / "telemetry" / "graduation-evidence.json"))
    p.add_argument("--actions-log", default=str(sounding / "telemetry" / "actions.jsonl"))
    p.add_argument("--out", default=str(loop_evidence.DOC_PATH))
    p.add_argument(
        "--preview", action="store_true", help="Show active rows' readings; write nothing"
    )
    p.add_argument("--ledger", default=str(sounding / "tooling-ledger.md"))
    p.add_argument(
        "--store", default=str(Path("~/workspace/librarian/data/sessions.db").expanduser())
    )
    p.add_argument("--workspace", default="~/workspace")
    args = p.parse_args()

    today = datetime.now().astimezone().date()
    private = {r.name for r in load_repos() if r.visibility == "private"}
    actions_log = Path(args.actions_log).expanduser()
    if args.preview:
        telemetry_dir = actions_log.parent
        sources = _build_signal_sources(
            Path(args.store).expanduser(),
            Path(args.workspace).expanduser(),
            telemetry_dir / ".hook-log.jsonl",
            telemetry_dir / ".hook-pass-log.jsonl",
            actions_log,
        )
        ledger = Path(args.ledger).expanduser()
        rows = [
            loop_evidence.collect(row, "active, not graduated", sources, today)
            for row in graduation.active_rows(ledger.read_text(encoding="utf-8"))
        ]
        print(loop_evidence.render_table(rows, private, today=today, preview=True))
        return

    rows = loop_evidence.load(Path(args.evidence).expanduser())
    unrecorded = loop_evidence.graduated_without_evidence(rows, _read_jsonl(actions_log))
    out = Path(args.out).expanduser()
    out.write_text(
        loop_evidence.render_table(rows, private, today=today, unrecorded=unrecorded),
        encoding="utf-8",
    )
    print(f"Loop evidence: {len(rows)} graduated rows -> {out}")


def _run_signal_docs() -> None:
    """Write `docs/signals.md` from the signal registry; `--check` compares instead (#195)."""
    from telemetry import signal_docs

    raise SystemExit(signal_docs.main(sys.argv[1:]))


def _run_issue_cost() -> None:
    """Print cost, time open and rework per closed issue, and review findings per PR (#207)."""
    import argparse

    from telemetry import issue_cost
    from telemetry.repos import repo_labels

    telemetry_dir = Path(__file__).resolve().parents[2] / ".sounding" / "telemetry"
    p = argparse.ArgumentParser(description="Join sessions, PRs, issues and review findings")
    p.add_argument(
        "--store", default=str(Path("~/workspace/librarian/data/sessions.db").expanduser())
    )
    args = p.parse_args()
    sources = _build_signal_sources(
        Path(args.store).expanduser(),
        Path("~/workspace").expanduser(),
        telemetry_dir / ".hook-log.jsonl",
        telemetry_dir / ".hook-pass-log.jsonl",
    )
    print(issue_cost.render(sources, repo_labels(load_repos())))


def _run_check_grades() -> None:
    """Print, per repo, how sessions that changed files ended: checked or not (#212)."""
    import argparse

    from telemetry import check_grade
    from telemetry.repos import repo_labels

    telemetry_dir = Path(__file__).resolve().parents[2] / ".sounding" / "telemetry"
    p = argparse.ArgumentParser(description="Check grades per repo, worst first")
    p.add_argument(
        "--store", default=str(Path("~/workspace/librarian/data/sessions.db").expanduser())
    )
    p.add_argument("--days", type=int, default=28, help="Sessions from the last N days")
    args = p.parse_args()
    sources = _build_signal_sources(
        Path(args.store).expanduser(),
        Path("~/workspace").expanduser(),
        telemetry_dir / ".hook-log.jsonl",
        telemetry_dir / ".hook-pass-log.jsonl",
    )
    from datetime import datetime, timedelta

    from telemetry.issue_cost import UNLISTED

    today = datetime.now().astimezone().date()
    start = (today - timedelta(days=args.days)).isoformat()
    labels = {name.lower(): label for name, label in repo_labels(load_repos()).items()}
    print(check_grade.render(sources.since(start), lambda repo: labels.get(repo, UNLISTED)))


def _run_issue_ready() -> None:
    """Say whether an issue is ready to start, and why not (#208). No model call."""
    from telemetry import readiness

    raise SystemExit(readiness.main(sys.argv[1:]))


def _run_issue_status() -> None:
    """Move one issue to a workflow status: its label and its board column together."""
    from telemetry import issue_status

    raise SystemExit(issue_status.main(sys.argv[1:]))


def _run_recheck() -> None:
    """Score the archive's `verified` rows again on today's data and print the result.

    Report only (#180): the archive is append-only, and a row that no longer holds is
    for `/meta-retro` to reopen, with this output as its evidence.
    """
    import argparse
    from collections import Counter

    from telemetry import graduation

    sounding = Path(__file__).resolve().parents[2] / ".sounding"
    p = argparse.ArgumentParser(description="Re-score archived verified ledger rows")
    p.add_argument("--ledger-log", default=str(sounding / "tooling-ledger-log.md"))
    p.add_argument(
        "--store", default=str(Path("~/workspace/librarian/data/sessions.db").expanduser())
    )
    p.add_argument("--workspace", default="~/workspace")
    p.add_argument(
        "--record",
        action="store_true",
        help="Store the 4- and 8-week rechecks of graduated rows that are due; print only those",
    )
    p.add_argument("--evidence", default=str(sounding / "telemetry" / "graduation-evidence.json"))
    args = p.parse_args()

    log_path = Path(args.ledger_log).expanduser()
    store = Path(args.store).expanduser()
    telemetry_dir = sounding / "telemetry"
    if args.record:
        _record_due_rechecks(Path(args.evidence).expanduser(), store, args.workspace, telemetry_dir)
        return
    if not log_path.exists() or not store.exists():
        print(f"Recheck: skipped — need both {log_path} and {store}")
        return
    sources = _build_signal_sources(
        store,
        Path(args.workspace).expanduser(),
        telemetry_dir / ".hook-log.jsonl",
        telemetry_dir / ".hook-pass-log.jsonl",
        telemetry_dir / "actions.jsonl",
    )
    rows = graduation.recheck_verified(log_path.read_text(encoding="utf-8"), sources)
    tally = Counter(r.verdict or "cannot be re-scored" for r in rows)
    summary = ", ".join(f"{n} {word}" for word, n in tally.most_common())
    print(f"Recheck: {len(rows)} archived verified rows — {summary or 'none'}")
    for r in rows:
        print(
            f"  {r.verdict or 'not scored'}: {r.date} {r.metric[:70] or r.change[:70]} — {r.evidence}"
        )


def _record_due_rechecks(evidence: Path, store: Path, workspace: str, telemetry_dir: Path) -> None:
    """Score and store the rechecks that are due, 4 and 8 weeks after each graduation (#194).

    The sources are read only when a recheck is due, so the daily run costs nothing on
    the other days.
    """
    from datetime import datetime

    from telemetry import loop_evidence

    today = datetime.now().astimezone().date()
    rows = loop_evidence.load(evidence)
    due = sum(len(loop_evidence.due_rechecks(row, today)) for row in rows)
    if not due:
        print(f"Recheck: none due ({len(rows)} graduated rows with evidence)")
        return
    if not store.exists():
        print(f"Recheck: {due} due, skipped — fact store not found at {store}")
        raise SystemExit(1)
    sources = _build_signal_sources(
        store,
        Path(workspace).expanduser(),
        telemetry_dir / ".hook-log.jsonl",
        telemetry_dir / ".hook-pass-log.jsonl",
        telemetry_dir / "actions.jsonl",
    )
    stored = loop_evidence.run_rechecks(evidence, sources, today)
    print(f"Recheck: stored {len(stored)} -> {evidence}")
    for entry, weeks in stored:
        check = entry["rechecks"][str(weeks)]
        print(f"  week {weeks}: {entry['date']} {entry['metric'][:70]} — {check['verdict']}")


def _repo_owner() -> None:
    """Print the GitHub account the governed repos live under, for bash callers."""
    print(load_owner())


def _list_repos() -> None:
    """Print `name<TAB>path` per governed repo, for bash callers (hygiene.sh)."""
    for repo in load_repos():
        print(f"{repo.name}\t{repo.path}")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL log, skipping malformed lines rather than failing the run.

    The hook logs are appended to by shell hooks; a truncated final line during a
    concurrent write must not abort verdict scoring.
    """
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _build_signal_sources(
    store: Path,
    workspace: Path,
    hook_log: Path,
    hook_pass_log: Path,
    actions_log: Path | None = None,
) -> SignalSources:
    """Assemble every source a signal resolver may read.

    Passing only session rows (the pre-2026-08-19 behaviour) would make every
    git-, hooklog-, findings- and repofile-backed signal silently resolve to
    "no data" -- indistinguishable from a genuine empty window.

    Rows no person's work produced are left out here: automated sessions by `read_all`,
    hook-test rows below (#206).
    """
    from telemetry.automated import is_fixture_hook_row
    from telemetry.factstore import read_all, read_findings
    from telemetry.gitstore import read_branches, read_git_activity, read_issues, read_prs
    from telemetry.signals import SignalSources

    return SignalSources(
        sessions=read_all(store),
        git_activity=read_git_activity(store),
        prs=read_prs(store),
        issues=read_issues(store),
        findings=read_findings(store),
        hook_log=[r for r in _read_jsonl(hook_log) if not is_fixture_hook_row(r)],
        hook_pass_log=[r for r in _read_jsonl(hook_pass_log) if not is_fixture_hook_row(r)],
        branches=read_branches(store),
        actions=_read_jsonl(actions_log) if actions_log else [],
        workspace=workspace,
        home=Path.home(),
    )


def _report_signal_coverage(experiments: list[Any]) -> None:
    """Print which ledger rows are scorable and, for the rest, *why* not.

    The failure this addresses: 49 of 59 rows reported one collapsed
    `inconclusive` message, so a row nobody had registered looked identical to a
    row no telemetry could ever observe. The three causes have different owners --
    register a name, change a collector, or rewrite the hypothesis -- so they are
    listed separately with the names spelled out.
    """
    from telemetry import signals
    from telemetry.verdicts import _normalize_signal, parse_metric

    buckets: dict[str, list[str]] = {
        signals.UNREGISTERED: [],
        signals.NEEDS_COLLECTION: [],
        signals.UNOBSERVABLE: [],
    }
    scorable = 0
    untyped = 0

    for exp in experiments:
        clauses = parse_metric(exp.metric)
        if not clauses:
            untyped += 1
            continue
        states = {}
        for clause in clauses:
            name = _normalize_signal(clause.signal)
            states[name] = signals.state_of(name)
        if all(state == signals.REGISTERED for state in states.values()):
            scorable += 1
            continue
        # Report the row under its most actionable blocker, worst-first.
        for state in (signals.UNREGISTERED, signals.NEEDS_COLLECTION, signals.UNOBSERVABLE):
            named = sorted(n for n, s in states.items() if s == state)
            if named:
                buckets[state].extend(named)
                break

    total = len(experiments)
    print(f"  scorable: {scorable}/{total} ({untyped} rows carry no typed metric)")

    labels = [
        (signals.UNREGISTERED, "unregistered — declare in telemetry/signals.py"),
        (signals.NEEDS_COLLECTION, "needs collection change — capture the field first"),
        (signals.UNOBSERVABLE, "unobservable — rewrite the hypothesis"),
    ]
    for state, label in labels:
        names = sorted(set(buckets[state]))
        if not names:
            continue
        print(f"  {len(names)} {label}:")
        for name in names:
            print(f"    - {name}")


def _facts_parser(repo_root: Path) -> argparse.ArgumentParser:
    """Flags for `telemetry --facts`."""
    import argparse

    p = argparse.ArgumentParser(description="Refresh the session fact table + dashboard regions")
    # The live fact store is librarian's, not guacamayo's: the daily cartographer
    # job passes --store pointing there, and librarian owns session derivation.
    # This default previously resolved to guacamayo/data/sessions.db, which nothing
    # scheduled ever wrote -- a manual un-flagged run would write that copy and
    # every reader of it would then report ~stale-by-N-days against a store the
    # pipeline had abandoned (misdiagnosed as "telemetry is broken", 2026-08-12).
    p.add_argument(
        "--store",
        default=str(Path("~/workspace/librarian/data/sessions.db").expanduser()),
        help="Session fact store (default: librarian's, which the daily job writes)",
    )
    p.add_argument("--projects-dir", default="~/.claude/projects")
    p.add_argument(
        "--notes-dir",
        default="~/workspace/librarian/data/raw/sessions",
        help=(
            "Session-note directory (note era, Apr-Jun). Cross-repo read-only — "
            "librarian derives and owns the notes; skipped with a warning if absent"
        ),
    )
    p.add_argument(
        "--context-dashboard",
        default=str(repo_root / "data" / "dashboard.html"),
        help=(
            "Path to the page to fill: git-ignored, made from --layout when it is missing "
            "or the layout has changed. "
            "Telemetry injects only the regions it owns (REVIEW-FINDINGS, "
            "EXPERIMENTS-LIFECYCLE, LOOP-CLOSURE, INPUT-TOKENS, SKILL-ECONOMICS, "
            "TOOL-TRENDS, FRICTION-REGROUP, SKILL-EVALS, LOOP); all other regions "
            "and hand-written "
            "content are left untouched."
        ),
    )
    p.add_argument(
        "--layout",
        default=str(repo_root / "docs" / "dashboard.html"),
        help=(
            "The tracked page layout. It holds sample numbers (`make sample`) and is "
            "never written by this command."
        ),
    )
    p.add_argument("--stale-days", type=int, default=3)
    p.add_argument(
        "--no-inject", action="store_true", help="Skip region injection into dashboard.html"
    )
    p.add_argument("--workspace", default="~/workspace", help="Root scanned for git repos")
    p.add_argument("--no-git", action="store_true", help="Skip repo-activity collection")
    p.add_argument(
        "--plans-root",
        default="~/workspace",
        help=(
            "Root scanned for plan docs at <root>/*/.claude/docs/plans/*.md (loop tab). "
            "Deliberately not librarian's ingested copies under data/raw/claude-docs/, "
            "which would double-count the corpus"
        ),
    )
    p.add_argument(
        "--findings",
        default=str(repo_root / ".claude" / "docs" / "review-findings.jsonl"),
        help="Review findings JSONL for the review card",
    )
    p.add_argument(
        "--sweep-findings",
        default=str(repo_root / ".sounding" / "sweeps" / "review-findings.jsonl"),
        help="Portfolio-sweep findings JSONL, read alongside --findings",
    )
    p.add_argument(
        "--eval-results",
        default=str(repo_root / ".sounding" / "eval-results.jsonl"),
        help="Skill eval results JSONL (written by src/tools/jobs/eval-runner.sh) for the eval tab",
    )
    p.add_argument(
        "--ledger",
        default=str(repo_root / ".sounding" / "tooling-ledger.md"),
        help="Tooling ledger path for the experiments card",
    )
    p.add_argument(
        "--ledger-log",
        default=None,
        help="Tooling ledger log path (optional, for archived experiments)",
    )
    p.add_argument(
        "--no-verdicts",
        action="store_true",
        help="Skip deterministic verdict scoring against the tooling ledger",
    )
    # Hook sinks moved out of global ~/.claude into this repo (2026-08-12) -- guacamayo
    # owns the pipeline that reads them, so data and consumer now live together. The
    # writer is ~/.claude/hooks/lib.sh, which honours CLAUDE_TELEMETRY_DIR and falls
    # back to ~/.claude when this repo is absent; these defaults mirror that.
    p.add_argument(
        "--hook-log",
        default=str(repo_root / ".sounding" / "telemetry" / ".hook-log.jsonl"),
        help="Guard-hook event log (blocks/warns) for the hook-activity card",
    )
    p.add_argument(
        "--hook-pass-log",
        default=str(repo_root / ".sounding" / "telemetry" / ".hook-pass-log.jsonl"),
        help="Guard-hook pass log (silent OKs) for the hook-activity card",
    )
    p.add_argument(
        "--actions-log",
        default=str(repo_root / ".sounding" / "telemetry" / "actions.jsonl"),
        help="Automated-actions event log (GUA-119) for the automated-actions tile",
    )
    return p


def _capture_sessions(args: argparse.Namespace, store: Path) -> None:
    """Upsert note-era and JSONL session rows into the fact table; exit 1 on empty input."""
    from telemetry import sessions as sessions_module
    from telemetry.factstore import upsert
    from telemetry.ingest import from_jsonl, from_notes

    projects_dir = Path(args.projects_dir).expanduser()
    jsonl_sessions = sessions_module.iter_sessions(projects_dir)
    if not jsonl_sessions:
        # Fail loud. Continuing here would upsert an empty fact table and exit 0,
        # which is byte-for-byte how a healthy run looks from the outside (#60).
        exc = EmptyInputError(
            f"no JSONL sessions found in {projects_dir} — refusing to run on empty input"
        )
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    # Note derivation stays in librarian; its notes dir is read cross-repo when present.
    notes_dir = Path(args.notes_dir).expanduser()
    if notes_dir.exists():
        rows = from_notes(notes_dir)
    else:
        print(f"WARNING: notes dir not found, skipping note era: {notes_dir}", file=sys.stderr)
        rows = []
    rows += from_jsonl(projects_dir)
    written = upsert(rows, store)
    print(f"Fact table: {written} rows upserted -> {store}")


def _capture_findings(findings_path: Path, sweep_findings_path: Path, store: Path) -> None:
    """Upsert review findings from both JSONL files and report recurrence groups."""
    from telemetry.factstore import from_findings_jsonl, upsert_findings
    from telemetry.recurrence import RECURRENCE_THRESHOLD, compute_recurrence

    finding_rows = from_findings_jsonl(findings_path) + from_findings_jsonl(sweep_findings_path)
    findings_written = upsert_findings(finding_rows, store)
    print(f"Findings table: {findings_written} rows upserted -> {store}")

    recurrence_groups = compute_recurrence(finding_rows)
    promotable = sum(1 for g in recurrence_groups if g.promotable)
    print(
        f"Recurrence: {len(recurrence_groups)} groups, {promotable} promotable "
        f"(threshold >= {RECURRENCE_THRESHOLD})"
    )


def _score_verdicts(args: argparse.Namespace, store: Path) -> None:
    """Score every ledger experiment against the signal sources and append the verdicts."""
    from datetime import UTC, datetime

    from telemetry import signals
    from telemetry.dashboard import parse_ledger
    from telemetry.factstore import append_verdicts
    from telemetry.verdicts import parse_metric, score_metric

    ledger_path = Path(args.ledger).expanduser()
    ledger_log_path = Path(args.ledger_log).expanduser() if args.ledger_log else None
    if not ledger_path.exists():
        print(f"Verdicts: skipped — ledger not found at {ledger_path}")
        return
    experiments = parse_ledger(ledger_path, ledger_log_path)
    run_at = datetime.now(UTC).isoformat()
    sources = _build_signal_sources(
        store,
        Path(args.workspace).expanduser(),
        Path(args.hook_log).expanduser(),
        Path(args.hook_pass_log).expanduser(),
        Path(args.actions_log).expanduser(),
    )
    verdict_rows = []
    for exp in experiments:
        verdict = score_metric(exp.metric, sources, since=exp.date)
        verdict_rows.append(
            {
                "experiment": exp.name,
                "date": exp.date,
                "metric": exp.metric,
                "verdict": verdict.verdict,
                "evidence": verdict.evidence,
                # The calculation version of each signal read, so a later change of
                # meaning shows as a break and not as a movement (#195).
                "versions": signals.versions_text(c.signal for c in parse_metric(exp.metric)),
            }
        )
    appended = append_verdicts(verdict_rows, store, run_at)
    print(f"Verdicts: {appended} scored -> {store}")
    _report_signal_coverage(experiments)


def _write_verdict_trajectories(repo_root: Path, store: Path) -> None:
    from datetime import UTC, datetime

    from telemetry.factstore import read_verdicts

    trajectories_path = repo_root / ".sounding" / "telemetry" / "verdict-trajectories.json"
    trajectories_path.parent.mkdir(parents=True, exist_ok=True)
    verdict_rows = read_verdicts(store)
    trajectories_path.write_text(
        json.dumps(
            {
                "collected_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "rows": verdict_rows,
            },
            indent=1,
            default=str,
        )
        + "\n"
    )
    print(f"Verdict trajectories: {len(verdict_rows)} rows -> {trajectories_path}")


def _inject_dashboard(
    args: argparse.Namespace,
    store: Path,
    repo_root: Path,
    findings_path: Path,
    sweep_findings_path: Path,
) -> dict[str, str]:
    """Render every registered region into the shared page. Returns render errors by region."""
    from datetime import UTC, datetime

    _assert_store_fresh(store)
    from telemetry.dashboard import (
        inject_regions,
        parse_actions_log,
        parse_eval_results,
        parse_findings,
        parse_ledger,
        render_regions,
    )
    from telemetry.dashboard.registry import RegionInputs, build_renderers
    from telemetry.layout import seed_page

    ctx_path = Path(args.context_dashboard).expanduser()
    if seed_page(Path(args.layout).expanduser(), ctx_path):
        print(f"Page made from the layout: {ctx_path}", flush=True)
    if not ctx_path.exists():
        print(f"dashboard not found, skipping injection: {ctx_path}", flush=True)
        return {}
    ledger_path = Path(args.ledger).expanduser()
    ledger_log_path = Path(args.ledger_log).expanduser() if args.ledger_log else None
    experiments = parse_ledger(ledger_path, ledger_log_path) if ledger_path.exists() else None
    review_findings = (
        publishable(parse_findings(findings_path) + parse_findings(sweep_findings_path))
        if findings_path.exists() or sweep_findings_path.exists()
        else None
    )
    eval_results_path = Path(args.eval_results).expanduser()
    eval_results = parse_eval_results(eval_results_path) if eval_results_path.exists() else None
    actions_log_path = Path(args.actions_log).expanduser()
    action_records = parse_actions_log(actions_log_path) if actions_log_path.exists() else None

    inputs = RegionInputs(
        store=store,
        page=ctx_path,
        repo_root=repo_root,
        ledger=ledger_path,
        ledger_log=ledger_log_path,
        actions_log=actions_log_path,
        hook_log=Path(args.hook_log).expanduser(),
        hook_pass_log=Path(args.hook_pass_log).expanduser(),
        plans_root=Path(args.plans_root).expanduser(),
        today=datetime.now(UTC).date().isoformat(),
        experiments=experiments,
        review_findings=review_findings,
        eval_results=eval_results,
        action_records=action_records,
    )
    # Retired regions are left out by the registry, so nothing is injected into them.
    regions, render_errors = render_regions(build_renderers(inputs))
    injected = inject_regions(ctx_path, regions)
    print(f"Region injection: {injected}")
    _write_verdict_trajectories(repo_root, store)
    return render_errors


def _warn_if_stale(store: Path, stale_days: int) -> None:
    """Staleness guard: the newest row aging past --stale-days means capture is not
    keeping up with the ~5-day JSONL retention window, i.e. history is being lost."""
    from datetime import UTC, datetime

    from telemetry.factstore import read_all

    # Any captured session shows that capture runs, whoever started it.
    stored = read_all(store, include_automated=True)
    newest = max((r["date"] for r in stored), default="")
    if newest:
        age = (datetime.now(UTC).date() - datetime.fromisoformat(newest).date()).days
        if age > stale_days:
            print(
                f"WARNING: newest fact row is {age} days old ({newest}). "
                f"Local JSONL rotates in ~5 days — sessions may already be lost. "
                f"Check the scheduled --facts run.",
                file=sys.stderr,
            )


def _run_facts() -> None:
    """Refresh the session fact table and inject dashboard regions.

    Capture is cheap and needs no API key, so this is the piece that runs daily —
    local JSONL rotates out in roughly five days, and anything not captured before
    then is gone for good.
    """
    _facts_pipeline(Path(__file__).resolve().parents[2], None)


def _facts_pipeline(repo_root: Path, argv: list[str] | None) -> None:
    """The facts run against a given root. Every default path hangs off `repo_root`,
    so `src/tools/make_demo.py` can run the whole pipeline inside a sandbox folder.
    `argv` of None means the process command line."""
    args = _facts_parser(repo_root).parse_args(argv)

    store = Path(args.store).expanduser()
    store.parent.mkdir(parents=True, exist_ok=True)
    _capture_sessions(args, store)

    findings_path = Path(args.findings).expanduser()
    sweep_findings_path = Path(args.sweep_findings).expanduser()
    _capture_findings(findings_path, sweep_findings_path, store)

    if not args.no_git:
        from telemetry.gitstore import refresh as refresh_git

        commits, prs, issues, branches = refresh_git(Path(args.workspace).expanduser(), store)
        print(
            f"Repo activity: {commits} commit-days, {prs} PRs, {issues} issues, {branches} branches"
        )

    if not args.no_verdicts:
        _score_verdicts(args, store)

    # Region injection is the one way the page is written. --no-inject is the only opt-out.
    render_errors: dict[str, str] = {}
    if not args.no_inject:
        render_errors = _inject_dashboard(
            args, store, repo_root, findings_path, sweep_findings_path
        )

    _warn_if_stale(store, args.stale_days)

    if render_errors:
        for name, error in render_errors.items():
            print(f"ERROR: dashboard region {name} failed: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

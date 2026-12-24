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

    from telemetry.signals import SignalSources

from telemetry.log_config import configure_logging
from telemetry.repos import load_repos, publishable


class EmptyInputError(RuntimeError):
    """A stage ran with nothing to read.

    Raised instead of continuing on empty input. Continuing made an empty run look
    byte-for-byte like a healthy one from the outside — the pipeline could not
    distinguish "no input" from "fine" and stayed broken for eleven days
    (ramseywise/librarian#60). Local mirror of core/cron.py's class of the same name.
    """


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


def main() -> None:
    """Route to the appropriate telemetry subcommand."""
    configure_logging()
    if "--facts" in sys.argv:
        sys.argv.remove("--facts")
        _run_facts()
    elif "--consistency" in sys.argv:
        sys.argv.remove("--consistency")
        _run_consistency()
    elif "--board" in sys.argv:
        sys.argv.remove("--board")
        _run_board()
    elif "--list-repos" in sys.argv:
        _list_repos()
    elif "--judge-proposals" in sys.argv:
        sys.argv.remove("--judge-proposals")
        _run_judge_proposals()
    elif "--loop-status" in sys.argv:
        sys.argv.remove("--loop-status")
        _run_loop_status()
    elif "--graduate" in sys.argv:
        sys.argv.remove("--graduate")
        _run_graduate()
    elif "--recheck" in sys.argv:
        sys.argv.remove("--recheck")
        _run_recheck()
    elif "--sweep" in sys.argv:
        sys.argv.remove("--sweep")
        from telemetry.sweep import main as sweep_main

        sweep_main()
    else:
        print(
            "usage: telemetry [--facts | --consistency | --board | --sweep | --list-repos"
            " | --loop-status | --graduate | --recheck | --judge-proposals] [options]",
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
    args = p.parse_args()

    root = Path(args.sounding_root).expanduser()
    try:
        judgements = retro_judge.judge_report(
            root, root / "telemetry" / "actions.jsonl", judge.default_judge(), dry_run=args.dry_run
        )
    except judge.JudgeError as exc:
        print(f"Judge: failed: {exc}")
        raise SystemExit(1) from None
    print(f"Judge: labelled {len(judgements)} retro proposals")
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
    args = p.parse_args()

    store = Path(args.store).expanduser()
    if not store.exists():
        print(f"Graduation: skipped — fact store not found at {store}")
        return
    decisions = graduation.graduate(
        Path(args.ledger).expanduser(),
        Path(args.ledger_log).expanduser(),
        Path(args.actions_log).expanduser(),
        read_verdicts(store),
        today=datetime.now().astimezone().date(),
        dry_run=args.dry_run,
    )
    moved = [d for d in decisions if d.graduate]
    verb = "would graduate" if args.dry_run else "graduated"
    print(f"Graduation: {verb} {len(moved)} of {len(decisions)} active rows")
    for d in decisions:
        mark = verb if d.graduate else "kept"
        print(f"  {mark}: {d.row.date} {d.row.metric[:70]} — {d.reason}")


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
    args = p.parse_args()

    log_path = Path(args.ledger_log).expanduser()
    store = Path(args.store).expanduser()
    if not log_path.exists() or not store.exists():
        print(f"Recheck: skipped — need both {log_path} and {store}")
        return
    telemetry_dir = sounding / "telemetry"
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


def _list_repos() -> None:
    """Print `name<TAB>path` per governed repo, for bash callers (hygiene.sh)."""
    for repo in load_repos():
        print(f"{repo.name}\t{repo.path}")


# Every governed repo, from repos.toml — the one list (see telemetry/repos.py). A repo
# missing from a checker's private copy would be silently unchecked.
ACTIVE_REPOS: tuple[str, ...] = tuple(r.name for r in load_repos())


_GH_LIST_LIMIT = 100


def _gh_list(
    kind: str, repo: str, owner: str, state: str, fields: str, limit: int = _GH_LIST_LIMIT
) -> list[dict[str, Any]]:
    """Run `gh <kind> list` for one repo and return the parsed rows.

    Returns [] when `gh` is missing, fails, or prints something that is not JSON.
    A result as long as `limit` has probably been cut off by it, so that case
    prints a warning naming the repo: the caller would otherwise work from a
    short list without knowing.
    """
    import json
    import shutil
    import subprocess

    if not shutil.which("gh"):
        return []
    try:
        out = subprocess.run(
            [
                "gh",
                kind,
                "list",
                "-R",
                f"{owner}/{repo}",
                "--state",
                state,
                "--limit",
                str(limit),
                "--json",
                fields,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return []
    if out.returncode != 0 or not out.stdout.strip():
        return []
    try:
        payload = json.loads(out.stdout)
    except json.JSONDecodeError:
        return []
    if len(payload) >= limit:
        print(
            f"WARNING: gh {kind} list for {owner}/{repo} returned {len(payload)} rows, "
            f"the limit of {limit}; rows past the limit are missing",
            file=sys.stderr,
        )
    return payload


def _fetch_issues_with_bodies(repo: str, owner: str = "ramseywise") -> list[dict[str, Any]]:
    """Open issues including `body`, which `loop.collect_issues` does not request.

    Separate call rather than widening loop's `--json` set: that function feeds the
    dashboard's loop tab and stores its rows, and issue bodies are large enough that
    adding them there would bloat every consumer for one caller's benefit.
    """
    return [
        {
            "repo": repo,
            "number": issue.get("number", 0),
            "title": issue.get("title", ""),
            "state": (issue.get("state") or "").upper(),
            "labels": ",".join(sorted(lbl.get("name", "") for lbl in (issue.get("labels") or []))),
            "body": issue.get("body") or "",
        }
        for issue in _gh_list("issue", repo, owner, "open", "number,title,state,labels,body")
    ]


def _fetch_open_prs(repo: str, owner: str = "ramseywise") -> list[dict[str, Any]]:
    """Open PRs with title + body, for resolving `in-review` against real PRs."""
    return [
        {
            "repo": repo,
            "number": pr.get("number", 0),
            "title": pr.get("title", ""),
            "state": (pr.get("state") or "").upper(),
            "body": pr.get("body") or "",
        }
        for pr in _gh_list("pr", repo, owner, "open", "number,title,state,body")
    ]


def _fetch_prs_for_board(repo: str, owner: str = "ramseywise") -> list[dict[str, Any]]:
    """All PRs (open + merged) for board column derivation.

    Unlike `_fetch_open_prs` (which feeds `--consistency`), this fetches `--state all`
    so the `merged` column can be derived from PRs that have already closed. `headRefName`
    enables branch-name joins; `mergedAt` distinguishes merged from simply-closed.

    Returns [] on any failure — the caller tracks `skipped_repos` per-repo.
    """
    return [
        {
            "repo": repo,
            "number": pr.get("number", 0),
            "title": pr.get("title", ""),
            "state": (pr.get("state") or "").upper(),
            "head_ref": pr.get("headRefName") or "",
            "body": pr.get("body") or "",
            "merged_at": pr.get("mergedAt") or None,
        }
        for pr in _gh_list("pr", repo, owner, "all", "number,title,state,headRefName,body,mergedAt")
    ]


def _collect_branch_facts(
    repo: str,
    repo_root: Path,
) -> list[Any]:
    """Pre-compute merge-state facts for all convention-matching branches in one repo.

    Runs ``git branch -r`` to list remote branches, then
    ``git merge-base --is-ancestor`` against ``origin/main`` for each matching one.
    Returns a list of ``BranchFact`` objects.

    Non-resolution of ``origin/main`` (the galactus case before 2026-08-14 when the
    default branch was not main) yields BranchFacts with ``is_ancestor=None`` for
    every matching branch — the caller turns those into explicit findings rather than
    silent passes.

    All exceptions are caught: this runs across 10 repos and must not abort on a repo
    that is missing, has no remote, or has a detached HEAD.
    """
    import subprocess

    from telemetry.consistency import _BRANCH_CONVENTION_RE, BranchFact

    if not repo_root.is_dir():
        return []

    # Verify origin/main resolves before running any per-branch queries.
    try:
        verify = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet", "origin/main"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        main_resolves = verify.returncode == 0 and bool(verify.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        main_resolves = False

    # List remote branches.
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "branch", "-r", "--format=%(refname:short)"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        branch_lines = out.stdout.splitlines() if out.returncode == 0 else []
    except (subprocess.SubprocessError, OSError):
        branch_lines = []

    # Also check local branches — a branch that has never been pushed still matters.
    try:
        out_local = subprocess.run(
            ["git", "-C", str(repo_root), "branch", "--format=%(refname:short)"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        local_lines = out_local.stdout.splitlines() if out_local.returncode == 0 else []
    except (subprocess.SubprocessError, OSError):
        local_lines = []

    # Strip remote prefix (e.g. "origin/GUA-114-foo" -> "GUA-114-foo")
    seen_names: set[str] = set()
    branch_names: list[str] = []
    for raw in branch_lines + local_lines:
        name = raw.strip()
        # Strip "origin/" prefix from remote refs
        name = name.removeprefix("origin/")
        if name in ("main", "HEAD", "") or name in seen_names:
            continue
        seen_names.add(name)
        branch_names.append(name)

    facts: list[BranchFact] = []
    for branch in branch_names:
        m = _BRANCH_CONVENTION_RE.match(branch)
        if not m:
            # bug/*, spike/*, or non-convention names — explicitly out of scope
            continue
        issue_num = int(m.group(2))

        if not main_resolves:
            facts.append(
                BranchFact(repo=repo, branch=branch, issue_num=issue_num, is_ancestor=None)
            )
            continue

        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_root),
                    "merge-base",
                    "--is-ancestor",
                    branch,
                    "origin/main",
                ],
                capture_output=True,
                timeout=15,
                check=False,
            )
            is_ancestor = result.returncode == 0
        except (subprocess.SubprocessError, OSError):
            is_ancestor = None

        facts.append(
            BranchFact(repo=repo, branch=branch, issue_num=issue_num, is_ancestor=is_ancestor)
        )

    return facts


def _run_board() -> None:
    """Emit the board state snapshot `/wake` reads instead of re-running gh sweeps.

    Derives one column per issue from issue state + PR state + branch facts. Write is
    atomic (tmp + os.replace); no .tmp file survives a successful run.

    Raises on a total gh failure — an empty board from a broken derivation is
    byte-for-byte a board where every issue closed (the librarian#60 lesson).

    The `skipped_repos` key is ALWAYS present in the output, even when empty. An absent
    key is indistinguishable from "no repos were skipped", which makes a truncated board
    presentable as a complete one.

    Heartbeat (GUA-118): every run — including failures — records `started_at`,
    `finished_at`, `exit`, and `duration_s` in the output so a stopped or crashed job
    leaves evidence it tried. On failure a minimal envelope with `exit != 0` is written
    atomically, so the reader sees the failure rather than a stale board from the last
    successful run.
    """
    import argparse
    import json
    import os
    import shutil
    import subprocess
    from datetime import UTC, datetime
    from pathlib import Path

    import structlog

    from telemetry import board as board_module
    from telemetry.consistency import BranchFact
    from telemetry.evaluator import evaluate
    from telemetry.loop import collect_plan_docs

    log = structlog.get_logger(__name__)

    repo_root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description="Emit the board state snapshot")
    p.add_argument("--workspace", default="~/workspace", help="Root holding the active repo clones")
    p.add_argument(
        "--out",
        default=str(repo_root / ".sounding" / "telemetry" / "board.json"),
        help="Output path (wake reads this)",
    )
    p.add_argument(
        "--repos",
        default=",".join(ACTIVE_REPOS),
        help="Comma-separated repos to check (default: every repo in repos.toml)",
    )
    p.add_argument(
        "--act",
        action="store_true",
        default=False,
        help=(
            "Execute the two idempotent auto-mutations (auto_close_merged, auto_fix_label) "
            "for auto_eligible proposals. DEFAULT OFF — without --act, auto-eligible records "
            "degrade to proposals and ZERO subprocess calls to gh-for-mutation happen. "
            "Enable in scripts/telemetry-cron.sh only after the actions log shows proposal "
            "accuracy (uncomment the --act flag documented there)."
        ),
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help=(
            "With --act: print mutation calls instead of executing them. "
            "Writes to actions.jsonl are replaced with stdout. "
            "Without --act, this flag has no effect."
        ),
    )
    args = p.parse_args()

    out_path = Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    run_started = datetime.now(UTC)
    started_at = run_started.isoformat()

    def _write_failure_envelope(exc: BaseException, exit_code: int = 1) -> None:
        """Write a minimal heartbeat-only board.json so failures are visible."""
        finished = datetime.now(UTC)
        envelope = {
            "collected_at": started_at,
            "repos_checked": [],
            "skipped_repos": [],
            "total_issues": 0,
            "heartbeat": {
                "started_at": started_at,
                "finished_at": finished.isoformat(),
                "exit": exit_code,
                "duration_s": round((finished - run_started).total_seconds(), 2),
                "error": str(exc),
            },
            "proposed_actions": [],  # required key; empty on failure (GUA-119)
            "records": [],
        }
        tmp = out_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, out_path)

    workspace = Path(args.workspace).expanduser()
    repos = [r.strip() for r in args.repos.split(",") if r.strip()]

    all_issues: list[dict] = []
    skipped_repos: list[dict[str, str]] = []
    repos_checked: list[str] = []

    # Per-repo data buckets
    prs_by_repo: dict[str, list[dict]] = {}
    pr_fetch_ok_by_repo: dict[str, bool] = {}
    branch_facts_by_repo: dict[str, list[BranchFact]] = {}

    try:
        for repo in repos:
            root = workspace / repo

            # Branch facts
            if root.is_dir():
                branch_facts_by_repo[repo] = _collect_branch_facts(repo, root)
            else:
                branch_facts_by_repo[repo] = []

            # Issues
            issues = _fetch_issues_with_bodies(repo)

            # Distinguish "no open issues" from "gh failed" by probing the repo if empty
            fetch_failed = False
            if not issues:
                # Quick existence check: gh repo view returns 0 even for repos with no issues
                if not shutil.which("gh"):
                    fetch_failed = True
                else:
                    try:
                        probe = subprocess.run(
                            ["gh", "repo", "view", f"ramseywise/{repo}"],
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                        fetch_failed = probe.returncode != 0
                    except (subprocess.SubprocessError, OSError):
                        fetch_failed = True

            if fetch_failed:
                skipped_repos.append({"repo": repo, "reason": "gh issue fetch failed"})
                log.warning("board.issue_fetch_failed", repo=repo)
                continue

            # PRs for board
            prs = _fetch_prs_for_board(repo)
            pr_ok = True
            if not prs:
                # Same probe: distinguish "no PRs" from "gh pr fetch failed"
                if not shutil.which("gh"):
                    pr_ok = False
                else:
                    try:
                        probe = subprocess.run(
                            ["gh", "repo", "view", f"ramseywise/{repo}"],
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=False,
                        )
                        pr_ok = probe.returncode == 0
                    except (subprocess.SubprocessError, OSError):
                        pr_ok = False

            if not pr_ok:
                skipped_repos.append({"repo": repo, "reason": "gh PR fetch failed"})
                log.warning("board.pr_fetch_failed", repo=repo)
                # Still include issues but mark pr_fetch_ok=False so derivation uses undetermined
                pr_fetch_ok_by_repo[repo] = False
            else:
                pr_fetch_ok_by_repo[repo] = True

            prs_by_repo[repo] = prs
            all_issues.extend(issues)
            repos_checked.append(repo)

        if not all_issues:
            exc = EmptyInputError(
                f"no issues fetched across {len(repos)} repos — refusing to write a board "
                "on what is almost certainly a gh failure"
            )
            _write_failure_envelope(exc)
            print(f"FATAL: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc

        plans = collect_plan_docs(workspace)
        plan_issues = {(d.repo, d.issue) for d in plans if d.issue is not None}

        now_ts = datetime.now(UTC).isoformat()

        records: list[board_module.BoardRecord] = []
        for issue in all_issues:
            repo = str(issue.get("repo") or "")
            record = board_module.derive_column(
                issue=issue,
                prs_for_repo=prs_by_repo.get(repo, []),
                branch_facts_for_repo=branch_facts_by_repo.get(repo, []),
                plan_issues=plan_issues,
                pr_fetch_ok=pr_fetch_ok_by_repo.get(repo, True),
                collected_at=now_ts,
            )
            records.append(record)

        # Flatten branch facts across all repos for the evaluator.
        all_branch_facts = [bf for bfs in branch_facts_by_repo.values() for bf in bfs]

        # Load cascade state for the reconcile_plan_status rule (absent file = None).
        cascade_state: dict[str, Any] | None = None
        cascade_path = repo_root / ".sounding" / "telemetry" / "cascade-state.json"
        if cascade_path.exists():
            try:
                import json as _json

                cascade_state = _json.loads(cascade_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError):
                log.warning("board.cascade_state_load_failed", path=str(cascade_path))

        # Consistency checks for the evaluator — only the merged-branch rule; label checks
        # require open PRs which _run_board fetches for derivation, not for consistency.
        # The evaluator's close_issue rule is the primary consumer here.
        from telemetry.consistency import check_merged_branch_open_issue

        merged_inconsistencies = check_merged_branch_open_issue(all_branch_facts, all_issues)

        proposals = evaluate(records, all_branch_facts, merged_inconsistencies, cascade_state)

        # Track proposal sightings — count distinct days per proposal_id (GUA-143).
        # proposals is list[ProposedAction]; convert to dicts for the tracker.
        from telemetry.sightings import track_sightings

        sightings_path = repo_root / ".sounding" / "telemetry" / "proposal-sightings.jsonl"
        _new_sightings = track_sightings(
            [
                {
                    "id": p.id,
                    "action": p.action,
                    "target": p.target,
                }
                for p in proposals
            ],
            sightings_path=sightings_path,
        )

        run_finished = datetime.now(UTC)
        heartbeat = {
            "started_at": started_at,
            "finished_at": run_finished.isoformat(),
            "exit": 0,
            "duration_s": round((run_finished - run_started).total_seconds(), 2),
            "error": None,
        }

        payload = board_module.to_board_json(
            records, skipped_repos, repos_checked, heartbeat, proposals
        )

        tmp_path = out_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, out_path)  # atomic

        # Auto-mutations (GUA-119 step 6): only when --act is passed explicitly.
        # Without --act, auto-eligible proposals stay as proposals — ZERO gh mutation
        # calls happen. This is a structural guarantee: the import only occurs here,
        # inside the --act branch.
        if args.act:
            from telemetry.actions import run_eligible_actions

            # Flatten all PRs for the close-issue handler (needs body + repo)
            all_prs_for_actions: list[dict] = []
            for repo_name, repo_prs in prs_by_repo.items():
                for pr in repo_prs:
                    pr_with_repo = dict(pr)
                    pr_with_repo.setdefault("repo", repo_name)
                    all_prs_for_actions.append(pr_with_repo)

            action_results = run_eligible_actions(
                proposals,
                branch_facts=all_branch_facts,
                prs=all_prs_for_actions,
                records=records,
                dry_run=args.dry_run,
            )
            acted = sum(1 for r in action_results if r.get("outcome") == "acted")
            declined = sum(1 for r in action_results if r.get("outcome") == "declined")
            print(
                f"Actions: {len(action_results)} eligible dispatched; {acted} acted, {declined} declined"
            )

    except SystemExit:
        raise  # already handled above — failure envelope written before SystemExit
    except Exception as exc:
        _write_failure_envelope(exc)
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    # Column breakdown for coverage line
    col_counts: dict[str, int] = {}
    for r in records:
        col_counts[r.column] = col_counts.get(r.column, 0) + 1

    col_str = " ".join(
        f"{col}={col_counts.get(col, 0)}"
        for col in ("closed", "merged", "in_review", "in_progress", "backlog", "undetermined")
    )

    print(
        f"Board: {payload['total_issues']} issues across {len(repos_checked)} repos; "
        f"{len(skipped_repos)} skipped -> {out_path}"
    )
    print(f"Columns: {col_str}")


def _run_consistency() -> None:
    """Emit the board-consistency report `/wake` renders instead of re-deriving.

    Two sources fold into one report: label-vs-artifact from `consistency.py`,
    and plan<->issue drift from `loop.detect_drift` (already bidirectional —
    this does not reimplement it).

    Path checking was a third source and was removed after its first live run
    (65 findings, all false positives). See the `consistency.py` docstring.

    Raises on a total `gh` failure. An empty report from a broken fetch is
    byte-for-byte a clean board from the outside, which is the librarian#60
    lesson stated at `EmptyInputError` above.
    """
    import argparse
    import json
    from pathlib import Path

    from telemetry.consistency import (
        BranchFact,
        Inconsistency,
        check_label_artifact,
        check_merged_branch_open_issue,
        to_report,
    )
    from telemetry.loop import collect_plan_docs, detect_drift

    repo_root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description="Emit the board-consistency report")
    p.add_argument("--workspace", default="~/workspace", help="Root holding the active repo clones")
    p.add_argument(
        "--out",
        default=str(repo_root / ".sounding" / "telemetry" / "consistency.json"),
        help="Report path (wake reads this)",
    )
    p.add_argument(
        "--repos",
        default=",".join(ACTIVE_REPOS),
        help="Comma-separated repos to check (default: every repo in repos.toml)",
    )
    args = p.parse_args()

    workspace = Path(args.workspace).expanduser()
    repos = [r.strip() for r in args.repos.split(",") if r.strip()]

    issues: list[dict[str, Any]] = []
    prs: list[dict[str, Any]] = []
    repo_roots: dict[str, Path] = {}
    branch_facts: list[BranchFact] = []
    for repo in repos:
        root = workspace / repo
        if root.is_dir():
            repo_roots[repo] = root
            branch_facts.extend(_collect_branch_facts(repo, root))
        issues.extend(_fetch_issues_with_bodies(repo))
        prs.extend(_fetch_open_prs(repo))

    if not issues:
        exc = EmptyInputError(
            f"no issues fetched across {len(repos)} repos — refusing to report a clean "
            "board on what is almost certainly a gh failure"
        )
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    plans = collect_plan_docs(workspace)
    plan_issues = {(d.repo, d.issue) for d in plans if d.issue is not None}
    unmatchable_plans = sum(1 for d in plans if d.issue is None)

    findings: list[Inconsistency] = []

    findings.extend(check_label_artifact(issues, prs, plan_issues))
    findings.extend(check_merged_branch_open_issue(branch_facts, issues))

    # Plan<->issue drift is loop.py's, already bidirectional. Folded in as
    # Inconsistency rows so wake renders one table, not two.
    for drift in detect_drift(plans, issues):
        findings.append(
            Inconsistency(
                kind="plan-issue-drift",
                repo=drift.repo,
                issue=drift.issue,
                detail=f"plan {Path(drift.path).name} reads {drift.status}",
                evidence=f"{drift.reason} (labels: {drift.label})",
            )
        )

    report = to_report(
        findings,
        issues_checked=len(issues),
        repos_checked=list(repo_roots),
        unmatchable_plans=unmatchable_plans,
    )

    out_path = Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    by_kind = ", ".join(f"{k}={v}" for k, v in sorted(report["counts_by_kind"].items())) or "none"
    # Coverage leads: unmatchable_plans beside total means a reader cannot mistake
    # "0 findings from 9 of 112 plans" for "board is clean".
    print(
        f"Consistency: {report['total']} findings ({by_kind}); "
        f"{unmatchable_plans} of {len(plans)} plans unevaluable -> {out_path}"
    )
    print(
        f"Coverage: {len(issues)} issues across {len(repo_roots)} repos; "
        f"{unmatchable_plans} plans join to no issue"
    )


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
    """
    from telemetry.factstore import read_all, read_findings
    from telemetry.gitstore import read_branches, read_git_activity, read_issues, read_prs
    from telemetry.signals import SignalSources

    return SignalSources(
        sessions=read_all(store),
        git_activity=read_git_activity(store),
        prs=read_prs(store),
        issues=read_issues(store),
        findings=read_findings(store),
        hook_log=_read_jsonl(hook_log),
        hook_pass_log=_read_jsonl(hook_pass_log),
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
        default=str(repo_root / "docs" / "dashboard.html"),
        help=(
            "Path to the shared dashboard.html for region injection. "
            "Telemetry injects only the regions it owns (REVIEW-FINDINGS, "
            "EXPERIMENTS-LIFECYCLE, LOOP-CLOSURE, INPUT-TOKENS, SKILL-ECONOMICS, "
            "TOOL-TRENDS, FRICTION-REGROUP, SKILL-EVALS, LOOP); all other regions "
            "and hand-written "
            "content are left untouched."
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
        help="Skill eval results JSONL (written by scripts/eval-runner.sh) for the eval tab",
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
    from telemetry.factstore import from_jsonl, from_notes, upsert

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

    from telemetry.dashboard import parse_ledger
    from telemetry.factstore import append_verdicts
    from telemetry.verdicts import score_metric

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

    ctx_path = Path(args.context_dashboard).expanduser()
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

    stored = read_all(store)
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
    so `scripts/make_demo.py` can run the whole pipeline inside a sandbox folder.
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

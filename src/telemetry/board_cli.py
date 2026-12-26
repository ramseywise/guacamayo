"""The `--board` and `--consistency` commands, and the `gh` reads both make.

Moved out of `telemetry/__main__.py`, which keeps the argument routing. The board
derivation itself lives in `telemetry/board.py`; this module collects its inputs
(issues, pull requests, branch facts, plan docs) and writes the two JSON files
`/meta-wake` reads.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from telemetry.errors import EmptyInputError
from telemetry.repos import load_owner, load_repos

# Every governed repo, from repos.toml — the one list (see telemetry/repos.py). A repo
# missing from a checker's private copy would be silently unchecked.
ACTIVE_REPOS: tuple[str, ...] = tuple(r.name for r in load_repos())


_GH_LIST_LIMIT = 100

# Every `gh <kind> list` call that failed in this process, as {"repo", "reason"}.
# `_gh_list` returns [] on failure, which reads the same as "nothing open"; this is
# how a caller tells the two apart and names the repos its report does not cover.
_GH_FETCH_FAILURES: list[dict[str, str]] = []


def _gh_failed(kind: str, repo: str, why: str) -> list[dict[str, Any]]:
    _GH_FETCH_FAILURES.append({"repo": repo, "reason": f"gh {kind} fetch failed: {why}"})
    return []


def _gh_list(
    kind: str, repo: str, owner: str | None, state: str, fields: str, limit: int = _GH_LIST_LIMIT
) -> list[dict[str, Any]]:
    """Run `gh <kind> list` for one repo and return the parsed rows.

    Returns [] when `gh` is missing, fails, or prints something that is not JSON.
    A result as long as `limit` has probably been cut off by it, so that case
    prints a warning naming the repo: the caller would otherwise work from a
    short list without knowing.
    """
    import shutil
    import subprocess

    if not shutil.which("gh"):
        return _gh_failed(kind, repo, "gh not installed")
    owner = owner or load_owner()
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
    except (subprocess.SubprocessError, OSError) as exc:
        return _gh_failed(kind, repo, type(exc).__name__)
    if out.returncode != 0 or not out.stdout.strip():
        return _gh_failed(kind, repo, f"exit {out.returncode}")
    try:
        payload = json.loads(out.stdout)
    except json.JSONDecodeError:
        return _gh_failed(kind, repo, "output was not JSON")
    if len(payload) >= limit:
        print(
            f"WARNING: gh {kind} list for {owner}/{repo} returned {len(payload)} rows, "
            f"the limit of {limit}; rows past the limit are missing",
            file=sys.stderr,
        )
    return payload


def _fetch_issues_with_bodies(repo: str, owner: str | None = None) -> list[dict[str, Any]]:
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


def _fetch_open_prs(repo: str, owner: str | None = None) -> list[dict[str, Any]]:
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


def _fetch_prs_for_board(repo: str, owner: str | None = None) -> list[dict[str, Any]]:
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
            "Enable in src/tools/jobs/telemetry-cron.sh only after the actions log shows proposal "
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
                            ["gh", "repo", "view", f"{load_owner()}/{repo}"],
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
                            ["gh", "repo", "view", f"{load_owner()}/{repo}"],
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


def _duplicates(projects_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Session ids found in more than one project dir (#212), printed one per line with
    their sizes and returned for the report. Measured 2026-12-26: none."""
    from telemetry.consistency import duplicate_sessions

    found = duplicate_sessions(projects_dir)
    print(f"Session ids in more than one project dir: {len(found)}")
    for sid, copies in found.items():
        print(f"  {sid}: " + ", ".join(f"{p} ({size} bytes)" for p, size in copies))
    return {sid: [{"project": p, "bytes": n} for p, n in copies] for sid, copies in found.items()}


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
    p.add_argument(
        "--projects-dir",
        default="~/.claude/projects",
        help="Transcript root, checked for one session id in two project dirs",
    )
    args = p.parse_args()

    workspace = Path(args.workspace).expanduser()
    repos = [r.strip() for r in args.repos.split(",") if r.strip()]

    issues: list[dict[str, Any]] = []
    prs: list[dict[str, Any]] = []
    repo_roots: dict[str, Path] = {}
    branch_facts: list[BranchFact] = []
    _GH_FETCH_FAILURES.clear()
    for repo in repos:
        root = workspace / repo
        if root.is_dir():
            repo_roots[repo] = root
            branch_facts.extend(_collect_branch_facts(repo, root))
        issues.extend(_fetch_issues_with_bodies(repo))
        prs.extend(_fetch_open_prs(repo))
    # A repo whose fetch failed contributes no issues, so it can raise no finding.
    # Named here and in the report, as `_run_board` does: a report that leaves it out
    # presents an unchecked repo as a clean one.
    skipped_repos = [dict(row) for row in _GH_FETCH_FAILURES]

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
    report["skipped_repos"] = skipped_repos
    report["duplicate_sessions"] = _duplicates(Path(args.projects_dir).expanduser())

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
    if skipped_repos:
        names = ", ".join(sorted({row["repo"] for row in skipped_repos}))
        print(f"WARNING: not checked, gh fetch failed: {names}", file=sys.stderr)

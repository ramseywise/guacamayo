"""Labelled eval for the review panel: does it find planted defects, and at what cost?

Three arms see the same files, model, tools and output schema:

- ``panel``      the real pipeline, ``run_review``, one agent per active dimension.
- ``panel-core`` the same pipeline with only ``CORE_DIMENSIONS``, the ones that caught a
  defect no other dimension caught.
- ``baseline``   one query with one general review prompt.

If the panel does not beat the baseline by enough to justify its cost, the dimensions are
not earning their place. That is the question this module exists to answer. No arm is
ranked on how many findings it raises: more findings is not a better review.

Run it with::

    uv run python -m review.evals run --arm panel
    uv run python -m review.evals run --arm baseline --repeats 3 --max-usd 5
    uv run python -m review.evals report
    uv run python -m review.evals check      # are the committed results current, and no worse?
    uv run python -m review.evals baseline   # accept the current scores as the ones to hold

Runs are appended to one JSONL file and skipped when already there, so an interrupted run
resumes. A run stops starting new cases once it has spent ``--max-usd``. Scoring happens at
report time from the stored findings. Each row also stores ``case_version``, a hash of the
case's files, labels and the matching rule: after any of those changes the old rows are
stale, ``check`` fails on them and ``run`` runs the case again.

Cases under ``cases-prs/`` are real revisions from this repo's pull requests, labelled
``accepted``, ``changed`` or ``declined``. They have no planted defect; the report gives the
share of runs flagged at the block threshold for each label. Run them with ``run --prs``.

What the numbers do not say: a finding on a defect case that matches no label is counted as
"unmatched", not as false. It may be a real problem nobody labelled. False positives are
measured only on the clean cases, which were written to have nothing worth blocking on.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import datetime
import hashlib
import inspect
import itertools
import json
import re
import shutil
import statistics
import sys
import tempfile
import textwrap
import time
import tomllib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from review.driver import (
    DriverConfig,
    ScanError,
    ScanUsage,
    query_findings,
    run_review,
    sdk_scan,
)
from review.prompts import (
    _DRIVER_MODE_SUFFIX,
    FINDINGS_SCHEMA,
    _scan_task_prompt,
    load_agent_prompt,
)
from review.schemas.models import DIMENSIONS, REPORTER_ID_PREFIX, Reporter
from review.stats import mcnemar_exact, wilson
from review.validation import validate_finding
from telemetry.judge import THRESHOLD, Judge, JudgeError, Question, default_judge, judge

EVAL_DIR = Path(__file__).resolve().parents[2] / "evals" / "review"
CASES_DIR = EVAL_DIR / "cases"
PR_CASES_DIR = EVAL_DIR / "cases-prs"
PR_LABELS = ("accepted", "changed", "declined")
# Left behind by running a fixture's own tests; not part of a case.
_CACHE_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache"}
RESULTS_PATH = EVAL_DIR / "results.jsonl"
README_PATH = EVAL_DIR / "README.md"
# The runs the README's results table is built from. `check` fails when a prompt has changed
# since these were measured, or when the table no longer matches them.
CURRENT_RESULTS = (
    EVAL_DIR / "results-2026-12-24.jsonl",
    EVAL_DIR / "results-2026-12-24-judged.jsonl",
)
# The scores the committed results must not fall below (#198). Written by a person with
# `review.evals baseline`; `check` compares the current results with it and never writes it.
BASELINE_PATH = EVAL_DIR / "baseline.json"
# The margin is the baseline's own 95% interval, so it is wide where the baseline rests on
# few trials: on 2026-12-24 single runs of the baseline arm flagged 4 to 8 of 11 clean cases.
TABLE_START = "<!-- results:start (written by `review.evals report --write-readme`) -->"
TABLE_END = "<!-- results:end -->"
# Cases without a `batch` in case.toml are the first 30, written before any run.
FIRST_BATCH = "2026-12-17"

# Reviewers cite the line that fails or the line that should change; those are rarely more
# than a few lines apart.
LINE_TOLERANCE = 3
ACTIONABLE = {"blocker", "important"}
_IMPACT_RANK = {"blocker": 2, "important": 1}
# The reduced panel: the dimensions with a defect "caught by no other" in the 2026-12-24
# per-dimension table. Changing this tuple changes what `panel-core` rows mean.
CORE_DIMENSIONS = ("correctness", "safety", "testing", "silent-failure")
DEFAULT_MAX_USD = 1.0

_PREFIX_TO_DIMENSION = {
    prefix: Reporter(reporter).value.replace("_", "-")
    for reporter, prefix in REPORTER_ID_PREFIX.items()
}

BASELINE_PROMPT = (
    """You are a senior engineer reviewing code before it merges. Read every file you are
given, and any file they depend on, then report the problems that matter.

Look for: logic errors and wrong results; code that contradicts its own documentation or
stated contract; broken layering between modules; security holes and leaked secrets or
personal data; race conditions; tests that cannot fail; errors that are swallowed or
reported as success; work that grows badly with input size; agent loops without limits or
with unsafe tools; and training data leaking into evaluation.

Report only problems you can point at in the code, with the file, the line range and a
concrete way it goes wrong. Do not report style. If the code is fine, report nothing.

Every finding uses reporter "correctness" and an id of the form CR-001, CR-002, and so on,
whatever kind of problem it is. Use merge_impact "blocker" or "important" for problems that
should stop the merge, and "suggestion" or "nit" for the rest.
"""
    + _DRIVER_MODE_SUFFIX
)


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


@dataclass
class Label:
    """One place where a planted defect can correctly be reported."""

    file: str
    start_line: int
    end_line: int
    dimensions: list[str]
    keywords: list[re.Pattern[str]]
    defect: int  # labels sharing a defect number are alternative locations for one defect
    # The merge impact a reviewer should give this defect: "blocker" or "important".
    severity: str | None = None
    # What a right fix says, and what the tempting wrong one says. A finding is scored on
    # these apart from whether it found the defect.
    fix: list[re.Pattern[str]] = field(default_factory=list)
    wrong_fix: list[re.Pattern[str]] = field(default_factory=list)


@dataclass
class Case:
    id: str
    kind: str  # "defect" | "clean" | "pr"
    root: Path
    files: list[str]
    labels: list[Label] = field(default_factory=list)
    batch: str = FIRST_BATCH
    pr_label: str | None = None  # one of PR_LABELS, for kind "pr"

    @property
    def defects(self) -> set[int]:
        return {label.defect for label in self.labels}


def _case_files(root: Path) -> list[str]:
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and not _CACHE_DIRS & set(p.relative_to(root).parts)
    )


def load_case(case_dir: Path) -> Case:
    """Load one case, resolving each label's anchor text to line numbers.

    Anchors are text, not numbers, so editing a fixture cannot silently move a label. An
    anchor that is missing or ambiguous raises.
    """
    spec = tomllib.loads((case_dir / "case.toml").read_text())
    root = case_dir / "files"
    files = _case_files(root)
    labels: list[Label] = []
    for index, raw in enumerate(spec.get("labels", [])):
        lines = (root / raw["file"]).read_text().splitlines()
        hits = [n for n, line in enumerate(lines, start=1) if raw["anchor"] in line]
        if len(hits) != 1:
            raise ValueError(
                f"{case_dir.name}: anchor {raw['anchor']!r} is on {len(hits)} lines of "
                f"{raw['file']}, expected exactly 1"
            )
        labels.append(
            Label(
                file=raw["file"],
                start_line=hits[0],
                end_line=hits[0] + raw.get("span", 1) - 1,
                dimensions=raw["dimensions"],
                keywords=[re.compile(k, re.IGNORECASE) for k in raw["keywords"]],
                defect=raw.get("same_as", index),
                severity=raw.get("severity"),
                fix=[re.compile(k, re.IGNORECASE) for k in raw.get("fix", [])],
                wrong_fix=[re.compile(k, re.IGNORECASE) for k in raw.get("wrong_fix", [])],
            )
        )
        if labels[-1].severity not in {None, *ACTIONABLE}:
            raise ValueError(f"{case_dir.name}: unknown severity {labels[-1].severity!r}")
        if labels[-1].wrong_fix and not labels[-1].fix:
            raise ValueError(f"{case_dir.name}: a label with wrong_fix needs fix as well")
    if spec["kind"] not in {"defect", "clean"}:
        raise ValueError(f"{case_dir.name}: unknown kind {spec['kind']!r}")
    if (spec["kind"] == "defect") != bool(labels):
        raise ValueError(f"{case_dir.name}: kind {spec['kind']!r} does not fit its labels")
    return Case(case_dir.name, spec["kind"], root, files, labels, spec.get("batch", FIRST_BATCH))


def load_cases(cases_dir: Path = CASES_DIR) -> list[Case]:
    return [load_case(d) for d in sorted(cases_dir.iterdir()) if (d / "case.toml").exists()]


def cited_numbers(cases_dir: Path = CASES_DIR) -> set[int]:
    """Every `#N` named by a `real:` origin. Issues and pull requests share the numbering."""
    cited: set[int] = set()
    for spec_path in cases_dir.glob("*/case.toml"):
        origin = str(tomllib.loads(spec_path.read_text()).get("origin", ""))
        if origin.startswith("real:"):
            cited.update(int(n) for n in re.findall(r"#(\d+)", origin))
    return cited


def load_pr_cases(pr_dir: Path = PR_CASES_DIR, cases_dir: Path = CASES_DIR) -> list[Case]:
    """Load the real-revision cases, refusing any PR a `real:` case was built from.

    A PR is refused when its number, or an issue it closes, is cited: a reviewer prompt
    tuned on that case would be scored on the same code again.
    """
    cited = cited_numbers(cases_dir)
    cases: list[Case] = []
    for case_dir in sorted(pr_dir.glob("*")):
        if not (case_dir / "case.toml").exists():
            continue
        spec = tomllib.loads((case_dir / "case.toml").read_text())
        if spec["label"] not in PR_LABELS:
            raise ValueError(f"{case_dir.name}: unknown label {spec['label']!r}")
        overlap = cited & {spec["pr"], *spec.get("closes", [])}
        if overlap:
            numbers = ", ".join(f"#{n}" for n in sorted(overlap))
            raise ValueError(f"{case_dir.name}: {numbers} is already cited by a real: case")
        root = case_dir / "files"
        cases.append(Case(case_dir.name, "pr", root, _case_files(root), pr_label=spec["label"]))
    return cases


def load_all_cases() -> list[Case]:
    return load_cases() + load_pr_cases()


_PATTERN_FIELDS = {"keywords", "fix", "wrong_fix"}


def _matching_rule() -> str:
    """The code that decides whether a finding matches a label, without docstrings or comments."""
    parts = [str(LINE_TOLERANCE)]
    for function in (_finding_text, matches):
        node = ast.parse(textwrap.dedent(inspect.getsource(function))).body[0]
        if ast.get_docstring(node) is not None:
            node.body = node.body[1:]
        parts.append(ast.unparse(node))
    return "\n".join(parts)


def case_version(case: Case) -> str:
    """Short hash of a case's files, its labels and the matching rule. Stored on each row."""
    spec = {
        "kind": case.kind,
        "pr_label": case.pr_label,
        "labels": [
            {
                name: [p.pattern for p in value] if name in _PATTERN_FIELDS else value
                for name, value in vars(label).items()
            }
            for label in case.labels
        ],
    }
    digest = hashlib.sha256(_matching_rule().encode())
    digest.update(json.dumps(spec, sort_keys=True).encode())
    for name in case.files:
        path = case.root / name
        content = path.read_bytes() if path.is_file() else b""
        digest.update(f"{name}\0{hashlib.sha256(content).hexdigest()}\n".encode())
    return digest.hexdigest()[:12]


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _finding_text(finding: dict) -> str:
    claim = finding.get("claim") or {}
    keys = ("title", "observation", "failure_scenario", "impact")
    return " ".join(str(claim.get(k) or "") for k in keys)


def matches(finding: dict, label: Label) -> bool:
    """True when the finding names the label's file and lines and describes its defect.

    Location alone would credit any complaint about the right line; keywords alone would
    credit a vague description of the wrong one. A finding that cites the file but gives no
    line numbers is judged on its text.
    """
    for loc in (finding.get("location") or {}).get("files") or []:
        path = str(loc.get("path") or "")
        if path != label.file and not path.endswith("/" + label.file):
            continue
        start = loc.get("start_line")
        if start is not None:
            end = loc.get("end_line") or start
            if end < label.start_line - LINE_TOLERANCE or start > label.end_line + LINE_TOLERANCE:
                continue
        text = _finding_text(finding)
        return any(k.search(text) for k in label.keywords)
    return False


def impact(finding: dict) -> str:
    return str((finding.get("severity") or {}).get("merge_impact") or "")


def dimension_of(finding: dict) -> str:
    return _PREFIX_TO_DIMENSION.get(str(finding.get("id", "")).split("-")[0], "unknown")


def caught(case: Case, findings: list[dict]) -> set[int]:
    """Defect numbers of `case` that at least one finding matches."""
    return {label.defect for label in case.labels if any(matches(f, label) for f in findings)}


def _matching(case: Case, defect: int, findings: list[dict]) -> list[tuple[dict, Label]]:
    return [
        (f, label)
        for label in case.labels
        if label.defect == defect
        for f in findings
        if matches(f, label)
    ]


def severity_agrees(case: Case, defect: int, findings: list[dict]) -> bool | None:
    """Did the reviewer give a caught defect its labelled severity?

    The reviewer's severity is the highest merge impact among the findings that match the
    defect. None when the defect has no labelled severity or was not caught.
    """
    hits = _matching(case, defect, findings)
    wanted = next((label.severity for _, label in hits if label.severity), None)
    if wanted is None:
        return None
    given = max((impact(f) for f, _ in hits), key=lambda i: _IMPACT_RANK.get(i, 0))
    return given == wanted


def fix_verdict(case: Case, defect: int, findings: list[dict]) -> str | None:
    """How the findings that caught a defect propose to fix it: right, wrong or none.

    A finding states the right fix when its text matches a `fix` pattern, and the wrong one
    when it matches a `wrong_fix` pattern and no `fix` pattern (naming the wrong fix to
    rule it out is not proposing it). Any finding with the wrong fix makes the verdict
    "wrong". None when the defect has no fix patterns or was not caught.

    The finding schema has no field for a fix, so this reads the claim text, and "none"
    means no fix was recognised there, not that the reviewer had none.
    """
    verdicts = set()
    for finding, label in _matching(case, defect, findings):
        if not label.fix:
            continue
        text = _finding_text(finding)
        if any(k.search(text) for k in label.fix):
            verdicts.add("right")
        elif any(k.search(text) for k in label.wrong_fix):
            verdicts.add("wrong")
        else:
            verdicts.add("none")
    for verdict in ("wrong", "right", "none"):
        if verdict in verdicts:
            return verdict
    return None


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def _config(repo: Path, scratch: Path, files: list[str], model: str) -> DriverConfig:
    return DriverConfig(
        repo=repo,
        files=files,
        reviews_dir=scratch / "reviews",
        findings_path=scratch / "findings.jsonl",
        save_sweep=False,
        static_analysis=False,
        model=model,
    )


def _run_panel(config: DriverConfig) -> dict:
    raw: list[dict] = []

    async def recording_scan(dimension, files, cfg):
        result = await sdk_scan(dimension, files, cfg)
        if not isinstance(result, ScanError):
            raw.extend(f for f in result if validate_finding(f)[0])
        return result

    result = run_review(config, scan_fn=recording_scan)
    return {
        "findings": [f.model_dump(mode="json") for f in result.findings],
        "raw": raw,
        "dimensions": sorted(
            {u.dimension for u in config.usage} | {e.dimension for e in result.errors}
        ),
        "errors": [asdict(e) for e in result.errors],
    }


def _run_baseline(config: DriverConfig) -> dict:
    prompt = _scan_task_prompt("general review", config.files, config.repo)
    result = asyncio.run(query_findings("baseline", BASELINE_PROMPT, prompt, config))
    if isinstance(result, ScanError):
        return {"findings": [], "raw": [], "dimensions": ["baseline"], "errors": [asdict(result)]}
    valid = [f for f in result if validate_finding(f)[0]]
    errors = []
    if len(valid) < len(result):
        detail = f"{len(result) - len(valid)} of {len(result)} findings invalid"
        errors = [asdict(ScanError("baseline", "validation_error", detail))]
    return {"findings": valid, "raw": valid, "dimensions": ["baseline"], "errors": errors}


def _run_panel_core(config: DriverConfig) -> dict:
    config.only_dimensions = frozenset(CORE_DIMENSIONS)
    return _run_panel(config)


_ARMS = {"panel": _run_panel, "panel-core": _run_panel_core, "baseline": _run_baseline}


def prompt_version(arm: str) -> str:
    """Short hash of every prompt and the output schema an arm uses.

    The panel's hash covers all dimensions, whichever ones a case activates, so one edited
    checklist changes it. The reduced panel's covers `CORE_DIMENSIONS` only. Stored on each
    row; `check` compares it with the prompts on disk.
    """
    digest = hashlib.sha256(json.dumps(FINDINGS_SCHEMA, sort_keys=True).encode())
    if arm == "baseline":
        digest.update(BASELINE_PROMPT.encode())
    else:
        config = DriverConfig(repo=EVAL_DIR, files=[])
        names = CORE_DIMENSIONS if arm == "panel-core" else [d.name for d in DIMENSIONS]
        for dimension in sorted(names):
            digest.update(
                load_agent_prompt(dimension, config.agents_dir, config.skills_dir).encode()
            )
    return digest.hexdigest()[:12]


_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def _token_total(usage: list[ScanUsage], key: str) -> int | None:
    """Sum of the queries that reported it, or None when none did."""
    counts = [n for u in usage if (n := getattr(u, key)) is not None]
    return sum(counts) if counts else None


def run_one(case: Case, arm: str, repeat: int, model: str) -> dict:
    """Run one arm on one case, in a temp copy that gives away neither the case id nor labels."""
    with tempfile.TemporaryDirectory(prefix="review-") as tmp:
        scratch = Path(tmp).resolve()
        repo = scratch / "project"
        shutil.copytree(case.root, repo)
        config = _config(repo, scratch, case.files, model)
        started = datetime.datetime.now(tz=datetime.UTC)
        outcome = _ARMS[arm](config)
        elapsed = (datetime.datetime.now(tz=datetime.UTC) - started).total_seconds()
        row = {
            "case": case.id,
            "arm": arm,
            "repeat": repeat,
            "model": model,
            "prompt_version": prompt_version(arm),
            "case_version": case_version(case),
            "started": started.isoformat(timespec="seconds"),
            "seconds": round(elapsed, 1),
            "cost_usd": sum(u.cost_usd or 0.0 for u in config.usage),
            "queries": len(config.usage),
            "queries_unpriced": sum(u.unpriced for u in config.usage),
            **{key: _token_total(config.usage, key) for key in _TOKEN_KEYS},
            **outcome,
        }
        # Absolute temp paths are noise in a committed file.
        return json.loads(json.dumps(row).replace(f"{repo}/", ""))


def read_rows(path: Path) -> list[dict]:
    """The stored rows. A case run again replaces its earlier row for the same arm and run."""
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return list({(r["case"], r["arm"], r["repeat"], r["model"]): r for r in rows}.values())


def _run_key(row: dict, arm: str) -> tuple:
    return (row["case"], arm, row["repeat"], row["model"], row.get("case_version"))


def run(
    cases: list[Case],
    arm: str,
    repeats: int,
    model: str,
    path: Path,
    workers: int,
    max_usd: float = DEFAULT_MAX_USD,
) -> list[dict]:
    """Run every missing (case, repeat) of one arm, appending each row as it finishes.

    No case starts once `max_usd` is spent. Cases already running finish, so the total can
    go over by up to `workers` cases.
    """
    have = {_run_key(r, r["arm"]) for r in read_rows(path)}
    versions = {case.id: case_version(case) for case in cases}
    todo = [
        (case, n)
        for n in range(1, repeats + 1)
        for case in cases
        if (case.id, arm, n, model, versions[case.id]) not in have
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    spent: list[float] = []
    skipped: list[str] = []

    def job(case: Case, repeat: int) -> dict | None:
        if sum(spent) >= max_usd:
            skipped.append(case.id)
            return None
        row = run_one(case, arm, repeat, model)
        spent.append(row["cost_usd"])
        return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(lambda item: job(*item), todo):
            if row is None:
                continue
            if len(row["errors"]) >= len(row["dimensions"]):
                # Nothing ran (usage limit, no CLI). Not stored, so the next run retries it.
                print(f"[eval] {arm} {row['case']} failed: {row['errors']}", file=sys.stderr)
                continue
            with path.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
            rows.append(row)
            print(
                f"[eval] {len(rows)}/{len(todo)} {arm} {row['case']} #{row['repeat']}: "
                f"{len(row['findings'])} findings, {len(row['errors'])} errors, "
                f"${row['cost_usd']:.3f}, {row['seconds']}s",
                file=sys.stderr,
            )
    print(f"[eval] {arm}: spent ${sum(spent):.2f} of ${max_usd:.2f}", file=sys.stderr)
    if skipped:
        print(
            f"[eval] {len(skipped)} of {len(todo)} runs not started, limit reached. "
            "Run again to continue, or raise --max-usd.",
            file=sys.stderr,
        )
    return rows


# ---------------------------------------------------------------------------
# Judge: a second reading of each blocker/important finding (no reviewer calls)
# ---------------------------------------------------------------------------

JUDGE_ARM_SUFFIX = "+judge"

JUDGE_QUESTION = Question(
    "A code reviewer reported the finding below against the code shown. Is the defect it "
    "describes really present in that code, and worth fixing before merge?",
    {
        "yes": "the code shown has this defect, at or near the reported place, and it "
        "would cause wrong behaviour, data loss, a security hole or an outage",
        "no": "the defect is not in the code shown, the finding misreads the code, or it "
        "is a preference, a hypothetical or a missing nicety, not a defect",
    },
)


def _judge_evidence(case: Case, finding: dict) -> str:
    """The finding first, then the case's files, so truncation never cuts the finding."""
    spot = (finding.get("location", {}).get("files") or [{}])[0]
    claim = finding.get("claim", {})
    head = (
        f"Finding at {spot.get('path', '?')}:{spot.get('start_line', '?')}\n"
        f"Title: {claim.get('title', '')}\nObservation: {claim.get('observation', '')}\n"
    )
    code = "\n".join(f"--- {name} ---\n{(case.root / name).read_text()}" for name in case.files)
    return f"{head}\n{code}"


def judge_row(case: Case, row: dict, backend: Judge, threshold: float = THRESHOLD) -> dict:
    """Drop the blocker/important findings the judge does not back; keep everything else.

    A finding the judge could not answer stays: an unanswered question is not a "no".
    """
    kept: list[dict] = []
    judged: list[dict] = []
    started = time.monotonic()
    for finding in row["findings"]:
        if impact(finding) not in ACTIONABLE:
            kept.append(finding)
            continue
        try:
            answer = judge(backend, _judge_evidence(case, finding), JUDGE_QUESTION)
        except JudgeError as exc:
            kept.append(finding)
            judged.append({"id": finding.get("id"), "error": str(exc)[:200]})
            continue
        yes = answer.probabilities["yes"]
        judged.append({"id": finding.get("id"), "yes": yes, "kept": yes >= threshold})
        if yes >= threshold:
            kept.append(finding)
    return {
        **{k: v for k, v in row.items() if k != "raw"},
        "arm": row["arm"] + JUDGE_ARM_SUFFIX,
        "findings": kept,
        "judged": judged,
        "judge": backend.label,
        "judge_threshold": threshold,
        "seconds": round(row["seconds"] + time.monotonic() - started, 1),
    }


def judge_stored(
    cases: list[Case],
    source: Path,
    out: Path,
    workers: int,
    backend: Judge | None = None,
    threshold: float = THRESHOLD,
) -> list[dict]:
    """Judge every stored row of `source` not yet in `out`, appending each as it finishes."""
    index = {c.id: c for c in cases}
    have = {_run_key(r, r["arm"]) for r in read_rows(out)}
    versions = {c.id: case_version(c) for c in cases}
    # A row measured on an older version of its case is not judged against the new files.
    todo = [
        r
        for r in read_rows(source)
        if r["case"] in index
        and not r["arm"].endswith(JUDGE_ARM_SUFFIX)
        and r.get("case_version", versions[r["case"]]) == versions[r["case"]]
        and _run_key(r, r["arm"] + JUDGE_ARM_SUFFIX) not in have
    ]
    backend = backend or default_judge()
    out.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(lambda r: judge_row(index[r["case"]], r, backend, threshold), todo):
            with out.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
            rows.append(row)
            dropped = sum(1 for j in row["judged"] if j.get("kept") is False)
            failed = sum(1 for j in row["judged"] if "error" in j)
            print(
                f"[eval] {len(rows)}/{len(todo)} {row['arm']} {row['case']} #{row['repeat']}: "
                f"{len(row['judged'])} judged, {dropped} dropped, {failed} unanswered",
                file=sys.stderr,
            )
    return rows


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def rethreshold(row: dict, judged_row: dict, threshold: float) -> dict:
    """The findings `judge_row` would have kept at another threshold, from the stored
    probabilities. `judged_row["judged"]` lists the row's blocker/important findings in order."""
    verdicts = iter(judged_row["judged"])
    kept = []
    for finding in row["findings"]:
        if impact(finding) not in ACTIONABLE:
            kept.append(finding)
            continue
        yes = next(verdicts).get("yes")
        if yes is None or yes >= threshold:
            kept.append(finding)
    return {**judged_row, "findings": kept, "judge_threshold": threshold}


def render_sweep(
    cases: list[Case], rows: list[dict], judged_rows: list[dict], thresholds: list[float]
) -> str:
    """One line per threshold: what the judged arm would catch and flag. No model calls."""
    index = {c.id: c for c in cases}
    source = {(r["case"], r["repeat"], r["model"]): r for r in rows}
    pairs = [(source[(j["case"], j["repeat"], j["model"])], j) for j in judged_rows]
    lines = [
        "| Threshold | Defects caught | Clean cases flagged | False alarms | Findings kept |",
        "|---|---|---|---|---|",
    ]
    for threshold in thresholds:
        swept = [rethreshold(row, judged, threshold) for row, judged in pairs]
        s = summarise(index, swept)
        kept = sum(impact(f) in ACTIONABLE for r in swept for f in r["findings"])
        lines.append(
            f"| {threshold:.2f} | {s['caught_actionable']}/{s['defects']} "
            f"| {s['clean_flagged']}/{s['clean_runs']} | {s['clean_actionable']} | {kept} |"
        )
    return "\n".join(lines)


def _pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.0f}%)" if whole else "n/a"


def summarise(cases: dict[str, Case], rows: list[dict]) -> dict:
    """Score a set of rows. Counts are per run, so three repeats give three chances."""
    total = hit = hit_actionable = clean_runs = clean_flagged = clean_actionable = 0
    unmatched = matched = 0
    severity_labelled = severity_agreed = 0
    fixes = {"right": 0, "wrong": 0, "none": 0}
    # The same counts over rows where every reviewer answered.
    usable = dict.fromkeys(("runs", "defects", "caught", "clean_runs", "clean_flagged"), 0)
    for row in rows:
        case = cases[row["case"]]
        complete = not row["errors"]
        usable["runs"] += complete
        findings = [f for f in row["findings"] if impact(f) != "question"]
        actionable = [f for f in findings if impact(f) in ACTIONABLE]
        if case.kind == "clean":
            clean_runs += 1
            clean_flagged += bool(actionable)
            clean_actionable += len(actionable)
            usable["clean_runs"] += complete
            usable["clean_flagged"] += complete and bool(actionable)
            continue
        if complete:
            usable["defects"] += len(case.defects)
            usable["caught"] += len(caught(case, actionable))
        total += len(case.defects)
        hit += len(caught(case, findings))
        hit_actionable += len(caught(case, actionable))
        hits = sum(any(matches(f, label) for label in case.labels) for f in actionable)
        matched += hits
        unmatched += len(actionable) - hits
        for defect in case.defects:
            agrees = severity_agrees(case, defect, findings)
            if agrees is not None:
                severity_labelled += 1
                severity_agreed += agrees
            verdict = fix_verdict(case, defect, findings)
            if verdict is not None:
                fixes[verdict] += 1
    n = len(rows)
    return {
        "runs": n,
        "defects": total,
        "caught": hit,
        "caught_actionable": hit_actionable,
        "clean_runs": clean_runs,
        "clean_flagged": clean_flagged,
        "clean_actionable": clean_actionable,
        "unmatched_actionable": unmatched,
        "matched_actionable": matched,
        "severity_labelled": severity_labelled,
        "severity_agreed": severity_agreed,
        "fix_right": fixes["right"],
        "fix_wrong": fixes["wrong"],
        "fix_none": fixes["none"],
        "errors": sum(len(r["errors"]) for r in rows),
        "usable": usable["runs"],
        "usable_defects": usable["defects"],
        "usable_caught": usable["caught"],
        "usable_clean_runs": usable["clean_runs"],
        "usable_clean_flagged": usable["clean_flagged"],
        # Rows from before 2026-12-26 do not say, and count as none.
        "unpriced_queries": sum(r.get("queries_unpriced", 0) for r in rows),
        "cost_per_case": sum(r["cost_usd"] for r in rows) / n if n else 0.0,
        "seconds_per_case": sum(r["seconds"] for r in rows) / n if n else 0.0,
    }


def union_rows(rows: list[dict]) -> list[dict]:
    """Merge repeats of each case into one row: what N runs find together, at N times the cost."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["case"]].append(row)
    return [
        {
            **group[0],
            "findings": [f for r in group for f in r["findings"]],
            "errors": [e for r in group for e in r["errors"]],
            "cost_usd": sum(r["cost_usd"] for r in group),
            "queries_unpriced": sum(r.get("queries_unpriced", 0) for r in group),
            "seconds": max(r["seconds"] for r in group),
        }
        for group in grouped.values()
    ]


def _span(values: list[int]) -> str:
    """Lowest to highest across runs, with the mean when they differ."""
    if min(values) == max(values):
        return str(values[0])
    return f"{min(values)} to {max(values)} (mean {statistics.fmean(values):.1f})"


def variance(cases: dict[str, Case], rows: list[dict]) -> dict | None:
    """How much one arm's score moves between repeats, or None with fewer than two.

    Only repeats that cover every case the arm ran count: a repeat of two cases says nothing
    about the spread of a whole run.
    """
    by_repeat: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        by_repeat[row["repeat"]].append(row)
    full = max(len({r["case"] for r in group}) for group in by_repeat.values())
    runs = [group for group in by_repeat.values() if len({r["case"] for r in group}) == full]
    if len(runs) < 2:
        return None
    scores = [summarise(cases, group) for group in runs]
    times_caught: dict[tuple[str, int], int] = defaultdict(int)
    for group in runs:
        for row in group:
            case = cases[row["case"]]
            hits = caught(case, [f for f in row["findings"] if impact(f) in ACTIONABLE])
            for defect in case.defects:
                times_caught[(case.id, defect)] += defect in hits
    return {
        "runs": len(runs),
        "cases": full,
        "defects": scores[0]["defects"],
        "caught": [s["caught_actionable"] for s in scores],
        "false_alarms": [s["clean_actionable"] for s in scores],
        "clean_flagged": [s["clean_flagged"] for s in scores],
        "clean_runs": scores[0]["clean_runs"],
        "always": sum(n == len(runs) for n in times_caught.values()),
        "sometimes": sorted(k[0] for k, n in times_caught.items() if 0 < n < len(runs)),
        "never": sorted(k[0] for k, n in times_caught.items() if n == 0),
    }


def by_dimension(cases: dict[str, Case], rows: list[dict]) -> dict[str, dict]:
    """What each dimension found by itself, from findings before dedup.

    ``only`` counts defects no other dimension caught in that run: what dropping this
    dimension would have lost.
    """
    stats: dict[str, dict] = defaultdict(
        lambda: {"runs": 0, "owned": 0, "owned_caught": 0, "caught": 0, "only": 0, "clean": 0}
    )
    for row in rows:
        case = cases[row["case"]]
        per_dim: dict[str, list[dict]] = defaultdict(list)
        for f in row["raw"]:
            if impact(f) != "question":
                per_dim[dimension_of(f)].append(f)
        hits = {dim: caught(case, fs) for dim, fs in per_dim.items()}
        owned: dict[str, set[int]] = defaultdict(set)
        for label in case.labels:
            for dim in label.dimensions:
                owned[dim].add(label.defect)
        for dim in row["dimensions"]:
            s = stats[dim]
            mine = hits.get(dim, set())
            others = set().union(*(h for d, h in hits.items() if d != dim))
            s["runs"] += 1
            s["owned"] += len(owned[dim])
            s["owned_caught"] += len(owned[dim] & mine)
            s["caught"] += len(mine)
            s["only"] += len(mine - others)
            if case.kind == "clean":
                s["clean"] += sum(impact(f) in ACTIONABLE for f in per_dim.get(dim, []))
    return dict(stats)


def _arm_row(name: str, s: dict) -> str:
    # A cost that leaves queries out is a floor, not the cost.
    unpriced = s["unpriced_queries"]
    flag = f" (at least; {unpriced} unpriced queries)" if unpriced else ""
    return (
        f"| {name} | {_pct(s['caught'], s['defects'])} "
        f"| {_pct(s['caught_actionable'], s['defects'])} "
        f"| {_pct(s['clean_flagged'], s['clean_runs'])} | {s['clean_actionable']} "
        f"| {s['unmatched_actionable']} | {s['errors']} "
        f"| ${s['cost_per_case']:.3f}{flag} | {s['seconds_per_case']:.0f}s |"
    )


def _of_arm(rows: list[dict], arm: str, model: str) -> list[dict]:
    return [r for r in rows if (r["arm"], r["model"]) == (arm, model)]


def _arms_table(index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]) -> list[str]:
    out = [
        (
            "| Arm | Defects caught | Caught as blocker/important | Clean cases flagged "
            "| False alarms | Unmatched | Errors | Cost/case | Time/case |"
        ),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for arm, model in arms:
        mine = _of_arm(rows, arm, model)
        repeats = len({r["repeat"] for r in mine})
        out.append(_arm_row(_arm_name(arm, model, repeats), summarise(index, mine)))
        if repeats > 1:
            merged = summarise(index, union_rows(mine))
            out.append(_arm_row(f"{arm} ({model}, {repeats} runs combined)", merged))
    return out


def _arm_name(arm: str, model: str, repeats: int) -> str:
    per_run = "1 run" if repeats == 1 else f"per run, {repeats} runs"
    return f"{arm} ({model}, {per_run})"


def _usable_table(
    index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]
) -> list[str]:
    """The two rates with rows that had a reviewer error left out, and how many that was."""
    out = [
        "",
        (
            "| Arm | Usable runs | Rows lost | Caught as blocker/important, usable rows "
            "| Clean cases flagged, usable rows |"
        ),
        "|---|---|---|---|---|",
    ]
    for arm, model in arms:
        mine = _of_arm(rows, arm, model)
        s = summarise(index, mine)
        out.append(
            f"| {_arm_name(arm, model, len({r['repeat'] for r in mine}))} "
            f"| usable {s['usable']}/{s['runs']} | {s['runs'] - s['usable']} "
            f"| {_pct(s['usable_caught'], s['usable_defects'])} "
            f"| {_pct(s['usable_clean_flagged'], s['usable_clean_runs'])} |"
        )
    return out


def _pr_table(index: dict[str, Case], rows: list[dict]) -> list[str]:
    """Per outcome of a real revision and arm: the share of runs that would have blocked it."""
    if not rows:
        return []
    out = [
        "",
        (
            "| PR outcome | Arm | Cases | Flagged at the block threshold, all runs "
            "| Flagged, usable runs |"
        ),
        "|---|---|---|---|---|",
    ]
    for label in PR_LABELS:
        labelled = [r for r in rows if index[r["case"]].pr_label == label]
        for arm, model in sorted({(r["arm"], r["model"]) for r in labelled}, reverse=True):
            mine = _of_arm(labelled, arm, model)
            flagged = [any(impact(f) in ACTIONABLE for f in r["findings"]) for r in mine]
            usable = [hit for hit, r in zip(flagged, mine, strict=True) if not r["errors"]]
            out.append(
                f"| {label} | {arm} ({model}) | {len({r['case'] for r in mine})} "
                f"| {_pct(sum(flagged), len(flagged))} | {_pct(sum(usable), len(usable))} |"
            )
    return out


def _precision(s: dict) -> str:
    """Share of blocker/important findings that are right, as a range.

    The low end counts every unmatched finding on a defect case as wrong, the high end
    leaves them out. Nobody has sorted the unmatched ones, so the truth is in between.
    """
    right, wrong = s["matched_actionable"], s["clean_actionable"]
    if not right + wrong:
        return "n/a"
    low = 100 * right / (right + wrong + s["unmatched_actionable"])
    high = 100 * right / (right + wrong)
    return f"{low:.0f}%" if round(low) == round(high) else f"{low:.0f}% to {high:.0f}%"


def _quality_table(
    index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]
) -> list[str]:
    """Per arm: are its findings right, at the right severity, with a fix that works?

    Recall, the false-alarm rate on clean cases and cost per case are in the arms table.
    Finding count is not a column in either: no arm is ranked on it.
    """
    out = [
        "",
        (
            "| Arm | Precision of blocker/important findings | Severity as labelled "
            "| Fix right | Fix wrong | No fix stated |"
        ),
        "|---|---|---|---|---|---|",
    ]
    for arm, model in arms:
        mine = _of_arm(rows, arm, model)
        s = summarise(index, mine)
        fixes = s["fix_right"] + s["fix_wrong"] + s["fix_none"]
        cells = (
            [str(s[k]) for k in ("fix_right", "fix_wrong", "fix_none")] if fixes else ["n/a"] * 3
        )
        out.append(
            f"| {_arm_name(arm, model, len({r['repeat'] for r in mine}))} | {_precision(s)} "
            f"| {_pct(s['severity_agreed'], s['severity_labelled'])} | " + " | ".join(cells) + " |"
        )
    return out


def _with_interval(part: int, whole: int) -> str:
    """A count, its rate and the Wilson 95% interval of the rate."""
    bounds = wilson(part, whole)
    if bounds is None:
        return "n/a"
    low, high = (round(100 * b) for b in bounds)
    return f"{part}/{whole} ({100 * part / whole:.0f}%, {low}% to {high}%)"


def _interval_table(
    index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]
) -> list[str]:
    """The two rates each arm is compared on, with a 95% interval.

    Every run of every case is one trial. Repeats of a case are not independent, so with
    more than one run the true interval is wider than the one shown.
    """
    out = [
        "",
        "| Arm | Caught as blocker/important (95% interval) | Clean cases flagged (95% interval) |",
        "|---|---|---|",
    ]
    for arm, model in arms:
        mine = _of_arm(rows, arm, model)
        s = summarise(index, mine)
        out.append(
            f"| {_arm_name(arm, model, len({r['repeat'] for r in mine}))} "
            f"| {_with_interval(s['caught_actionable'], s['defects'])} "
            f"| {_with_interval(s['clean_flagged'], s['clean_runs'])} |"
        )
    return out


def _actionable_catches(index: dict[str, Case], rows: list[dict]) -> dict[tuple, bool]:
    """(case, repeat, defect) to whether that run caught the defect as blocker/important."""
    out: dict[tuple, bool] = {}
    for row in rows:
        case = index[row["case"]]
        hits = caught(case, [f for f in row["findings"] if impact(f) in ACTIONABLE])
        for defect in case.defects:
            out[(case.id, row["repeat"], defect)] = defect in hits
    return out


def paired(index: dict[str, Case], rows_a: list[dict], rows_b: list[dict]) -> dict:
    """Two arms on the defects both ran: who caught what the other missed, and the exact
    McNemar p-value for that split.

    A pair is one labelled defect in one run of one case, present in both arms. Defects
    both arms caught or both missed say nothing about the difference and are only counted.
    """
    a, b = _actionable_catches(index, rows_a), _actionable_catches(index, rows_b)
    shared = sorted(a.keys() & b.keys())
    only_a = sum(a[k] and not b[k] for k in shared)
    only_b = sum(b[k] and not a[k] for k in shared)
    return {
        "pairs": len(shared),
        "both": sum(a[k] and b[k] for k in shared),
        "neither": sum(not a[k] and not b[k] for k in shared),
        "only_a": only_a,
        "only_b": only_b,
        "p": mcnemar_exact(only_a, only_b),
    }


def _paired_table(
    index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]
) -> list[str]:
    out = [
        "",
        (
            "| Arm A | Arm B | Defects both ran | Both caught | Only A caught | Only B caught "
            "| Neither | Exact McNemar p |"
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    for (arm_a, model_a), (arm_b, model_b) in itertools.combinations(arms, 2):
        rows_a, rows_b = _of_arm(rows, arm_a, model_a), _of_arm(rows, arm_b, model_b)
        complete_a = [r for r in rows_a if not r["errors"]]
        complete_b = [r for r in rows_b if not r["errors"]]
        compared = [("", rows_a, rows_b)]
        if len(complete_a) < len(rows_a) or len(complete_b) < len(rows_b):
            compared.append((", usable rows", complete_a, complete_b))
        for note, side_a, side_b in compared:
            r = paired(index, side_a, side_b)
            if not r["pairs"]:
                continue
            out.append(
                f"| {arm_a} ({model_a}){note} | {arm_b} ({model_b}){note} | {r['pairs']} "
                f"| {r['both']} | {r['only_a']} | {r['only_b']} | {r['neither']} "
                f"| {r['p']:.2f} |"
            )
    return out if len(out) > 3 else []


def _variance_table(
    index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]
) -> list[str]:
    spreads = [(arm, variance(index, _of_arm(rows, arm, model))) for arm, model in arms]
    spreads = [(arm, v) for arm, v in spreads if v]
    if not spreads:
        return []
    out = [
        "",
        (
            "| Arm | Full runs | Caught as blocker/important, per run | Clean cases flagged, "
            "per run | False alarms, per run | Caught in every run | In some runs | In none |"
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    for arm, v in spreads:
        some = f"{len(v['sometimes'])} ({', '.join(v['sometimes'])})" if v["sometimes"] else "0"
        none = f"{len(v['never'])} ({', '.join(v['never'])})" if v["never"] else "0"
        out.append(
            f"| {arm} | {v['runs']} x {v['cases']} cases | {_span(v['caught'])} of "
            f"{v['defects']} | {_span(v['clean_flagged'])} of {v['clean_runs']} "
            f"| {_span(v['false_alarms'])} | {v['always']} | {some} | {none} |"
        )
    return out


def _batch_table(
    cases: list[Case], index: dict[str, Case], rows: list[dict], arms: list[tuple[str, str]]
) -> list[str]:
    batches = sorted({c.batch for c in cases})
    if len(batches) < 2:
        return []
    out = [
        "",
        "| Cases added | Arm | Caught as blocker/important | Clean cases flagged | False alarms |",
        "|---|---|---|---|---|",
    ]
    for batch in batches:
        for arm, model in arms:
            mine = [r for r in _of_arm(rows, arm, model) if index[r["case"]].batch == batch]
            if not mine:
                continue
            s = summarise(index, mine)
            out.append(
                f"| {batch} | {arm} | {_pct(s['caught_actionable'], s['defects'])} "
                f"| {_pct(s['clean_flagged'], s['clean_runs'])} | {s['clean_actionable']} |"
            )
    return out


def _dimension_table(index: dict[str, Case], rows: list[dict]) -> list[str]:
    panel = [r for r in rows if r["arm"] == "panel"]
    if not panel:
        return []
    out = [
        "",
        (
            "| Dimension | Runs | Own defects caught | All defects caught | Caught by no other "
            "| False alarms on clean |"
        ),
        "|---|---|---|---|---|---|",
    ]
    stats = by_dimension(index, panel)
    for dim, s in sorted(stats.items(), key=lambda kv: (-kv[1]["only"], -kv[1]["caught"])):
        own = _pct(s["owned_caught"], s["owned"])
        out.append(f"| {dim} | {s['runs']} | {own} | {s['caught']} | {s['only']} | {s['clean']} |")
    return out


def _case_table(cases: list[Case], rows: list[dict], arms: list[tuple[str, str]]) -> list[str]:
    out = ["", "| Defect case | " + " | ".join(a for a, _ in arms) + " |"]
    out.append("|---|" + "---|" * len(arms))
    for case in cases:
        if case.kind != "defect":
            continue
        cells = []
        for arm, model in arms:
            runs = [r for r in _of_arm(rows, arm, model) if r["case"] == case.id]
            got = sum(
                len(caught(case, [f for f in r["findings"] if impact(f) != "question"]))
                for r in runs
            )
            cells.append(f"{got}/{len(runs) * len(case.defects)}" if runs else "not run")
        out.append(f"| {case.id} | " + " | ".join(cells) + " |")
    return out


def render_report(cases: list[Case], rows: list[dict]) -> str:
    """Render the results as markdown, one table per question."""
    index = {c.id: c for c in cases}
    rows = [r for r in rows if r["case"] in index]
    # Real revisions have no planted defect, so they stay out of every other table.
    revisions = [r for r in rows if index[r["case"]].kind == "pr"]
    rows = [r for r in rows if index[r["case"]].kind != "pr"]
    cases = [c for c in cases if c.kind != "pr"]
    arms = sorted({(r["arm"], r["model"]) for r in rows}, reverse=True)
    out = (
        _arms_table(index, rows, arms)
        + _usable_table(index, rows, arms)
        + _quality_table(index, rows, arms)
        + _interval_table(index, rows, arms)
        + _paired_table(index, rows, arms)
        + _variance_table(index, rows, arms)
        + _batch_table(cases, index, rows, arms)
        + _dimension_table(index, rows)
        + _case_table(cases, rows, arms)
        + _pr_table(index, revisions)
    )
    return "\n".join(out) + "\n"


def readme_table(text: str) -> str | None:
    """The generated results block of the README, or None when the markers are missing."""
    if TABLE_START not in text or TABLE_END not in text:
        return None
    return text.split(TABLE_START, 1)[1].split(TABLE_END, 1)[0].strip()


def write_readme_table(report: str, path: Path = README_PATH) -> None:
    text = path.read_text()
    if readme_table(text) is None:
        raise ValueError(f"{path} has no results markers")
    head, rest = text.split(TABLE_START, 1)
    path.write_text(
        f"{head}{TABLE_START}\n{report.strip()}\n{TABLE_END}{rest.split(TABLE_END, 1)[1]}"
    )


def scores(cases: list[Case], rows: list[dict]) -> dict[str, dict[str, int]]:
    """Per arm and model, the counts behind the two gated rates."""
    index = {c.id: c for c in cases}
    rows = [r for r in rows if r["case"] in index and index[r["case"]].kind != "pr"]
    out: dict[str, dict[str, int]] = {}
    for arm, model in sorted({(r["arm"], r["model"]) for r in rows}):
        s = summarise(index, _of_arm(rows, arm, model))
        out[f"{arm} ({model})"] = {
            key: s[key] for key in ("caught_actionable", "defects", "clean_flagged", "clean_runs")
        }
    return out


def write_baseline(
    cases: list[Case],
    results: tuple[Path, ...] = CURRENT_RESULTS,
    path: Path = BASELINE_PATH,
) -> dict:
    """Record the current results as the scores later results are held to."""
    rows = [row for source in results for row in read_rows(source)]
    data = {"measured_from": [p.name for p in results], "arms": scores(cases, rows)}
    path.write_text(json.dumps(data, indent=2) + "\n")
    return data


def gate(baseline: dict[str, dict[str, int]], current: dict[str, dict[str, int]]) -> list[str]:
    """Where *current* scores are worse than *baseline* by more than its noise.

    Worse is a share of defects caught as blocker/important below the baseline's Wilson 95%
    interval, or a share of clean cases flagged above it. An arm on one side only is a
    problem too: a baseline nobody measures against, or a result nothing holds to account.
    A rate with no trials on either side is not compared.
    """
    problems = []
    for arm in sorted(baseline.keys() - current.keys()):
        problems.append(f"{arm}: in the baseline, but the results have no rows for it.")
    for arm in sorted(current.keys() - baseline.keys()):
        problems.append(f"{arm}: no baseline. Run `review.evals baseline` and commit it.")
    for arm in sorted(baseline.keys() & current.keys()):
        was, now = baseline[arm], current[arm]
        for part, whole, name, higher_is_worse in (
            ("caught_actionable", "defects", "defects caught as blocker/important", False),
            ("clean_flagged", "clean_runs", "clean cases flagged", True),
        ):
            bounds = wilson(was[part], was[whole])
            if bounds is None or not now[whole]:
                continue
            rate = now[part] / now[whole]
            if rate > bounds[1] if higher_is_worse else rate < bounds[0]:
                limit = bounds[1] if higher_is_worse else bounds[0]
                problems.append(
                    f"{arm}: {name} is {_pct(now[part], now[whole])}, outside the baseline's "
                    f"{_pct(was[part], was[whole])} ({'at most' if higher_is_worse else 'at least'} "
                    f"{100 * limit:.0f}% at 95%). Fix the regression, or accept it with "
                    "`review.evals baseline`."
                )
    return problems


def check(
    cases: list[Case],
    results: tuple[Path, ...] = CURRENT_RESULTS,
    readme: Path = README_PATH,
    baseline: Path = BASELINE_PATH,
) -> list[str]:
    """Reasons the committed results can no longer be trusted; empty when they can.

    A reviewer prompt may change only together with a new run: the hash stored on each row
    must be the hash of the prompts on disk, and the README's table must be what `report`
    prints from those rows. A new run may not score worse than the committed baseline by
    more than the baseline's own interval, unless the baseline is rewritten in the same
    change (`gate`). Every row must also carry the `case_version` of its case on disk.
    """
    rows = [row for path in results for row in read_rows(path)]
    if not rows:
        return [f"no rows in {', '.join(p.name for p in results)}"]
    problems: list[str] = []
    for arm in sorted({r["arm"].removesuffix(JUDGE_ARM_SUFFIX) for r in rows}):
        current = prompt_version(arm)
        stored = {
            r.get("prompt_version") for r in rows if r["arm"].removesuffix(JUDGE_ARM_SUFFIX) == arm
        }
        if stored != {current}:
            was = ", ".join(sorted(str(v) for v in stored))
            problems.append(
                f"{arm}: results were measured with prompts {was}; the prompts on disk are "
                f"{current}. Run the eval again and commit the rows."
            )
    problems += _stale_cases(cases, rows)
    if readme_table(readme.read_text()) != render_report(cases, rows).strip():
        problems.append(
            f"{readme.name}: the results table does not match the committed rows. "
            "Run `review.evals report --write-readme`."
        )
    if not baseline.exists():
        problems.append(f"{baseline.name} is missing. Run `review.evals baseline`.")
    else:
        problems += gate(json.loads(baseline.read_text())["arms"], scores(cases, rows))
    return problems


def _stale_cases(cases: list[Case], rows: list[dict]) -> list[str]:
    """Rows measured on another version of their case, and rows that do not say which."""
    versions = {c.id: case_version(c) for c in cases}
    known = [r for r in rows if r["case"] in versions]
    problems = []
    changed = sorted(
        {r["case"] for r in known if r.get("case_version") not in (None, versions[r["case"]])}
    )
    if changed:
        problems.append(
            f"stale rows: {', '.join(changed)} changed since it was run (files, labels or "
            "matching rule). Run the eval again; it reruns these."
        )
    legacy = sorted({r["case"] for r in known if "case_version" not in r})
    if legacy:
        problems.append(
            f"legacy rows: {len(legacy)} cases have rows with no case_version "
            f"(first: {legacy[0]}), so a later edit cannot be seen. Run the eval again."
        )
    return problems


def _check_or_baseline(command: str, cases: list[Case]) -> int:
    """The two commands that read the committed results and call no model."""
    if command == "check":
        problems = check(cases)
        for problem in problems:
            print(f"[eval] {problem}", file=sys.stderr)
        return 1 if problems else 0
    for arm, counts in write_baseline(cases)["arms"].items():
        print(
            f"[eval] {arm}: caught {_pct(counts['caught_actionable'], counts['defects'])}, "
            f"clean flagged {_pct(counts['clean_flagged'], counts['clean_runs'])}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="review.evals", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="run one arm (calls the model)")
    run_p.add_argument("--arm", choices=sorted(_ARMS), required=True)
    run_p.add_argument("--repeats", type=int, default=1)
    run_p.add_argument("--model", default="haiku")
    run_p.add_argument("--workers", type=int, default=2)
    run_p.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD)
    run_p.add_argument("--case", action="append", help="only this case id; repeatable")
    run_p.add_argument("--prs", action="store_true", help="run the real-PR cases instead")
    rep_p = sub.add_parser("report", help="score stored runs (no model calls)")
    rep_p.add_argument("--with", dest="extra", type=Path, action="append", default=[])
    rep_p.add_argument(
        "--write-readme",
        action="store_true",
        help="put the tables for the current results in the README",
    )
    sub.add_parser(
        "check", help="fail when the committed results are out of date or score worse (no calls)"
    )
    sub.add_parser("baseline", help="record the current results as the baseline (no calls)")
    judge_p = sub.add_parser("judge", help="judge stored findings (calls the judge only)")
    judge_p.add_argument("--out", type=Path, required=True)
    judge_p.add_argument("--workers", type=int, default=4)
    judge_p.add_argument("--threshold", type=float, default=THRESHOLD)
    sweep_p = sub.add_parser("sweep", help="rescore judged rows at other thresholds (no calls)")
    sweep_p.add_argument("--judged", type=Path, required=True)
    sweep_p.add_argument("--thresholds", default="0,0.1,0.2,0.3,0.4,0.5,0.6,0.7")
    for p in (run_p, rep_p, judge_p, sweep_p):
        p.add_argument("--results", type=Path, default=RESULTS_PATH)
    args = parser.parse_args(argv)

    cases = load_all_cases()
    if args.command in ("check", "baseline"):
        return _check_or_baseline(args.command, cases)
    if args.command == "report":
        if args.write_readme:
            rows = [row for path in CURRENT_RESULTS for row in read_rows(path)]
            write_readme_table(render_report(cases, rows))
            return 0
        rows = [row for path in (args.results, *args.extra) for row in read_rows(path)]
        print(render_report(cases, rows))
        return 0
    if args.command == "sweep":
        thresholds = [float(t) for t in args.thresholds.split(",")]
        print(render_sweep(cases, read_rows(args.results), read_rows(args.judged), thresholds))
        return 0
    if args.command == "judge":
        judge_stored(cases, args.results, args.out, args.workers, threshold=args.threshold)
        return 0
    cases = [c for c in cases if (c.kind == "pr") == args.prs]
    if args.case:
        unknown = set(args.case) - {c.id for c in cases}
        if unknown:
            parser.error(f"unknown case: {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c.id in args.case]
    run(cases, args.arm, args.repeats, args.model, args.results, args.workers, args.max_usd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

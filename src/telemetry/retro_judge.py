"""The judge's first caller: is each unattended retro proposal backed by its evidence?

The unattended retro writes `.sounding/insights/<date>-retro-auto.md` and stops; every
finding then waits for a person. This reads the newest report and asks the judge one
question per finding: does the quoted evidence support the proposed change? A finding
whose Evidence cites no `path:line`, or cites a file that is not there, is labelled
`needs-feedback` by the anchor gate and the judge is never asked (#213). The answer
is a label on the finding, read by `--loop-status` and shown at wake:

- `evidence-ok`: the judge says yes with at least `judge.THRESHOLD`. The finding still
  needs a person's accept or reject; the label only says the evidence check is done.
- `needs-feedback`: anything else. The finding goes to `/meta-feedback` first.
- `person-only`: the finding targets a hook, a settings file or an identity file. It is
  never sent to the judge, whatever its evidence.

A finding a person has already accepted or rejected is skipped.

`replay` is the check on the judge itself: it asks the same question of findings a person
has already decided, in every report, and `agreement` counts how often the label matches
the decision (`evidence-ok` with accepted, `needs-feedback` with rejected); a label the
anchor gate set is not the judge's and is not counted. The count is
in loop-status.json and on the Loop Health tab. Below `MIN_AGREEMENT_SAMPLE` decisions it
is reported as too few to read.

Every label is one `judge_retro_proposal` row in actions.jsonl with the probability. A
finding is judged once per report; a judge failure writes one `failed` row and stops the
run, so a missing CLI costs one row and not one per finding.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telemetry.actions import (
    OUTCOME_ACTED,
    OUTCOME_FAILED,
    _append_action_log,
    _log_record,
    read_actions,
)
from telemetry.judge import THRESHOLD, Judge, JudgeError, Question, judge

ACTION = "judge_retro_proposal"

LABEL_EVIDENCE_OK = "evidence-ok"
LABEL_NEEDS_FEEDBACK = "needs-feedback"
LABEL_PERSON_ONLY = "person-only"

# Below this many compared decisions the agreement rate says nothing about the judge.
MIN_AGREEMENT_SAMPLE = 20
_LABEL_FOR_OUTCOME = {"accepted": LABEL_EVIDENCE_OK, "rejected": LABEL_NEEDS_FEEDBACK}

QUESTION = Question(
    "Does the evidence quoted in this retro finding support the change it proposes? "
    "You cannot open the sources it cites: judge whether it cites them concretely and "
    "whether the change follows from what it reports, not whether the sources are right.",
    {
        "yes": "the friction is stated with a concrete source (a count, a file and line, "
        "a dated log entry) and the proposed change follows from it",
        "no": "the evidence is missing, vague, about something else, or the proposed "
        "change does not follow from it",
    },
)

_HEADING = re.compile(r"^### (F\d+\w*)[:.]?\s*(.*)$", re.MULTILINE)
_NEXT_SECTION = re.compile(r"^#{2,3} ", re.MULTILINE)
# Reports write a field as `- Target:` or as `**Target:**`, sometimes with a note before
# the colon. A bulleted list under a bold field is part of it, even where a bullet has a
# colon of its own.
_FIELD = re.compile(
    r"^(- |\*\*)(Target|Proposed diff|Evidence)\b[^:\n]*:(.*?)"
    r"(?=^(?:\1|\*\*)[A-Z][^:\n]*:|\Z)",
    re.MULTILINE | re.DOTALL,
)
_CITE = re.compile(r"([\w~./*@+-]*(?:\w\.[A-Za-z][A-Za-z0-9]{0,7}|Makefile|Dockerfile)):\d+")
_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".next", "projects"}
# Hooks, settings and the three identity seeds stay with a person (#182, meta-retro D1).
_PERSON_ONLY = re.compile(
    r"hooks?/|\bsettings(?:\.local)?\.json\b|\b(?:sounding|user|portfolio)\.md\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Finding:
    id: str
    title: str
    body: str

    def person_only(self) -> bool:
        """Whether the Target or the Proposed diff names a hook, settings or identity file."""
        return any(
            _PERSON_ONLY.search(text)
            for _, name, text in _FIELD.findall(self.body)
            if name != "Evidence"
        )

    def cited_paths(self) -> list[str]:
        """The paths of every `path:line` cite in the Evidence field."""
        return [
            path
            for _, name, text in _FIELD.findall(self.body)
            if name == "Evidence"
            for path in _CITE.findall(text)
        ]


class _Files:
    """Whether a cited path names a file under any of the roots a report cites from.

    A report cites files by full path, by path within some repo, or by name alone, so a
    path that is not found directly is matched against the end of every file's path.
    """

    def __init__(self, roots: Sequence[Path]) -> None:
        self.roots = list(roots)
        self._index: dict[str, list[str]] | None = None

    def has(self, cited: str) -> bool:
        if "*" in cited:
            return True  # a pattern, not one file
        path = Path(cited).expanduser()
        if path.is_absolute():
            return path.exists()
        if any((root / path).exists() for root in self.roots):
            return True
        tail = "/" + cited.removeprefix("./")
        return any(found.endswith(tail) for found in self._named(path.name))

    def _named(self, name: str) -> list[str]:
        if self._index is None:
            self._index = {}
            for root in self.roots:
                for folder, dirs, files in os.walk(root):
                    dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
                    for file in files:
                        self._index.setdefault(file, []).append(f"{folder}/{file}")
        return self._index.get(name, [])


def _default_roots(sounding_root: Path) -> list[Path]:
    """This repo, the workspace holding the other governed repos, and `~/.claude`."""
    repo = sounding_root.resolve().parent
    return [repo, repo.parent, Path.home() / ".claude"]


def _anchor_gap(finding: Finding, files: _Files) -> tuple[str, str] | None:
    """`(gate, reason)` when the finding's Evidence has no usable anchor, else None."""
    cited = finding.cited_paths()
    if not cited:
        return "no-citation", "no path:line citation in its Evidence"
    if missing := sorted({path for path in cited if not files.has(path)}):
        return "missing-path", f"cited path does not exist: {', '.join(missing)}"
    return None


@dataclass(frozen=True)
class Judgement:
    finding: str
    label: str
    probability: float | None
    reason: str
    # Set when the anchor gate labelled it and the judge was not asked.
    gate: str = ""


def parse_findings(report_text: str) -> list[Finding]:
    """Every `### F<n>` finding in a retro report, with its body up to the next heading."""
    findings = []
    for match in _HEADING.finditer(report_text):
        rest = report_text[match.end() :]
        end = _NEXT_SECTION.search(rest)
        body = rest[: end.start()] if end else rest
        findings.append(Finding(match.group(1), match.group(2).strip(), body.strip()))
    return findings


def newest_report(sounding_root: Path) -> Path | None:
    reports = sorted((sounding_root / "insights").glob("*-retro-auto.md"))
    return reports[-1] if reports else None


def labels(report_name: str, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """finding id -> {label, probability} for *report_name*, from the action log. The
    newest row wins; a failed run labels nothing."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        target = row.get("target")
        if (
            row.get("action") == ACTION
            and row.get("outcome") == OUTCOME_ACTED
            and isinstance(target, dict)
            and target.get("report") == report_name
            and target.get("label")
        ):
            out[str(target.get("finding"))] = {
                "label": target["label"],
                "probability": target.get("probability"),
                "gate": target.get("gate", ""),
            }
    return out


def decisions(rows: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
    """(report, finding) -> accepted or rejected, the newest decision a person logged."""
    out: dict[tuple[str, str], str] = {}
    for row in rows:
        target = row.get("target")
        if (
            row.get("action") == "retro_proposal"
            and row.get("outcome") in _LABEL_FOR_OUTCOME
            and isinstance(target, dict)
        ):
            out[(str(target.get("report")), str(target.get("finding")))] = str(row["outcome"])
    return out


def _decided(report_name: str, rows: list[dict[str, Any]]) -> set[str]:
    """Findings a person has already accepted or rejected: nothing left to label."""
    return {finding for report, finding in decisions(rows) if report == report_name}


def agreement(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """How often the judge's label matches what a person then decided, over every report.

    A `person-only` or gated finding was never asked, so it is not compared. `enough` is false
    until `MIN_AGREEMENT_SAMPLE` decisions have been compared.

    One rate over both decisions hides a judge that never doubts: if most proposals are
    accepted, a judge that says `evidence-ok` every time scores well and is useless on the
    rejected ones. So `by_decision` counts accepted and rejected apart, and `constant` is
    what a judge giving every proposal the same label would have matched (the size of the
    larger class), the score `agreed` has to beat to mean anything.
    """
    compared = agreed = 0
    disagreed: list[str] = []
    by_decision = {outcome: {"compared": 0, "agreed": 0} for outcome in _LABEL_FOR_OUTCOME}
    for (report, finding), outcome in sorted(decisions(rows).items()):
        found = labels(report, rows).get(finding, {})
        label = None if found.get("gate") else found.get("label")
        if label not in (LABEL_EVIDENCE_OK, LABEL_NEEDS_FEEDBACK):
            continue
        compared += 1
        by_decision[outcome]["compared"] += 1
        if label == _LABEL_FOR_OUTCOME[outcome]:
            agreed += 1
            by_decision[outcome]["agreed"] += 1
        else:
            disagreed.append(f"{report} {finding}: judge {label}, person {outcome}")
    return {
        "compared": compared,
        "agreed": agreed,
        "disagreed": disagreed,
        "by_decision": by_decision,
        "constant": max(counts["compared"] for counts in by_decision.values()),
        "minimum": MIN_AGREEMENT_SAMPLE,
        "enough": compared >= MIN_AGREEMENT_SAMPLE,
    }


def _judge_one(backend: Judge, finding: Finding, files: _Files) -> Judgement:
    if finding.person_only():
        reason = "targets a hook, settings or identity file: not sent to the judge"
        return Judgement(finding.id, LABEL_PERSON_ONLY, None, reason)
    if gap := _anchor_gap(finding, files):
        gate, reason = gap
        return Judgement(finding.id, LABEL_NEEDS_FEEDBACK, None, reason, gate)
    answer = judge(backend, f"{finding.title}\n{finding.body}", QUESTION)
    yes = answer.probabilities["yes"]
    label = LABEL_EVIDENCE_OK if answer.passes("yes") else LABEL_NEEDS_FEEDBACK
    return Judgement(
        finding.id, label, yes, f"{answer.backend}: p(yes)={yes:.2f}, threshold {THRESHOLD}"
    )


def judge_report(
    sounding_root: Path,
    actions_log: Path,
    backend: Judge,
    *,
    dry_run: bool = False,
    roots: Sequence[Path] | None = None,
) -> list[Judgement]:
    """Label every finding of the newest report that has no label yet."""
    report = newest_report(sounding_root)
    if report is None:
        return []
    rows = read_actions(actions_log)
    skip = set(labels(report.name, rows)) | _decided(report.name, rows)
    files = _Files(roots or _default_roots(sounding_root))
    return _label_findings(
        report, lambda f: f not in skip, actions_log, backend, files, dry_run, {}
    )


def replay(
    sounding_root: Path,
    actions_log: Path,
    backend: Judge,
    *,
    dry_run: bool = False,
    roots: Sequence[Path] | None = None,
) -> list[Judgement]:
    """Label the findings a person has already decided, in every report, so `agreement`
    has something to compare. The judge sees the finding and never the decision."""
    rows = read_actions(actions_log)
    files = _Files(roots or _default_roots(sounding_root))
    judgements: list[Judgement] = []
    for report in sorted((sounding_root / "insights").glob("*-retro-auto.md")):
        todo = _decided(report.name, rows) - set(labels(report.name, rows))
        judgements += _label_findings(
            report, todo.__contains__, actions_log, backend, files, dry_run, {"replay": True}
        )
    return judgements


def _label_findings(
    report: Path,
    wanted: Callable[[str], bool],
    actions_log: Path,
    backend: Judge,
    files: _Files,
    dry_run: bool,
    extra: dict[str, Any],
) -> list[Judgement]:
    text = report.read_text(encoding="utf-8", errors="replace")
    judgements: list[Judgement] = []
    for finding in parse_findings(text):
        if not wanted(finding.id):
            continue
        target: dict[str, Any] = {"report": report.name, "finding": finding.id, **extra}
        try:
            verdict = _judge_one(backend, finding, files)
        except JudgeError as exc:
            record = _log_record(ACTION, target, OUTCOME_FAILED, str(exc), backend.label)
            _append_action_log(record, actions_log, dry_run=dry_run)
            raise
        judgements.append(verdict)
        target |= {"label": verdict.label, "probability": verdict.probability}
        if verdict.gate:
            target["gate"] = verdict.gate
        asked = "anchor-gate" if verdict.gate else backend.label
        record = _log_record(ACTION, target, OUTCOME_ACTED, verdict.reason, asked)
        _append_action_log(record, actions_log, dry_run=dry_run)
    return judgements

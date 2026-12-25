"""The judge's first caller: is each unattended retro proposal backed by its evidence?

The unattended retro writes `.sounding/insights/<date>-retro-auto.md` and stops; every
finding then waits for a person. This reads the newest report and asks the judge one
question per finding: does the quoted evidence support the proposed change? The answer
is a label on the finding, read by `--loop-status` and shown at wake:

- `evidence-ok`: the judge says yes with at least `judge.THRESHOLD`. The finding still
  needs a person's accept or reject; the label only says the evidence check is done.
- `needs-feedback`: anything else. The finding goes to `/meta-feedback` first.
- `person-only`: the finding targets a hook, a settings file or an identity file. It is
  never sent to the judge, whatever its evidence.

A finding a person has already accepted or rejected is skipped.

`replay` is the check on the judge itself: it asks the same question of findings a person
has already decided, in every report, and `agreement` counts how often the label matches
the decision (`evidence-ok` with accepted, `needs-feedback` with rejected). The count is
in loop-status.json and on the Loop Health tab. Below `MIN_AGREEMENT_SAMPLE` decisions it
is reported as too few to read.

Every label is one `judge_retro_proposal` row in actions.jsonl with the probability. A
finding is judged once per report; a judge failure writes one `failed` row and stops the
run, so a missing CLI costs one row and not one per finding.
"""

from __future__ import annotations

import re
from collections.abc import Callable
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
_FIELD = re.compile(
    r"^- (Target|Proposed diff):(.*?)(?=^- [A-Z][\w ]*:|\Z)", re.MULTILINE | re.DOTALL
)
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
        return any(_PERSON_ONLY.search(text) for _name, text in _FIELD.findall(self.body))


@dataclass(frozen=True)
class Judgement:
    finding: str
    label: str
    probability: float | None
    reason: str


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

    A `person-only` finding was never asked, so it is not compared. `enough` is false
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
        label = labels(report, rows).get(finding, {}).get("label")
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


def _judge_one(backend: Judge, finding: Finding) -> Judgement:
    if finding.person_only():
        reason = "targets a hook, settings or identity file: not sent to the judge"
        return Judgement(finding.id, LABEL_PERSON_ONLY, None, reason)
    answer = judge(backend, f"{finding.title}\n{finding.body}", QUESTION)
    yes = answer.probabilities["yes"]
    label = LABEL_EVIDENCE_OK if answer.passes("yes") else LABEL_NEEDS_FEEDBACK
    return Judgement(
        finding.id, label, yes, f"{answer.backend}: p(yes)={yes:.2f}, threshold {THRESHOLD}"
    )


def judge_report(
    sounding_root: Path, actions_log: Path, backend: Judge, *, dry_run: bool = False
) -> list[Judgement]:
    """Label every finding of the newest report that has no label yet."""
    report = newest_report(sounding_root)
    if report is None:
        return []
    rows = read_actions(actions_log)
    skip = set(labels(report.name, rows)) | _decided(report.name, rows)
    return _label_findings(report, lambda f: f not in skip, actions_log, backend, dry_run, {})


def replay(
    sounding_root: Path, actions_log: Path, backend: Judge, *, dry_run: bool = False
) -> list[Judgement]:
    """Label the findings a person has already decided, in every report, so `agreement`
    has something to compare. The judge sees the finding and never the decision."""
    rows = read_actions(actions_log)
    judgements: list[Judgement] = []
    for report in sorted((sounding_root / "insights").glob("*-retro-auto.md")):
        todo = _decided(report.name, rows) - set(labels(report.name, rows))
        judgements += _label_findings(
            report, todo.__contains__, actions_log, backend, dry_run, {"replay": True}
        )
    return judgements


def _label_findings(
    report: Path,
    wanted: Callable[[str], bool],
    actions_log: Path,
    backend: Judge,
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
            verdict = _judge_one(backend, finding)
        except JudgeError as exc:
            record = _log_record(ACTION, target, OUTCOME_FAILED, str(exc), backend.label)
            _append_action_log(record, actions_log, dry_run=dry_run)
            raise
        judgements.append(verdict)
        target |= {"label": verdict.label, "probability": verdict.probability}
        record = _log_record(ACTION, target, OUTCOME_ACTED, verdict.reason, backend.label)
        _append_action_log(record, actions_log, dry_run=dry_run)
    return judgements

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

Every label is one `judge_retro_proposal` row in actions.jsonl with the probability. A
finding is judged once per report; a judge failure writes one `failed` row and stops the
run, so a missing CLI costs one row and not one per finding.
"""

from __future__ import annotations

import re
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


def _decided(report_name: str, rows: list[dict[str, Any]]) -> set[str]:
    """Findings a person has already accepted or rejected: nothing left to label."""
    return {
        str(row["target"].get("finding"))
        for row in rows
        if row.get("action") == "retro_proposal"
        and row.get("outcome") in ("accepted", "rejected")
        and isinstance(row.get("target"), dict)
        and row["target"].get("report") == report_name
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
    done = set(labels(report.name, rows)) | _decided(report.name, rows)
    text = report.read_text(encoding="utf-8", errors="replace")
    judgements: list[Judgement] = []
    for finding in parse_findings(text):
        if finding.id in done:
            continue
        target: dict[str, Any] = {"report": report.name, "finding": finding.id}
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

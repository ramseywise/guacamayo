"""The typed judge (#182) and its retro-proposal caller. No test calls a real backend."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from telemetry import judge as judge_mod
from telemetry import loop_status, retro_judge
from telemetry.judge import Answer, Judge, JudgeError, Question, judge, normalise

YES_NO = Question("Is it so?", {"yes": "it is", "no": "it is not"})


class FakeJudge(Judge):
    """Replays scripted readings and records the option order of each ask."""

    label = "fake"

    def __init__(self, *readings: object) -> None:
        self.readings = list(readings)
        self.orders: list[list[str]] = []
        self.evidence: list[str] = []

    def ask(self, evidence: str, question: Question) -> dict[str, float]:
        self.orders.append(list(question.options))
        self.evidence.append(evidence)
        reading = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(reading, Exception):
            raise reading
        return dict(reading)


def test_each_question_is_asked_twice_with_the_answers_reversed() -> None:
    backend = FakeJudge({"yes": 0.9, "no": 0.1}, {"yes": 0.5, "no": 0.5})

    answer = judge(backend, "evidence", YES_NO)

    assert backend.orders == [["yes", "no"], ["no", "yes"]]
    assert answer == Answer("yes", 0.7, {"yes": 0.7, "no": 0.3}, "fake")


def test_an_answer_passes_only_at_or_above_the_threshold() -> None:
    assert Answer("yes", 0.7, {"yes": 0.7, "no": 0.3}, "fake").passes("yes")
    assert not Answer("yes", 0.69, {"yes": 0.69, "no": 0.31}, "fake").passes("yes")
    assert not Answer("no", 0.9, {"yes": 0.1, "no": 0.9}, "fake").passes("yes")


def test_readings_are_normalised_over_the_allowed_answers_only() -> None:
    assert normalise({"yes": 3, "no": 1, "maybe": 9}, YES_NO.options) == {"yes": 0.75, "no": 0.25}


@pytest.mark.parametrize(
    "raw",
    [None, "yes", {"yes": "high", "no": 0.1}, {"yes": -1, "no": 1}, {"yes": 0, "no": 0}, {}],
)
def test_a_reading_that_is_not_usable_probabilities_is_an_error(raw: object) -> None:
    with pytest.raises(JudgeError):
        normalise(raw, YES_NO.options)


def test_long_evidence_is_cut_before_it_is_sent() -> None:
    backend = FakeJudge({"yes": 1, "no": 0})

    judge(backend, "x" * (judge_mod.MAX_EVIDENCE_CHARS + 50), YES_NO)

    assert {len(e) for e in backend.evidence} == {judge_mod.MAX_EVIDENCE_CHARS}


def test_the_backend_is_chosen_by_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(judge_mod.BACKEND_ENV, "jev")
    monkeypatch.delenv(judge_mod.JEV_KEY_ENV, raising=False)
    with pytest.raises(JudgeError, match="needs a key"):
        judge_mod.default_judge()

    monkeypatch.setenv(judge_mod.BACKEND_ENV, "oracle")
    with pytest.raises(JudgeError, match="unknown judge backend"):
        judge_mod.default_judge()


def test_the_jev_request_carries_the_question_as_one_choice() -> None:
    body = judge_mod.JevJudge(api_key="k").request_body("the evidence", YES_NO)

    assert body["state"] == {"evidence": "the evidence"}
    assert body["questions"]["answer"] == {
        "type": "choice",
        "instructions": "Is it so?",
        "criteria": {"yes": "it is", "no": "it is not"},
    }


def test_a_missing_cli_is_a_judge_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(judge_mod.CLAUDE_BIN_ENV, str(tmp_path / "absent"))
    with pytest.raises(JudgeError, match="not found"):
        judge_mod.HaikuCliJudge()


def _fake_cli(tmp_path: Path, script: str) -> str:
    cli = tmp_path / "claude"
    cli.write_text("#!/bin/sh\n" + script)
    cli.chmod(0o755)
    return str(cli)


def test_the_haiku_backend_reads_probabilities_from_the_cli_reply(tmp_path: Path) -> None:
    script = 'echo "Here: {\\"probabilities\\": {\\"yes\\": 0.8, \\"no\\": 0.2}}"\n'
    backend = judge_mod.HaikuCliJudge(binary=_fake_cli(tmp_path, script))

    assert backend.ask("evidence", YES_NO) == {"yes": 0.8, "no": 0.2}


def test_the_haiku_backend_runs_without_the_api_key_and_without_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "seen"
    script = (
        f'echo "key=${{ANTHROPIC_API_KEY:-unset}} $*" > {seen}\n'
        'echo "{\\"probabilities\\": {\\"yes\\": 1, \\"no\\": 0}}"\n'
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-passed")

    judge_mod.HaikuCliJudge(binary=_fake_cli(tmp_path, script)).ask("evidence", YES_NO)

    recorded = seen.read_text()
    assert "key=unset" in recorded
    assert "--model haiku" in recorded
    assert "--no-session-persistence" in recorded


@pytest.mark.parametrize(
    ("script", "message"),
    [("exit 3\n", "exited 3"), ('echo "I think yes"\n', "no JSON"), ('echo "{yes}"\n', "not JSON")],
)
def test_a_cli_reply_that_cannot_be_read_is_a_judge_error(
    tmp_path: Path, script: str, message: str
) -> None:
    backend = judge_mod.HaikuCliJudge(binary=_fake_cli(tmp_path, script))
    with pytest.raises(JudgeError, match=message):
        backend.ask("evidence", YES_NO)


# --- the retro-proposal caller ---------------------------------------------------------

REPORT = """\
# Retro (auto)

## Findings

### F1: A metric cannot see pinned agents
- Tag: improve
- Evidence: `src/telemetry/signals.py:54` and line 72.
- Proposed diff: rewrite the metric.
- Target: `src/telemetry/signals.py`

### F2: Pin the worker model
- Evidence: 16,008 calls on the session default.
- Proposed diff: add a default.
- Target: `~/.claude/refs/models.md` or `~/.claude/settings.json`
- Metric: none

### F3b: Block the call in a hook
- Evidence: 12 sessions.
- Proposed diff: add `.claude/hooks/agent_guard.sh`
  that blocks the call.
- Target: this repo

## Gate 2

### Not a finding
"""


@pytest.fixture(autouse=True)
def cited_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The files the reports here cite, and no root outside the test's own folder."""
    (tmp_path / "src" / "telemetry").mkdir(parents=True)
    (tmp_path / "src" / "telemetry" / "signals.py").write_text("")
    (tmp_path / "x.py").write_text("")
    monkeypatch.setattr(retro_judge, "_default_roots", lambda _root: [tmp_path])


def _root(tmp_path: Path, report: str = REPORT) -> tuple[Path, Path]:
    (tmp_path / "insights").mkdir()
    (tmp_path / "telemetry").mkdir()
    (tmp_path / "insights" / "2026-12-24-retro-auto.md").write_text(report)
    return tmp_path, tmp_path / "telemetry" / "actions.jsonl"


def _rows(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_findings_are_parsed_with_their_bodies() -> None:
    findings = retro_judge.parse_findings(REPORT)

    assert [f.id for f in findings] == ["F1", "F2", "F3b"]
    assert findings[0].title == "A metric cannot see pinned agents"
    assert "signals.py" in findings[0].body
    assert "F2" not in findings[0].body
    assert "Gate 2" not in findings[2].body


def test_a_supported_finding_is_evidence_ok_and_an_unsupported_one_needs_feedback(
    tmp_path: Path,
) -> None:
    report = (
        REPORT.split("### F2")[0]
        + "### F4: Thin\n- Evidence: a feeling, `x.py:1`.\n- Target: `x.py`\n"
    )
    root, log = _root(tmp_path, report)
    backend = FakeJudge({"yes": 0.9, "no": 0.1}, {"yes": 0.8, "no": 0.2}, {"yes": 0.6, "no": 0.4})

    judgements = retro_judge.judge_report(root, log, backend)

    assert [(j.finding, j.label) for j in judgements] == [
        ("F1", retro_judge.LABEL_EVIDENCE_OK),
        ("F4", retro_judge.LABEL_NEEDS_FEEDBACK),
    ]
    first = _rows(log)[0]
    assert first["action"] == "judge_retro_proposal"
    assert first["plane"] == "metacognition"
    assert first["outcome"] == "acted"
    assert first["target"] == {
        "report": "2026-12-24-retro-auto.md",
        "finding": "F1",
        "label": "evidence-ok",
        "probability": 0.85,
    }
    assert "p(yes)=0.85" in first["reason"]


def test_a_finding_on_hooks_or_settings_never_reaches_the_judge(tmp_path: Path) -> None:
    root, log = _root(tmp_path)
    backend = FakeJudge({"yes": 1.0, "no": 0.0})

    judgements = retro_judge.judge_report(root, log, backend)

    labels = {j.finding: j.label for j in judgements}
    assert labels == {"F1": "evidence-ok", "F2": "person-only", "F3b": "person-only"}
    assert len(backend.orders) == 2  # F1 only, asked twice
    assert all("F2" not in e and "agent_guard" not in e for e in backend.evidence)


@pytest.mark.parametrize("name", ["sounding.md", "user.md", "portfolio.md"])
def test_a_finding_on_an_identity_file_is_person_only(name: str) -> None:
    finding = retro_judge.Finding("F1", "t", f"- Evidence: x\n- Target: `.sounding/{name}`")
    assert finding.person_only()


def test_a_finding_is_judged_once_per_report(tmp_path: Path) -> None:
    root, log = _root(tmp_path)
    retro_judge.judge_report(root, log, FakeJudge({"yes": 1.0, "no": 0.0}))
    again = FakeJudge({"yes": 1.0, "no": 0.0})

    assert retro_judge.judge_report(root, log, again) == []
    assert again.orders == []
    assert len(_rows(log)) == 3


def test_a_finding_a_person_already_decided_is_not_judged(tmp_path: Path) -> None:
    root, log = _root(tmp_path)
    decision = {
        "action": "retro_proposal",
        "target": {"report": "2026-12-24-retro-auto.md", "finding": "F1"},
        "outcome": "accepted",
    }
    log.write_text(json.dumps(decision) + "\n")
    backend = FakeJudge({"yes": 1.0, "no": 0.0})

    judgements = retro_judge.judge_report(root, log, backend)

    assert [j.finding for j in judgements] == ["F2", "F3b"]
    assert backend.orders == []


def test_a_judge_failure_writes_one_failed_row_and_stops(tmp_path: Path) -> None:
    report = (
        REPORT.split("### F2")[0]
        + "### F4: Next\n- Evidence: 3 runs, `x.py:1`.\n- Target: `x.py`\n"
    )
    root, log = _root(tmp_path, report)

    with pytest.raises(JudgeError):
        retro_judge.judge_report(root, log, FakeJudge(JudgeError("claude CLI not found")))

    rows = _rows(log)
    assert [(r["outcome"], r["reason"]) for r in rows] == [("failed", "claude CLI not found")]
    # A failed run labels nothing, so the next run tries the finding again.
    assert retro_judge.labels("2026-12-24-retro-auto.md", rows) == {}


def test_a_dry_run_asks_the_judge_and_logs_nothing(tmp_path: Path) -> None:
    root, log = _root(tmp_path)

    judgements = retro_judge.judge_report(
        root, log, FakeJudge({"yes": 1.0, "no": 0.0}), dry_run=True
    )

    assert len(judgements) == 3
    assert not log.exists()


def test_no_report_means_nothing_to_judge(tmp_path: Path) -> None:
    assert retro_judge.judge_report(tmp_path, tmp_path / "a.jsonl", FakeJudge({})) == []


def test_loop_status_lists_waiting_findings_by_label(tmp_path: Path) -> None:
    report = REPORT + "\n### F9: Unjudged\n- Evidence: x\n- Target: `y.py`\n"
    root, log = _root(tmp_path, REPORT)
    retro_judge.judge_report(root, log, FakeJudge({"yes": 1.0, "no": 0.0}))
    (root / "insights" / "2026-12-24-retro-auto.md").write_text(report)

    proposals = loop_status.proposal_counts(root, _rows(log))

    assert proposals["undecided"] == 4
    assert proposals["evidence_ok"] == ["F1"]
    assert proposals["person_only"] == ["F2", "F3b"]
    assert proposals["needs_feedback"] == []
    assert proposals["unjudged"] == ["F9"]


def test_a_decided_finding_leaves_the_label_lists(tmp_path: Path) -> None:
    root, log = _root(tmp_path)
    retro_judge.judge_report(root, log, FakeJudge({"yes": 1.0, "no": 0.0}))
    rows = _rows(log)
    rows.append(
        {
            "action": "retro_proposal",
            "target": {"report": "2026-12-24-retro-auto.md", "finding": "F1"},
            "outcome": "accepted",
        }
    )

    assert loop_status.proposal_counts(root, rows)["evidence_ok"] == []


def _decision(finding: str, outcome: str, report: str = "2026-12-24-retro-auto.md") -> str:
    row = {
        "action": "retro_proposal",
        "target": {"report": report, "finding": finding},
        "outcome": outcome,
    }
    return json.dumps(row) + "\n"


def test_replay_judges_only_what_a_person_decided_and_counts_the_matches(tmp_path: Path) -> None:
    root, log = _root(tmp_path)
    # F1 accepted, F2 (person-only) accepted, F3b deferred: only F1 is comparable.
    log.write_text(_decision("F1", "accepted") + _decision("F2", "accepted"))
    with log.open("a") as fh:
        fh.write(_decision("F3b", "deferred"))
    backend = FakeJudge({"yes": 0.1, "no": 0.9})

    judgements = retro_judge.replay(root, log, backend)

    assert [(j.finding, j.label) for j in judgements] == [
        ("F1", retro_judge.LABEL_NEEDS_FEEDBACK),
        ("F2", retro_judge.LABEL_PERSON_ONLY),
    ]
    assert len(backend.orders) == 2  # F1 asked twice; F2 never asked
    rows = _rows(log)
    assert all(r["target"]["replay"] for r in rows if r["action"] == retro_judge.ACTION)
    assert retro_judge.agreement(rows) == {
        "compared": 1,
        "agreed": 0,
        "disagreed": ["2026-12-24-retro-auto.md F1: judge needs-feedback, person accepted"],
        "by_decision": {
            "accepted": {"compared": 1, "agreed": 0},
            "rejected": {"compared": 0, "agreed": 0},
        },
        "constant": 1,
        "minimum": retro_judge.MIN_AGREEMENT_SAMPLE,
        "enough": False,
    }
    # A second replay has nothing left to ask.
    assert retro_judge.replay(root, log, FakeJudge({"yes": 1.0, "no": 0.0})) == []


def test_agreement_counts_a_rejection_the_judge_also_doubted(tmp_path: Path) -> None:
    root, log = _root(tmp_path)
    log.write_text(_decision("F1", "rejected"))
    retro_judge.replay(root, log, FakeJudge({"yes": 0.2, "no": 0.8}))

    result = retro_judge.agreement(_rows(log))

    assert (result["compared"], result["agreed"], result["disagreed"]) == (1, 1, [])


def test_agreement_with_no_judged_decision_compares_nothing() -> None:
    rows = [json.loads(_decision("F1", "accepted"))]

    assert retro_judge.agreement(rows)["compared"] == 0


def test_a_judge_that_never_doubts_scores_no_better_than_one_fixed_label() -> None:
    report = "2026-12-24-retro-auto.md"
    outcomes = {"F1": "accepted", "F2": "accepted", "F3": "accepted", "F4": "accepted"}
    outcomes["F5"] = "rejected"
    rows = [json.loads(_decision(finding, outcome)) for finding, outcome in outcomes.items()]
    rows += [
        {
            "action": retro_judge.ACTION,
            "outcome": "acted",
            "target": {"report": report, "finding": finding, "label": "evidence-ok"},
        }
        for finding in outcomes
    ]

    result = retro_judge.agreement(rows)

    # 4 of 5 looks good and is exactly what saying evidence-ok every time gets.
    assert (result["compared"], result["agreed"], result["constant"]) == (5, 4, 4)
    assert result["by_decision"] == {
        "accepted": {"compared": 4, "agreed": 4},
        "rejected": {"compared": 1, "agreed": 0},
    }


# --- The anchor gate (#213) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("evidence", "gate", "reason"),
    [
        ("16,008 calls, see line 54.", "no-citation", "no path:line citation"),
        ("`x.py:1` and `src/gone.py:4`.", "missing-path", "cited path does not exist: src/gone.py"),
    ],
)
def test_a_finding_without_an_anchor_needs_feedback_and_is_never_asked(
    tmp_path: Path, evidence: str, gate: str, reason: str
) -> None:
    root, log = _root(tmp_path, f"### F1: Unanchored\n- Evidence: {evidence}\n- Target: `x.py`\n")
    backend = FakeJudge({"yes": 1.0, "no": 0.0})

    (judgement,) = retro_judge.judge_report(root, log, backend)

    assert (judgement.label, judgement.gate) == (retro_judge.LABEL_NEEDS_FEEDBACK, gate)
    assert reason in judgement.reason
    assert backend.orders == []
    (row,) = _rows(log)
    assert row["target"]["gate"] == gate


@pytest.mark.parametrize("cite", ["x.py:1", "signals.py:3", "telemetry/signals.py:3-9"])
def test_an_anchored_finding_reaches_the_judge(tmp_path: Path, cite: str) -> None:
    """A file is cited by its full path, part of it, or its name."""
    report = (
        "### F1: Anchored\n\n**Evidence:**\n- Feedback C5: overstated.\n"
        f"- `{cite}`: the value.\n\n**Target:** `x.py`\n"
    )
    root, log = _root(tmp_path, report)
    backend = FakeJudge({"yes": 1.0, "no": 0.0})

    (judgement,) = retro_judge.judge_report(root, log, backend)

    assert (judgement.label, judgement.gate) == (retro_judge.LABEL_EVIDENCE_OK, "")
    assert len(backend.orders) == 2


def test_a_bold_target_field_is_still_person_only() -> None:
    body = "**Proposed diff (hook, approval needed):**\n1. TI: `.claude/hooks/cap.py`.\n"
    assert retro_judge.Finding("F2", "t", body).person_only()


def test_a_gated_label_is_not_counted_as_the_judge_agreeing(tmp_path: Path) -> None:
    root, log = _root(tmp_path, "### F1: Thin\n- Evidence: a feeling.\n- Target: `x.py`\n")
    log.write_text(_decision("F1", "rejected"))
    retro_judge.replay(root, log, FakeJudge({}))

    assert retro_judge.agreement(_rows(log))["compared"] == 0

"""The eval's scoring and bookkeeping. No model calls."""

import asyncio
import json
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from review import evals, pr_cases, prompts
from review.driver import DriverConfig, ScanError, ScanUsage, query_findings
from review.evals import Case, Label
from telemetry.judge import Judge, JudgeError


def finding(
    prefix="CR", file="src/a.py", start=10, text="off-by-one in the offset", impact="blocker"
):
    return {
        "id": f"{prefix}-001",
        "claim": {"title": text},
        "location": {"files": [{"path": file, "start_line": start, "end_line": start}]},
        "severity": {"merge_impact": impact},
    }


@pytest.fixture
def case(tmp_path):
    label = Label("src/a.py", 10, 11, ["correctness"], [re.compile("off-by-one")], 0)
    return Case("bug", "defect", tmp_path, ["src/a.py"], [label])


@pytest.fixture
def clean(tmp_path):
    return Case("fine", "clean", tmp_path, ["src/a.py"])


def row(case, raw, dims=("correctness", "safety"), repeat=1, arm="panel"):
    return {
        "case": case.id, "arm": arm, "repeat": repeat, "model": "haiku", "seconds": 2.0,
        "case_version": evals.case_version(case),
        "cost_usd": 0.5, "findings": raw, "raw": raw, "dimensions": list(dims), "errors": [],
    }  # fmt: skip


def test_every_committed_case_loads():
    cases = evals.load_cases()
    assert {c.kind for c in cases} == {"defect", "clean"}
    known = set(evals._PREFIX_TO_DIMENSION.values())
    assert all(set(label.dimensions) <= known for c in cases for label in c.labels)


def test_ambiguous_anchor_is_rejected(tmp_path):
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "a.py").write_text("x = 1\nx = 1\n")
    (tmp_path / "case.toml").write_text(
        'kind = "defect"\n[[labels]]\nfile = "a.py"\nanchor = "x = 1"\n'
        'dimensions = ["correctness"]\nkeywords = ["x"]\n'
    )
    with pytest.raises(ValueError, match="2 lines"):
        evals.load_case(tmp_path)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, True),
        ({"file": "project/src/a.py"}, True),
        ({"start": 14}, True),
        ({"start": 15}, False),
        ({"start": None}, True),
        ({"file": "src/b.py"}, False),
        ({"file": "other_src/a.py"}, False),
        ({"text": "the offset is recomputed on every call"}, False),
    ],
)
def test_match_needs_file_lines_and_description(case, change, expected):
    assert evals.matches(finding(**change), case.labels[0]) is expected


def test_summary_separates_caught_unmatched_and_false_alarms(case, clean):
    rows = [
        row(case, [finding(), finding(text="something else"), finding(impact="question")]),
        row(clean, [finding(), finding(impact="nit")]),
    ]
    got = evals.summarise({c.id: c for c in (case, clean)}, rows)
    assert (got["defects"], got["caught"], got["unmatched_actionable"]) == (1, 1, 1)
    assert (got["clean_runs"], got["clean_flagged"], got["clean_actionable"]) == (1, 1, 1)


def test_question_alone_is_not_a_catch(case):
    got = evals.summarise({case.id: case}, [row(case, [finding(impact="question")])])
    assert got["caught"] == 0


def test_dimension_gets_sole_credit_only_when_no_other_caught_it(case):
    both = row(case, [finding("CR"), finding("SF")])
    alone = row(case, [finding("CR")], repeat=2)
    stats = evals.by_dimension({case.id: case}, [both, alone])
    assert (stats["correctness"]["caught"], stats["correctness"]["only"]) == (2, 1)
    assert (stats["safety"]["caught"], stats["safety"]["only"]) == (1, 0)
    assert (stats["correctness"]["owned"], stats["safety"]["owned"]) == (2, 0)


def test_union_counts_a_defect_once_and_adds_cost(case):
    merged = evals.union_rows([row(case, [finding()]), row(case, [], repeat=2)])
    got = evals.summarise({case.id: case}, merged)
    assert (got["caught"], got["defects"], got["cost_per_case"]) == (1, 1, 1.0)


def test_run_resumes_and_does_not_store_total_failures(case, clean, tmp_path, monkeypatch):
    calls = []

    def fake(c, arm, repeat, model):
        calls.append(c.id)
        out = row(c, [], dims=("baseline",), repeat=repeat, arm=arm)
        if c.kind == "clean" and len(calls) < 3:
            out["errors"] = [{"dimension": "baseline", "subtype": "usage_limit"}]
        return out

    monkeypatch.setattr(evals, "run_one", fake)
    path = tmp_path / "out" / "results.jsonl"
    for _ in range(3):
        evals.run([case, clean], "baseline", 1, "haiku", path, workers=1)
    assert calls == ["bug", "fine", "fine"]
    assert [json.loads(line)["case"] for line in path.read_text().splitlines()] == ["bug", "fine"]


def test_report_renders_both_arms(case, clean):
    rows = [
        row(case, [finding()]),
        row(clean, []),
        row(case, [], arm="baseline", dims=("baseline",)),
    ]
    text = evals.render_report([case, clean], rows)
    assert "1/1 (100%)" in text
    assert "| bug | 1/1 | 0/1 |" in text


def test_run_stops_at_the_spending_limit_and_continues_later(case, clean, tmp_path, monkeypatch):
    monkeypatch.setattr(evals, "run_one", lambda c, arm, n, m: row(c, [], repeat=n, arm=arm))
    path = tmp_path / "results.jsonl"
    first = evals.run([case, clean], "panel", 2, "haiku", path, workers=1, max_usd=1.0)
    assert len(first) == 2  # $0.50 each
    second = evals.run([case, clean], "panel", 2, "haiku", path, workers=1, max_usd=1.0)
    assert len(second) == 2


class ResultMessage(SimpleNamespace):
    pass


def result_message(**change):
    fields = {
        "total_cost_usd": 0.25, "duration_ms": 10, "num_turns": 3, "subtype": "success",
        "result": json.dumps({"findings": []}),
    }  # fmt: skip
    return ResultMessage(**(fields | change))


def run_query(tmp_path, monkeypatch, query):
    fake = SimpleNamespace(
        ClaudeAgentOptions=lambda **kw: kw, ResultMessage=ResultMessage, query=query
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", fake)
    config = DriverConfig(repo=tmp_path, files=[])
    return asyncio.run(query_findings("correctness", "system", "prompt", config)), config


def test_query_records_cost_and_drains_the_stream(tmp_path, monkeypatch):
    drained = []
    seen = {}

    async def query(prompt, options):
        seen.update(options)
        yield result_message()
        drained.append(True)

    got, config = run_query(tmp_path, monkeypatch, query)
    assert got == []
    assert drained
    assert [(u.dimension, u.cost_usd, u.num_turns) for u in config.usage] == [
        ("correctness", 0.25, 3)
    ]
    # No user or repo settings means no Bash guards, so Bash must stay off.
    assert seen["setting_sources"] == []
    assert seen["tools"] == ["Read", "Grep", "Glob"]


@pytest.mark.parametrize(
    ("sent", "subtype", "cost"),
    [
        ([], "sdk_error", [None]),
        ([{"subtype": "error_max_turns"}], "error_max_turns", [0.25]),
        ([{}], "sdk_error", [0.25]),
    ],
)
def test_sdk_exception_is_a_scan_error_with_its_cost(tmp_path, monkeypatch, sent, subtype, cost):
    async def query(prompt, options):
        for change in sent:
            yield result_message(**change)
        raise Exception("Claude Code returned an error result")  # noqa: TRY002 — the SDK raises bare Exception

    got, config = run_query(tmp_path, monkeypatch, query)
    assert isinstance(got, ScanError)
    assert (got.dimension, got.subtype) == ("correctness", subtype)
    assert [u.cost_usd for u in config.usage] == cost


class FakeSDKError(Exception):
    pass


@pytest.mark.parametrize(
    ("exc", "subtype"),
    [
        (FakeSDKError("CLI exited 1"), "sdk_error"),
        (ConnectionResetError("pipe closed"), "sdk_error"),
        (KeyError("findings"), "internal_error"),
        (TypeError("'NoneType' object is not iterable"), "internal_error"),
    ],
)
@pytest.mark.parametrize("after_result", [False, True])
def test_our_own_errors_are_not_reported_as_sdk_failures(
    tmp_path, monkeypatch, exc, subtype, after_result
):
    """#201: a bug on this side raised inside the query is `internal_error`, named by type."""

    async def query(prompt, options):
        if after_result:
            yield result_message(subtype="error_max_turns")
        raise exc
        yield  # pragma: no cover — makes this an async generator

    fake = SimpleNamespace(
        ClaudeAgentOptions=lambda **kw: kw,
        ResultMessage=ResultMessage,
        query=query,
        ClaudeSDKError=FakeSDKError,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", fake)
    config = DriverConfig(repo=tmp_path, files=[])
    got = asyncio.run(query_findings("correctness", "system", "prompt", config))
    assert isinstance(got, ScanError)
    if subtype == "internal_error":
        assert got.subtype == "internal_error"
        assert got.detail.startswith(type(exc).__name__ + ":")
    else:
        assert got.subtype == ("error_max_turns" if after_result else "sdk_error")


def test_scan_prompt_includes_only_small_text_files_inside_the_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "INLINE_CHAR_LIMIT", 200)
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "secret.txt").write_text("outside")
    (repo / "link.txt").symlink_to(tmp_path / "secret.txt")
    (repo / "big.py").write_text("x = 1\n" * 100)
    (repo / "data.bin").write_bytes(b"\xff\xfe")
    (repo / "a.py").write_text("one\ntwo\n")
    files = ["link.txt", "big.py", "data.bin", "gone.py", "a.py"]
    prompt = prompts._scan_task_prompt("correctness", files, repo)
    assert '<file path="a.py">\n1\tone\n2\ttwo\n</file>' in prompt
    assert prompt.count("<file path=") == 1
    assert "outside" not in prompt
    assert all(f"  - {f}" in prompt for f in files)


class _KeywordJudge(Judge):
    """Backs a finding only when its title says "off-by-one"; fails on "unreadable"."""

    label = "fake"

    def ask(self, evidence, question):
        if "unreadable" in evidence:
            raise JudgeError("no answer")
        yes = 0.9 if "off-by-one" in evidence else 0.1
        return {"yes": yes, "no": 1 - yes}


def _source(case):
    (case.root / "src").mkdir(exist_ok=True)
    (case.root / "src" / "a.py").write_text("x = items[n + 1]\n")


def test_the_judge_drops_only_unbacked_blockers_and_keeps_what_it_cannot_answer(case):
    _source(case)
    raw = [
        finding(),
        finding(text="naming could be clearer"),
        finding(text="naming nit", impact="nit"),
        finding(text="unreadable"),
    ]

    judged = evals.judge_row(case, row(case, raw), _KeywordJudge())

    assert judged["arm"] == "panel+judge"
    assert [f["claim"]["title"] for f in judged["findings"]] == [
        "off-by-one in the offset",
        "naming nit",
        "unreadable",
    ]
    assert [j.get("kept") for j in judged["judged"]] == [True, False, None]
    assert "raw" not in judged


def test_judging_stored_rows_resumes_and_the_report_shows_the_judged_arm(case, clean, tmp_path):
    _source(case)
    source, out = tmp_path / "panel.jsonl", tmp_path / "judged.jsonl"
    stored = [row(case, [finding()]), row(clean, [finding(text="naming could be clearer")])]
    source.write_text("".join(json.dumps(r) + "\n" for r in stored))

    first = evals.judge_stored([case, clean], source, out, workers=1, backend=_KeywordJudge())
    second = evals.judge_stored([case, clean], source, out, workers=1, backend=_KeywordJudge())

    assert (len(first), len(second)) == (2, 0)
    text = evals.render_report([case, clean], stored + evals.read_rows(out))
    panel = next(line for line in text.splitlines() if line.startswith("| panel (haiku"))
    judged = next(line for line in text.splitlines() if line.startswith("| panel+judge"))
    assert "| 1/1 (100%) | 1 |" in panel  # the clean case is flagged, one false alarm
    assert "| 0/1 (0%) | 0 |" in judged
    assert "| 1/1 (100%) | 1/1 (100%) |" in judged  # the real defect is still caught


def test_a_sweep_rescores_stored_probabilities_without_asking_the_judge(case, clean, tmp_path):
    _source(case)
    source, out = tmp_path / "panel.jsonl", tmp_path / "judged.jsonl"
    stored = [row(case, [finding()]), row(clean, [finding(text="naming could be clearer")])]
    source.write_text("".join(json.dumps(r) + "\n" for r in stored))
    evals.judge_stored([case, clean], source, out, workers=1, backend=_KeywordJudge())

    lines = evals.render_sweep([case, clean], stored, evals.read_rows(out), [0.05, 0.5, 0.95])

    # yes is 0.9 on the defect and 0.1 on the false alarm.
    assert lines.splitlines()[2:] == [
        "| 0.05 | 1/1 | 1/1 | 1 | 2 |",
        "| 0.50 | 1/1 | 0/1 | 0 | 1 |",
        "| 0.95 | 0/1 | 0/1 | 0 | 0 |",
    ]


def test_prompt_version_changes_with_the_prompt(monkeypatch):
    before = evals.prompt_version("baseline")
    assert before == evals.prompt_version("baseline")
    assert before != evals.prompt_version("panel")
    monkeypatch.setattr(evals, "BASELINE_PROMPT", evals.BASELINE_PROMPT + " Be strict.")
    assert evals.prompt_version("baseline") != before


def test_the_reduced_panel_is_its_own_arm_with_its_own_prompt_hash(monkeypatch):
    assert evals.prompt_version("panel-core") != evals.prompt_version("panel")
    assert set(evals.CORE_DIMENSIONS) <= {d.name for d in evals.DIMENSIONS}
    seen = []
    monkeypatch.setattr(evals, "_run_panel", lambda config: seen.append(config) or {})
    config = DriverConfig(repo=evals.EVAL_DIR, files=[])
    assert config.only_dimensions is None
    evals._ARMS["panel-core"](config)
    assert seen[0].only_dimensions == frozenset(evals.CORE_DIMENSIONS)


def _labelled(tmp_path, **extra):
    label = Label("src/a.py", 10, 11, ["correctness"], [re.compile("race")], 0, **extra)
    return Case("race", "defect", tmp_path, ["src/a.py"], [label])


@pytest.mark.parametrize(
    ("impacts", "expected"),
    [
        (["important"], True),
        (["blocker"], False),
        (["nit"], False),
        (["nit", "important"], True),
        (["important", "blocker"], False),
        ([], None),
    ],
)
def test_severity_agreement_uses_the_highest_impact_given_to_the_defect(
    tmp_path, impacts, expected
):
    case = _labelled(tmp_path, severity="important")
    findings = [finding(text="a race on signup", impact=i) for i in impacts]
    assert evals.severity_agrees(case, 0, findings) is expected


def test_severity_agreement_is_not_scored_without_a_labelled_severity(case):
    assert evals.severity_agrees(case, 0, [finding()]) is None


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["a race; add a unique constraint"], "right"),
        (["a race; guard it with a mutex"], "wrong"),
        (["a race; a mutex will not do, it needs a unique constraint"], "right"),
        (["a race between the check and the insert"], "none"),
        (["a race; add a unique constraint", "a race; guard it with a mutex"], "wrong"),
        (["a race between the check and the insert", "a race; add a unique constraint"], "right"),
        (["the offset is recomputed"], None),
    ],
)
def test_the_fix_is_scored_apart_from_the_finding(tmp_path, texts, expected):
    case = _labelled(
        tmp_path, fix=[re.compile("unique constraint")], wrong_fix=[re.compile("mutex")]
    )
    findings = [finding(text=t) for t in texts]
    assert evals.fix_verdict(case, 0, findings) == expected
    assert evals.caught(case, findings) == ({0} if expected else set())


def test_the_fix_is_not_scored_without_fix_patterns(case):
    assert evals.fix_verdict(case, 0, [finding()]) is None


def _case_dir(tmp_path, extra):
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "a.py").write_text("x = 1\n")
    (tmp_path / "case.toml").write_text(
        'kind = "defect"\n[[labels]]\nfile = "a.py"\nanchor = "x = 1"\n'
        f'dimensions = ["correctness"]\nkeywords = ["x"]\n{extra}'
    )
    return tmp_path


def test_a_label_carries_its_severity_and_fix_patterns(tmp_path):
    spec = 'severity = "important"\nfix = ["unique"]\nwrong_fix = ["Mutex"]\n'
    (label,) = evals.load_case(_case_dir(tmp_path, spec)).labels
    assert label.severity == "important"
    assert label.fix[0].search("UNIQUE") and label.wrong_fix[0].search("a mutex")


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ('severity = "nit"\n', "unknown severity 'nit'"),
        ('wrong_fix = ["mutex"]\n', "needs fix as well"),
    ],
)
def test_a_bad_severity_or_a_wrong_fix_alone_is_rejected(tmp_path, extra, message):
    with pytest.raises(ValueError, match=message):
        evals.load_case(_case_dir(tmp_path, extra))


@pytest.mark.parametrize(
    ("matched", "clean_alarms", "unmatched", "expected"),
    [
        (0, 0, 0, "n/a"),
        (0, 0, 2, "n/a"),
        (3, 1, 0, "75%"),
        (3, 1, 2, "50% to 75%"),
        (0, 2, 0, "0%"),
    ],
)
def test_precision_is_a_range_while_unmatched_findings_are_unsorted(
    matched, clean_alarms, unmatched, expected
):
    summary = {
        "matched_actionable": matched,
        "clean_actionable": clean_alarms,
        "unmatched_actionable": unmatched,
    }
    assert evals._precision(summary) == expected


def test_the_report_scores_precision_severity_and_fix_per_arm(case, clean, tmp_path):
    race = _labelled(
        tmp_path,
        severity="important",
        fix=[re.compile("unique constraint")],
        wrong_fix=[re.compile("mutex")],
    )
    elsewhere = finding(file="src/b.py", text="unrelated")
    rows = [
        row(case, [finding(), elsewhere]),
        row(clean, [finding()]),
        row(race, [finding(text="a race; guard it with a mutex", impact="important")]),
        row(race, [finding(text="a race; add a unique constraint")], repeat=2),
        row(case, [], arm="baseline"),
        row(clean, [], arm="baseline"),
        row(race, [], arm="baseline"),
    ]
    report = evals.render_report([case, clean, race], rows).splitlines()
    header = next(i for i, line in enumerate(report) if line.startswith("| Arm | Precision"))
    assert report[header + 2 : header + 4] == [
        "| panel (haiku, per run, 2 runs) | 60% to 75% | 1/2 (50%) | 1 | 1 | 0 |",
        "| baseline (haiku, 1 run) | n/a | n/a | n/a | n/a | n/a |",
    ]
    assert not any("findings per" in line.lower() for line in report)


def test_variance_needs_two_full_runs_and_names_what_moved(case, clean):
    index = {case.id: case, clean.id: clean}
    first = [row(case, [finding()]), row(clean, [])]
    assert evals.variance(index, first) is None
    second = [row(case, [], repeat=2), row(clean, [finding()], repeat=2)]
    partial = [row(case, [finding()], repeat=3)]
    spread = evals.variance(index, first + second + partial)
    assert spread["runs"] == 2
    assert spread["caught"] == [1, 0]
    assert spread["false_alarms"] == [0, 1]
    assert (spread["always"], spread["sometimes"], spread["never"]) == (0, ["bug"], [])
    assert evals._span([1, 0]) == "0 to 1 (mean 0.5)"
    assert evals._span([2, 2]) == "2"


def test_report_splits_by_batch_only_when_there_is_more_than_one(case, clean, tmp_path):
    rows = [row(case, [finding()]), row(clean, [])]
    assert "Cases added" not in evals.render_report([case, clean], rows)
    label = Label("src/a.py", 10, 11, ["correctness"], [re.compile("off-by-one")], 0)
    later = Case("late", "defect", tmp_path, ["src/a.py"], [label], batch="2026-12-24")
    report = evals.render_report([case, clean, later], [*rows, row(later, [])])
    assert f"| {evals.FIRST_BATCH} | panel | 1/1 " in report
    assert "| 2026-12-24 | panel | 0/1 " in report


def _readme(tmp_path, body="", name="README.md"):
    path = tmp_path / name
    path.write_text(f"# Eval\n\n{evals.TABLE_START}\n{body}\n{evals.TABLE_END}\n\nNotes stay.\n")
    return path


def test_the_readme_table_is_replaced_between_its_markers(tmp_path):
    path = _readme(tmp_path, "old")
    evals.write_readme_table("| new |\n", path)
    assert evals.readme_table(path.read_text()) == "| new |"
    assert path.read_text().startswith("# Eval") and "Notes stay." in path.read_text()
    bare = tmp_path / "bare.md"
    bare.write_text("# Eval\n")
    assert evals.readme_table(bare.read_text()) is None
    with pytest.raises(ValueError, match="no results markers"):
        evals.write_readme_table("| new |", bare)


def test_check_fails_on_a_changed_prompt_and_on_a_stale_table(case, clean, tmp_path, monkeypatch):
    cases = [case, clean]
    rows = [
        {**row(c, [], arm="baseline"), "prompt_version": evals.prompt_version("baseline")}
        for c in cases
    ]
    results = tmp_path / "results.jsonl"
    results.write_text("".join(json.dumps(r) + "\n" for r in rows))
    readme = _readme(tmp_path, evals.render_report(cases, rows).strip())
    baseline = tmp_path / "baseline.json"
    assert "baseline.json is missing" in evals.check(cases, (results,), readme, baseline)[0]
    evals.write_baseline(cases, (results,), baseline)
    assert evals.check(cases, (results,), readme, baseline) == []

    assert "no rows" in evals.check(cases, (tmp_path / "absent.jsonl",), readme, baseline)[0]
    stale = _readme(tmp_path, "| old table |", "stale.md")
    assert "does not match" in evals.check(cases, (results,), stale, baseline)[0]
    monkeypatch.setattr(evals, "BASELINE_PROMPT", evals.BASELINE_PROMPT + " Be strict.")
    problems = evals.check(cases, (results,), readme, baseline)
    assert len(problems) == 1 and "Run the eval again" in problems[0]


def test_the_interval_table_gives_each_rate_its_count_and_bounds(case, clean):
    index = {c.id: c for c in (case, clean)}
    rows = [row(case, [finding()], repeat=n) for n in range(1, 9)]
    rows += [row(case, [], repeat=n) for n in (9, 10)]
    rows += [row(clean, [], repeat=n) for n in range(1, 11)]
    table = evals._interval_table(index, rows, [("panel", "haiku")])
    # 8 of 10 caught is 49% to 94%; 0 of 10 flagged is 0% to 28% (test_stats works both).
    assert table[-1].endswith("| 8/10 (80%, 49% to 94%) | 0/10 (0%, 0% to 28%) |")
    assert evals._with_interval(0, 0) == "n/a"


def test_arms_are_compared_on_the_defects_both_ran(case, clean):
    index = {c.id: c for c in (case, clean)}
    hit, miss = [finding()], [finding(impact="question")]
    # Runs 1 to 4: only the panel catches. Run 5: only the baseline. Run 6: both. Run 7: neither.
    panel = [row(case, hit if n in (1, 2, 3, 4, 6) else miss, repeat=n) for n in range(1, 8)]
    single = [
        row(case, hit if n in (5, 6) else miss, repeat=n, arm="baseline") for n in range(1, 8)
    ]
    single.append(row(case, hit, repeat=8, arm="baseline"))  # the panel has no run 8
    got = evals.paired(index, panel, single)
    assert got == {"pairs": 7, "both": 1, "neither": 1, "only_a": 4, "only_b": 1, "p": 0.375}

    arms = [("panel", "haiku"), ("baseline", "haiku")]
    table = evals._paired_table(index, panel + single, arms)
    assert table[-1] == "| panel (haiku) | baseline (haiku) | 7 | 1 | 4 | 1 | 1 | 0.38 |"
    assert evals._paired_table(index, panel, arms) == []
    assert "Exact McNemar p" in evals.render_report([case, clean], panel + single)


def _scores(caught=80, defects=84, flagged=18, clean_runs=33):
    return {
        "panel (haiku)": {
            "caught_actionable": caught,
            "defects": defects,
            "clean_flagged": flagged,
            "clean_runs": clean_runs,
        }
    }


def test_the_gate_fails_on_a_score_outside_the_baselines_interval():
    # 80/84 has a 95% interval of 88% to 98%; 18/33 has one of 38% to 70%.
    was = _scores()
    assert evals.gate(was, was) == []
    # The lower bound is 88.4%: 75 of 84 (89.3%) is inside it, 74 of 84 (88.1%) is not.
    assert evals.gate(was, _scores(caught=75, flagged=23)) == []
    assert evals.gate(was, _scores(caught=84, flagged=0)) == []  # better is never a problem

    low = evals.gate(was, _scores(caught=74))
    assert len(low) == 1 and "defects caught" in low[0] and "at least 88%" in low[0]
    high = evals.gate(was, _scores(flagged=24))  # 72.7%, above
    assert len(high) == 1 and "clean cases flagged" in high[0] and "at most 70%" in high[0]


def test_the_gate_names_an_arm_measured_on_one_side_only():
    was = _scores()
    assert "no baseline" in evals.gate({}, was)[0]
    assert "no rows for it" in evals.gate(was, {})[0]
    # A rate with no trials is not compared: a run of defect cases only has no clean rate.
    assert evals.gate(was, _scores(flagged=0, clean_runs=0)) == []


def test_check_fails_when_the_results_score_below_the_committed_baseline(case, clean, tmp_path):
    cases = [case, clean]
    version = evals.prompt_version("baseline")

    def stored(name, caught):
        rows = [
            {
                **row(case, [finding()] if n <= caught else [], repeat=n, arm="baseline"),
                "prompt_version": version,
            }
            for n in range(1, 21)
        ]
        path = tmp_path / name
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return path, _readme(tmp_path, evals.render_report(cases, rows).strip(), f"{name}.md")

    good, good_readme = stored("good.jsonl", 20)
    baseline = tmp_path / "baseline.json"
    evals.write_baseline(cases, (good,), baseline)
    assert json.loads(baseline.read_text())["arms"] == {
        "baseline (haiku)": {
            "caught_actionable": 20,
            "defects": 20,
            "clean_flagged": 0,
            "clean_runs": 0,
        }
    }
    assert evals.check(cases, (good,), good_readme, baseline) == []

    # 20/20 has a lower bound of 84%: 17 of 20 passes, 16 of 20 does not.
    near, near_readme = stored("near.jsonl", 17)
    assert evals.check(cases, (near,), near_readme, baseline) == []
    worse, worse_readme = stored("worse.jsonl", 16)
    problems = evals.check(cases, (worse,), worse_readme, baseline)
    assert len(problems) == 1 and "baseline (haiku): defects caught" in problems[0]

    # Accepting the lower score is rewriting the baseline in the same change.
    evals.write_baseline(cases, (worse,), baseline)
    assert evals.check(cases, (worse,), worse_readme, baseline) == []


def test_the_committed_results_match_the_prompts_and_the_readme():
    """The gate: a reviewer prompt may not change without a new run."""
    assert evals.check(evals.load_cases()) == []


def test_a_label_edit_after_a_run_fails_check_and_reruns_the_case(tmp_path, monkeypatch):
    case_dir = _case_dir(tmp_path, "")
    case = evals.load_case(case_dir)
    calls = []

    def fake_run_one(case, arm, repeat, model):
        calls.append(evals.case_version(case))
        return {
            **row(case, [], repeat=repeat, arm=arm),
            "prompt_version": evals.prompt_version(arm),
            "case_version": evals.case_version(case),
        }

    monkeypatch.setattr(evals, "run_one", fake_run_one)
    results = tmp_path / "r.jsonl"
    evals.run([case], "baseline", 1, "haiku", results, workers=1)
    evals.run([case], "baseline", 1, "haiku", results, workers=1)
    assert len(calls) == 1

    spec = case_dir / "case.toml"
    spec.write_text(spec.read_text().replace('["correctness"]', '["correctness", "safety"]'))
    edited = evals.load_case(case_dir)

    problems = evals._stale_cases([edited], evals.read_rows(results))
    assert len(problems) == 1 and problems[0].startswith("stale rows: ")

    evals.run([edited], "baseline", 1, "haiku", results, workers=1)
    assert len(calls) == 2 and calls[0] != calls[1]
    assert evals._stale_cases([edited], evals.read_rows(results)) == []


def test_case_version_follows_the_files_and_the_matching_rule(tmp_path, monkeypatch):
    case = evals.load_case(_case_dir(tmp_path, ""))
    before = evals.case_version(case)
    monkeypatch.setattr(evals, "LINE_TOLERANCE", evals.LINE_TOLERANCE + 1)
    assert evals.case_version(case) != before
    monkeypatch.undo()
    path = case.root / case.files[0]
    path.write_text(path.read_text() + "\n# changed\n")
    assert evals.case_version(case) != before


def test_a_row_with_no_case_version_is_reported_as_legacy(case):
    legacy = row(case, [finding()])
    del legacy["case_version"]
    problems = evals._stale_cases([case], [legacy])
    assert len(problems) == 1 and problems[0].startswith("legacy rows: ")


def test_usable_rows_are_those_with_no_reviewer_error(case, clean):
    rows = [
        row(case, [finding()], repeat=1),
        row(case, [], repeat=2),
        {**row(case, [], repeat=3), "errors": ["safety: error_max_turns"]},
    ]
    s = evals.summarise({c.id: c for c in (case, clean)}, rows)
    assert (s["runs"], s["usable"]) == (3, 2)
    assert (s["caught"], s["defects"]) == (1, 3)
    assert (s["usable_caught"], s["usable_defects"]) == (1, 2)
    assert "usable 2/3" in evals.render_report([case, clean], rows)


def test_one_unreported_cost_is_counted_and_flags_the_arm(case, monkeypatch):
    def fake_review(config):
        config.usage.append(ScanUsage("safety", 0.5, 1, 1, input_tokens=10, output_tokens=2))
        config.usage.append(ScanUsage("testing", None, 1, 1, unpriced=True))
        return {"raw": [], "findings": [], "errors": []}

    case.root.joinpath("src").mkdir()
    monkeypatch.setitem(evals._ARMS, "baseline", fake_review)
    result = evals.run_one(case, "baseline", 1, "haiku")

    assert result["queries_unpriced"] == 1
    assert result["cost_usd"] == 0.5
    assert (result["input_tokens"], result["output_tokens"]) == (10, 2)
    assert result["cache_read_tokens"] is None
    assert "1 unpriced queries" in evals.render_report([case], [result])


def _pr_case(root, name="pr-7", pr=7, closes="[]", label="accepted"):
    case_dir = root / name
    (case_dir / "files").mkdir(parents=True)
    (case_dir / "files" / "a.py").write_text("x = 1\n")
    (case_dir / "case.toml").write_text(f'label = "{label}"\npr = {pr}\ncloses = {closes}\n')
    return case_dir


@pytest.mark.parametrize(("pr", "closes"), [(149, "[]"), (7, "[149]")])
def test_a_pr_already_cited_by_a_real_case_is_refused(tmp_path, pr, closes):
    cases_dir = tmp_path / "cases"
    (cases_dir / "one").mkdir(parents=True)
    (cases_dir / "one" / "case.toml").write_text('origin = "real: the bug fixed in #149"\n')
    _pr_case(tmp_path / "prs", pr=pr, closes=closes)

    with pytest.raises(ValueError, match="#149"):
        evals.load_pr_cases(tmp_path / "prs", cases_dir)


def test_the_committed_pr_cases_load():
    assert len(evals.load_pr_cases()) >= 20


@pytest.mark.parametrize(
    ("name", "skipped"),
    [
        ("src/a.py", False),
        (".claude/skills/x/SKILL.md", True),
        ("review/__pycache__/cli.cpython-312.pyc", True),
        (".ruff_cache/0.16.0/123", True),
        ("docs/loop.svg", True),
        ("uv.lock", True),
    ],
)
def test_a_pr_case_leaves_out_caches_and_generated_files(name, skipped):
    assert pr_cases._skipped(name) is skipped


def test_pr_rows_are_reported_per_outcome_and_kept_out_of_the_other_rates(tmp_path, clean):
    _pr_case(tmp_path / "prs")
    (tmp_path / "cases").mkdir()
    (revision,) = evals.load_pr_cases(tmp_path / "prs", tmp_path / "cases")
    rows = [
        row(revision, [finding(file="a.py")], repeat=1),
        row(revision, [], repeat=2),
    ]
    report = evals.render_report([clean, revision], rows + [row(clean, [])])

    assert "| accepted | panel (haiku) | 1 | 1/2 (50%) | 1/2 (50%) |" in report
    assert evals.scores([clean, revision], rows) == {}


def test_a_pr_case_is_built_from_the_merge_base(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        done = subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout.strip()

    def commit(name, text):
        (repo / name).write_text(text)
        git("add", name)
        git("-c", "core.hooksPath=/dev/null", "commit", "-qm", name)

    git("init", "-q", "-b", "main")
    commit("base.py", "a = 1\n")
    git("checkout", "-qb", "topic")
    commit("feature.py", "b = 2\n")
    revision = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    commit("elsewhere.py", "c = 3\n")

    case_dir = pr_cases.build_case(
        repo, 7, "main", revision, "accepted", "merged", [], tmp_path / "out"
    )

    assert sorted(p.name for p in (case_dir / "files").iterdir()) == ["change.diff", "feature.py"]
    assert "elsewhere" not in (case_dir / "files" / "change.diff").read_text()

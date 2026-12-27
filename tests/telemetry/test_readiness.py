"""The readiness check reads an issue form and says why the issue cannot start (#208)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from telemetry import readiness as r

FORMS = Path(__file__).resolve().parents[2] / ".github" / "ISSUE_TEMPLATE"


def _body(
    done: str = "- [ ] `--since` is accepted",
    files: str = "src/review/cli.py",
    verify: str = "uv run pytest tests/review -q",
    size: str = "M",
    done_heading: str = "Acceptance criteria",
) -> str:
    return (
        f"### The problem\n\nIt is slow.\n\n### {done_heading}\n\n{done}\n\n"
        f"### Files\n\n{files}\n\n### Verify\n\n{verify}\n\n### Size\n\n{size}\n"
    )


def _labels(form: str) -> list[str]:
    return re.findall(r"^      label: (.+)$", (FORMS / f"{form}.yml").read_text(), re.MULTILINE)


@pytest.mark.parametrize("form", sorted(r.DONE_HEADINGS))
def test_every_form_asks_for_what_the_check_reads(form: str) -> None:
    assert {r.DONE_HEADINGS[form], "Files", "Verify", "Size"} <= set(_labels(form))


def test_every_form_is_covered() -> None:
    assert {p.stem for p in FORMS.glob("*.yml")} - {"config"} == set(r.DONE_HEADINGS)


@pytest.mark.parametrize("heading", r.DONE_HEADINGS.values())
def test_a_filled_in_form_is_ready(heading: str) -> None:
    assert r.readiness(_body(done_heading=heading)) == []


@pytest.mark.parametrize("empty", ["", "_No response_", "TBD", "- [ ] ", "n/a"])
def test_an_empty_field_is_named(empty: str) -> None:
    assert r.readiness(_body(files=empty)) == ["Files is empty"]
    assert r.readiness(_body(verify=empty)) == ["Verify is empty"]
    assert r.readiness(_body(size=empty)) == ["Size is empty"]
    (reason,) = r.readiness(_body(done=empty))
    assert reason.startswith("nothing says when it is done")


@pytest.mark.parametrize(
    "command",
    [
        "uv run pytest",
        "`uv run ruff check`",
        "```\nuv run pytest\n```",
        "$ make test",
        "PYTHONPATH=src pytest -q",
        "cd web && npm test",
        "./src/tools/hygiene.sh",
        "src/tools/hygiene.sh --check",
        'uv run pytest -k "the slow one is skipped"',
        "! grep -rn TODO src",
        "uv run pytest && uv run ruff check",
    ],
)
def test_a_command_is_accepted(command: str) -> None:
    assert r.readiness(_body(verify=command)) == []


@pytest.mark.parametrize(
    "text",
    [
        "make sure the tests pass",
        "test that it works",
        "uv run pytest passes",
        "the dashboard shows the count",
        "look at the page",
        "uv run pytest\nuv run ruff check",
        'uv run pytest -k "open',
        "cd web",
        "FOO=1",
    ],
)
def test_text_that_is_not_one_command_is_rejected(text: str) -> None:
    (reason,) = r.readiness(_body(verify=text))
    assert reason.startswith("Verify ")


def test_size_l_says_to_split() -> None:
    assert r.readiness(_body(size="L")) == ["Size is L: split it"]
    assert r.readiness(_body(size="XL")) == ["Size is 'XL', not S or M"]


def test_an_old_issue_gives_every_reason() -> None:
    assert len(r.readiness("### The problem\n\nIt is slow.")) == 4
    assert len(r.readiness("")) == 4


def test_a_heading_inside_a_fence_is_not_a_field() -> None:
    body = "### Evidence\n\n```shell\n### Files\nsrc/a.py\n```\n"
    assert "Files is empty" in r.readiness(body)


def test_the_command_reports_and_exits(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "body.md"
    path.write_text(_body())
    assert r.main(["--body-file", str(path)]) == 0
    assert "ready" in capsys.readouterr().out
    path.write_text(_body(size="L"))
    assert r.main(["--body-file", str(path)]) == 1
    assert "not ready\n  - Size is L: split it" in capsys.readouterr().out


def test_an_issue_that_cannot_be_read_is_not_reported_as_not_ready(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr="no such issue")
    monkeypatch.setattr(r.subprocess, "run", lambda *a, **k: failed)
    assert r.main(["999", "--repo", "someone/thing"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no such issue" in captured.err


def test_criteria_lists_each_done_item_the_verify_command_and_unticked_boxes() -> None:
    body = (
        "### Acceptance criteria\n\n- [x] the label moves\n- [ ] the board moves\n\n"
        "### Verify\n\nuv run pytest tests/telemetry\n\n"
        "### Notes\n\n- [ ] follow up on the cache\n"
    )

    found = r.criteria(body)

    assert found["done"] == ["the label moves", "the board moves"]
    assert found["verify"] == "uv run pytest tests/telemetry"
    assert found["unticked"] == ["the board moves", "follow up on the cache"]


def test_criteria_keeps_a_prose_answer_whole_and_names_nothing_for_an_empty_body() -> None:
    assert r.criteria("### Done when\n\nThe page loads\nin a second.")["done"] == [
        "The page loads in a second."
    ]
    assert r.criteria("just a sentence") == {"done": [], "verify": "", "unticked": []}


def test_the_criteria_flag_exits_1_only_when_the_body_names_nothing(tmp_path: Path) -> None:
    empty = tmp_path / "empty.md"
    empty.write_text("just a sentence")
    listed = tmp_path / "listed.md"
    listed.write_text("- [ ] one thing left")

    assert r.main(["--body-file", str(empty), "--criteria"]) == 1
    assert r.main(["--body-file", str(listed), "--criteria"]) == 0

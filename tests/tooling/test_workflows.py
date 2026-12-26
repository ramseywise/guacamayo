"""The GitHub workflows' token, checkout and dependency settings (#200, #201, #202).

Read as text, as src/tools/check_ci_pins.py reads them: the repo has no YAML parser, and
each rule here is about a line being present where it belongs.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
ALL = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
# Workflows that only read: their checkouts keep no token in .git/config.
READ_ONLY = ("ci.yml", "launchd-jobs.yml")


def _steps(text: str) -> list[list[str]]:
    """Each `- ` list item under a `steps:` key, as its lines."""
    steps: list[list[str]] = []
    indent: int | None = None
    for line in text.splitlines():
        if re.match(r"^\s*steps:\s*$", line):
            indent = None
            steps.append([])  # sentinel, dropped below
            continue
        item = re.match(r"^(\s*)- ", line)
        if item and (indent is None or len(item[1]) == indent) and steps:
            indent = len(item[1])
            steps.append([line])
        elif steps and steps[-1] and line.strip() and indent is not None:
            if len(line) - len(line.lstrip()) > indent:
                steps[-1].append(line)
            else:
                indent = None
                steps.append([])
    return [s for s in steps if s]


def _job(text: str, name: str) -> str:
    start = re.search(rf"^  {re.escape(name)}:\s*$", text, re.MULTILINE)
    assert start, f"no job {name}"
    rest = text[start.end() :]
    end = re.search(r"^  \S", rest, re.MULTILINE)
    return rest[: end.start()] if end else rest


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.name)
def test_every_workflow_states_its_token_permissions(path: Path) -> None:
    assert re.search(r"^permissions:", path.read_text(encoding="utf-8"), re.MULTILINE), path.name


@pytest.mark.parametrize("name", READ_ONLY)
def test_read_only_workflows_ask_for_contents_read_and_no_more(name: str) -> None:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    block = re.search(r"^permissions:\s*\n((?:  .*\n)+)", text, re.MULTILINE)
    assert block and block[1].split() == ["contents:", "read"]


@pytest.mark.parametrize("name", READ_ONLY)
def test_read_only_workflows_drop_checkout_credentials(name: str) -> None:
    checkouts = [
        s for s in _steps((WORKFLOWS / name).read_text(encoding="utf-8"))
        if re.search(r"uses:\s*actions/checkout@", s[0])
    ]  # fmt: skip
    assert checkouts, name
    for step in checkouts:
        assert any(re.match(r"^\s*persist-credentials:\s*false\s*$", ln) for ln in step), step


def test_the_gate_job_audits_the_lockfile_and_reports_it() -> None:
    gate = _job((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"), "gate")
    audit = [s for s in _steps(gate) if any("pip-audit" in ln for ln in s)]
    assert len(audit) == 1
    body = "\n".join(audit[0])
    assert "uv export --frozen" in body and "--require-hashes" in body
    assert re.search(r"pip-audit@\d+\.\d+\.\d+", body), "pip-audit is pinned to a version"
    assert "GITHUB_STEP_SUMMARY" in body
    # Report only, with a written date for making it blocking.
    assert re.search(r"continue-on-error:\s*true", body)
    assert re.search(r"report only until \d{4}-\d{2}-\d{2}", body)


def test_the_update_bot_covers_actions_and_python_with_a_release_age_rule() -> None:
    text = (REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    entries = re.split(r"^  - ", text, flags=re.MULTILINE)[1:]
    by_ecosystem = {}
    for entry in entries:
        named = re.search(r'package-ecosystem:\s*"?([\w-]+)', entry)
        assert named, entry
        by_ecosystem[named[1]] = entry
    assert {"github-actions", "uv"} <= set(by_ecosystem)
    for ecosystem, entry in by_ecosystem.items():
        assert re.search(r"cooldown:\s*\n\s+default-days:\s*[1-9]", entry), ecosystem
    assert "security updates ignore the" in text, "the exception is written down"

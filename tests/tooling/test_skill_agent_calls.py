"""Every `Agent(` call a skill shows must name its agent type (#190).

`agentType:` is not a parameter of the Agent tool, and an untyped spawn runs as the
default agent on the most expensive model, unattributable in telemetry.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_CALL = re.compile(r"\bAgent\(([^)]*)\)")


def _skill_files() -> list[Path]:
    return sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md"))


def test_no_skill_uses_agenttype() -> None:
    hits = [
        f"{path.parent.name}:{n}"
        for path in _skill_files()
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if "agentType" in line
    ]
    assert hits == []


def test_every_agent_call_names_a_subagent_type() -> None:
    hits = [
        f"{path.parent.name}:{n}: {line.strip()}"
        for path in _skill_files()
        for n, line in enumerate(path.read_text().splitlines(), 1)
        for call in AGENT_CALL.findall(line)
        # `Agent(...)` with arguments is a call; a bare mention in prose is not.
        if ":" in call and "subagent_type" not in call
    ]
    assert hits == []


def test_named_agent_types_exist() -> None:
    builtin = {"general-purpose", "Explore", "Plan", "claude"}
    local = {p.stem for p in (ROOT / ".claude" / "agents").glob("*.md")}
    named = {
        (path.parent.name, name)
        for path in _skill_files()
        for name in re.findall(r'subagent_type: "([^"]+)"', path.read_text())
    }
    unknown = sorted((skill, name) for skill, name in named if name not in builtin | local)
    assert unknown == []

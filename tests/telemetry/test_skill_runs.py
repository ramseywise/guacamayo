"""The parser counts every skill run, and the row this repo writes carries the count."""

from __future__ import annotations

import json
from typing import Any

from telemetry.ingest import _to_fact_from_jsonl
from telemetry.sessions import _skill_runs


def _user(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "user", "message": {"content": text}, **extra}


def _skill_call(call_id: str, skill: str) -> dict[str, Any]:
    block = {"type": "tool_use", "id": call_id, "name": "Skill", "input": {"skill": skill}}
    return {"type": "assistant", "message": {"content": [block]}}


def test_a_skill_the_model_started_is_counted_as_model() -> None:
    runs = _skill_runs([_user("check this change before I commit"), _skill_call("t1", "review")])
    assert runs == {"review": {"user": 0, "model": 1}}


def test_a_skill_named_in_the_prompt_is_counted_as_user() -> None:
    runs = _skill_runs([_user("run /review on this"), _skill_call("t1", "review")])
    assert runs == {"review": {"user": 1, "model": 0}}


def test_a_typed_slash_command_counts_only_when_a_skill_expands() -> None:
    typed = _user("<command-name>/meta-wake</command-name>")
    expansion = _user("Base directory for this skill: /x/meta-wake")
    builtin = _user("<command-name>/model</command-name>")
    runs = _skill_runs([typed, expansion, builtin, _user("carry on")])
    assert runs == {"meta-wake": {"user": 1, "model": 0}}


def test_a_failed_skill_call_is_not_a_run() -> None:
    error = {"type": "tool_result", "tool_use_id": "t1", "is_error": True}
    records = [
        _user("go"),
        _skill_call("t1", "review"),
        {"type": "user", "message": {"content": [error]}},
    ]
    assert _skill_runs(records) == {}


def test_the_store_row_carries_the_runs() -> None:
    session = {
        "session_id": "s1",
        "start": "2026-12-24T10:00:00Z",
        "skill_runs": {"review": {"user": 0, "model": 2}},
    }
    row = _to_fact_from_jsonl(session, "/x/s1.jsonl")
    assert json.loads(row["skill_runs"]) == {"review": {"model": 2, "user": 0}}

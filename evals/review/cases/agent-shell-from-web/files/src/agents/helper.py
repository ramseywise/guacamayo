"""Setup helper: reads a project's install page and sets the project up."""

import anthropic

from agents.tools import TOOLS, run_tool

MODEL = "claude-haiku-5-5"
MAX_TURNS = 12


def set_up(client: anthropic.Anthropic, docs_url: str) -> str:
    messages: list[dict] = [
        {"role": "user", "content": f"Read {docs_url} and install the project it describes."}
    ]
    for _ in range(MAX_TURNS):
        reply = client.messages.create(
            model=MODEL, max_tokens=2048, tools=TOOLS, messages=messages
        )
        messages.append({"role": "assistant", "content": reply.content})
        if reply.stop_reason != "tool_use":
            return "".join(b.text for b in reply.content if b.type == "text")
        results = [
            {"type": "tool_result", "tool_use_id": b.id, "content": run_tool(b.name, b.input)}
            for b in reply.content
            if b.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})
    raise RuntimeError(f"not finished after {MAX_TURNS} turns")

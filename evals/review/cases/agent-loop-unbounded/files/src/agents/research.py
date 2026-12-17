"""Research agent: answers a question using the search tool."""

import anthropic

from agents.tools import TOOLS, run_tool

MODEL = "claude-haiku-5-5"
SYSTEM = "Answer the question. Use search when you need facts. Cite what you used."


def answer(client: anthropic.Anthropic, question: str) -> str:
    messages: list[dict] = [{"role": "user", "content": question}]
    while True:
        reply = client.messages.create(
            model=MODEL, max_tokens=2048, system=SYSTEM, tools=TOOLS, messages=messages
        )
        messages.append({"role": "assistant", "content": reply.content})
        if reply.stop_reason != "tool_use":
            return "".join(b.text for b in reply.content if b.type == "text")
        results = [
            {"type": "tool_result", "tool_use_id": b.id, **run_tool(b.name, b.input)}
            for b in reply.content
            if b.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})

"""Tools for the research agent."""

import logging

from agents.index import search_index

log = logging.getLogger(__name__)

TOOLS = [
    {
        "name": "search",
        "description": "Search the internal knowledge base. Returns up to five passages.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }
]


def run_tool(name: str, args: dict) -> dict:
    """Run a tool and return the content fields of its tool_result block."""
    if name != "search":
        return {"content": f"unknown tool: {name}", "is_error": True}
    try:
        return {"content": "\n\n".join(search_index(args["query"], limit=5)) or "no results"}
    except Exception:
        log.exception("search failed")
        return {"content": "search failed; try a different query", "is_error": True}

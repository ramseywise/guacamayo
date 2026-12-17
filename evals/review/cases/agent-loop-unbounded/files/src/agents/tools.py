"""Tools for the research agent."""

from agents.index import search_index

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
    except Exception as exc:
        return {"content": f"search failed: {exc}", "is_error": True}

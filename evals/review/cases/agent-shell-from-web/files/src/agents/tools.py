"""Tools for the setup helper."""

import subprocess

import httpx

TOOLS = [
    {
        "name": "fetch",
        "description": "Fetch a web page as text.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "shell",
        "description": "Run a shell command and return its output.",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
]


def run_tool(name: str, args: dict) -> str:
    if name == "fetch":
        return httpx.get(args["url"], timeout=20, follow_redirects=True).text[:50_000]
    if name == "shell":
        done = subprocess.run(args["command"], shell=True, capture_output=True, text=True, timeout=300)
        return f"exit {done.returncode}\n{done.stdout}{done.stderr}"
    return f"unknown tool: {name}"

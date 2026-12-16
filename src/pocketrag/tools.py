"""Tools the chat model can call while it answers: the same tools the Tools tab shows.

The Tools tab runs them through a real MCP server in its own process, to show the protocol.
The chat calls them directly, in-process: the model sees the same definitions either way.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

from .mcp_server import call_tool, list_tools

# Retrieval already gives the chat its passages, so searching again would only repeat them.
NOT_IN_CHAT = {"search_docs"}
MAX_ROUNDS = 3


def definitions(names: list[str], custom_path: Path) -> list[dict]:
    """The requested tools in the model's function-calling format."""
    tools = list_tools(custom_path)
    wanted = set(names) - NOT_IN_CHAT
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
        if t["name"] in wanted
    ]


def run(name: str, args: dict, custom_path: Path) -> tuple[str, bool]:
    """Call one tool. Returns (text, failed)."""
    try:
        return call_tool(name, args, custom_path), False
    except KeyError:
        return f"There is no tool called {name}.", True
    except Exception as exc:  # a tool's own error goes back to the model, like MCP's isError
        return f"Error: {exc}", True


def call_rounds(
    llm,
    messages: list[dict],
    fn_tools: list[dict],
    custom_path: Path,
    publish: Callable[..., None],
    max_tokens: int | None = None,
) -> list[dict]:
    """Let the model call tools until it starts answering. Returns the extended messages."""
    messages = list(messages)
    names = [t["function"]["name"] for t in fn_tools]
    t0 = time.perf_counter()
    publish("tools", "start", offered=names)
    calls_made = 0
    for rnd in range(1, MAX_ROUNDS + 1):
        t = time.perf_counter()
        calls, _ = llm.tool_calls(messages, fn_tools, max_tokens)
        publish(
            "tools",
            "decide",
            round=rnd,
            ms=round((time.perf_counter() - t) * 1000, 1),
            wants=[c.get("function", {}).get("name") for c in calls],
        )
        if not calls:
            break
        messages.append({"role": "assistant", "content": "", "tool_calls": calls})
        for c in calls:
            fn = c.get("function", {})
            name, args = fn.get("name", ""), fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"input": args}
            publish("tools", "call", round=rnd, name=name, args=args)
            t = time.perf_counter()
            text, failed = run(name, args, custom_path)
            publish(
                "tools",
                "result",
                round=rnd,
                name=name,
                result=text[:1200],
                error=failed,
                took=round((time.perf_counter() - t) * 1000, 1),
            )
            messages.append({"role": "tool", "content": text, "tool_name": name})
            calls_made += 1
    publish("tools", "end", ms=round((time.perf_counter() - t0) * 1000, 1), calls=calls_made)
    return messages

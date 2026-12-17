"""A small, real MCP server (Model Context Protocol) that speaks over stdio.

Any MCP client can use it. For example, Claude Desktop:
    {"command": "python", "args": ["-m", "pocketrag.mcp_server"]}

It is written by hand, without the MCP SDK, so the protocol stays visible: newline-delimited
JSON-RPC 2.0 on stdin and stdout. Methods: initialize, notifications/initialized, ping,
tools/list and tools/call.

Tools: search_docs (pocketrag's own hybrid retriever), calculator, get_time, get_weather
(simulated), reminders and a calendar (planner.py), and any custom tools defined in the lab.
Custom tools are read from the JSON file named by POCKETRAG_MCP_TOOLS on every call, so new
ones appear without a restart.
"""

from __future__ import annotations

import ast
import json
import math
import operator
import os
import re
import sys
import zlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import __version__, planner

PROTOCOL = "2025-06-18"

BUILTIN = [
    {
        "name": "search_docs",
        "description": "Search the active knowledge base and return the most relevant passages, "
        "each with its file and section. Use it for questions the documents can "
        "answer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for"},
                "k": {"type": "integer", "description": "How many passages (1-8)", "default": 3},
            },
            "required": ["query"],
        },
    },
    {
        "name": "calculator",
        "description": "Evaluate an arithmetic expression exactly, e.g. '37 * 91' or "
        "'sqrt(2) * 10'. Supports + - * / // % ** and sqrt, abs, round, log, "
        "sin, cos, pi, e.",
        "inputSchema": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
    },
    {
        "name": "get_time",
        "description": "The current date and time in a time zone, e.g. 'Australia/Sydney'. "
        "Without one, the user's own.",
        "inputSchema": {
            "type": "object",
            "properties": {"timezone": {"type": "string", "description": "IANA time zone"}},
        },
    },
    {
        "name": "get_weather",
        "description": "Current weather for a city. (Simulated: made-up but consistent data.)",
        "inputSchema": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
]
BUILTIN += planner.TOOLS
BUILTIN_NAMES = {t["name"] for t in BUILTIN}


def custom_tools(path: str | Path | None = None) -> list[dict]:
    path = path or os.environ.get("POCKETRAG_MCP_TOOLS")
    if not path or not Path(path).is_file():
        return []
    try:
        tools = json.loads(Path(path).read_text())
    except ValueError:
        return []
    return [t for t in tools if isinstance(t, dict) and t.get("name") not in BUILTIN_NAMES]


def list_tools(custom_path: str | Path | None = None) -> list[dict]:
    return [
        *BUILTIN,
        *(
            {k: t.get(k) for k in ("name", "description", "inputSchema")}
            for t in custom_tools(custom_path)
        ),
    ]


# -- tools -----------------------------------------------------------------------------
_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
_FUNCS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "log": math.log,
    "sin": math.sin,
    "cos": math.cos,
}
_NAMES = {"pi": math.pi, "e": math.e}


def calculate(expression: str) -> float | int:
    """Arithmetic only: the expression is parsed, never executed as code."""
    if len(expression) > 200:
        raise ValueError("Expression too long")

    def ev(n: ast.AST):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            left, right = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Exponent too large")
            return _OPS[type(n.op)](left, right)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in _FUNCS
            and not n.keywords
        ):
            return _FUNCS[n.func.id](*(ev(a) for a in n.args))
        if isinstance(n, ast.Name) and n.id in _NAMES:
            return _NAMES[n.id]
        raise ValueError(f"Not allowed in an expression: {type(n).__name__}")

    return ev(ast.parse(expression, mode="eval"))


def _weather(city: str) -> str:
    seed = zlib.crc32(city.strip().lower().encode())
    sky = ["clear", "partly cloudy", "overcast", "light rain", "windy", "foggy"][seed % 6]
    return (
        f"{city.strip().title()}: {8 + seed % 24}°C, {sky}, humidity {35 + seed % 55}%. "
        "(Simulated data from the lab's MCP server.)"
    )


def _search(query: str, k: int) -> str:
    from .config import Settings
    from .embeddings import build_embedder
    from .retrieval import Retriever
    from .store import VectorStore

    s = Settings()
    db = os.environ.get("POCKETRAG_MCP_DB") or str(s.db_path)
    hits = Retriever(VectorStore(db), build_embedder(s.embedder, s)).search(
        query, k=max(1, min(int(k), 8))
    )
    if not hits:
        return "No passages found."
    return "\n\n".join(
        f"[{i}] {h.chunk.source} · {h.chunk.heading}\n{h.chunk.text[:900]}"
        for i, h in enumerate(hits, 1)
    )


def _render(template: str, args: dict) -> str:
    """Fill {name} placeholders with the call's arguments. Nothing else is interpreted."""
    return re.sub(
        r"\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: str(args.get(m.group(1), "")), template
    )


def call_tool(name: str, args: dict, custom_path: str | Path | None = None) -> str:
    if name == "calculator":
        return str(calculate(str(args.get("expression", ""))))
    if name == "get_time":
        tz = str(args.get("timezone") or planner.zone().key)
        try:
            now = datetime.now(ZoneInfo(tz))
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown time zone: {tz}") from None
        return now.strftime(f"%A %d %B %Y, %H:%M ({tz})")
    if name == "get_weather":
        return _weather(str(args.get("city", "")))
    if name in planner.NAMES:
        return planner.Planner(planner.path_beside(custom_path)).call(name, args)
    if name == "search_docs":
        return _search(str(args.get("query", "")), args.get("k", 3) or 3)
    for t in custom_tools(custom_path):
        if t.get("name") == name:
            return _render(str(t.get("response", "")), args)
    raise KeyError(name)


# -- protocol --------------------------------------------------------------------------
def handle(msg: dict) -> dict | None:
    """One JSON-RPC message in, one response out (None for notifications)."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None

    def ok(result) -> dict:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code: int, text: str) -> dict:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        return ok(
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "pocketrag-lab", "version": __version__},
                "instructions": "Tools for the pocketrag lab: document search and a few "
                "small utilities.",
            }
        )
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": list_tools()})
    if method == "tools/call":
        p = msg.get("params") or {}
        try:
            text = call_tool(str(p.get("name")), p.get("arguments") or {})
        except KeyError:
            return err(-32602, f"Unknown tool: {p.get('name')}")
        except Exception as exc:  # a tool failure is a result the model can read, not a crash
            return ok(
                {"content": [{"type": "text", "text": f"Tool error: {exc}"}], "isError": True}
            )
        return ok({"content": [{"type": "text", "text": text}], "isError": False})
    return err(-32601, f"Method not found: {method}")


def main() -> None:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
        else:
            resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

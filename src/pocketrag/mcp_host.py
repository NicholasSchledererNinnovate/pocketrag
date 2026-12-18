"""The MCP host: starts the MCP server as its own process, and runs the model's tool loop.

Every message on every connection is yielded as an event, so the lab can draw the sequence:

    host → server   initialize, tools/list, tools/call   JSON-RPC over the process's stdin/stdout
    host → model    the conversation plus tool definitions   HTTP to Ollama /api/chat
    model → host    either a final answer or a request to call tools

The model never talks to the MCP server. It only writes "please call X with these arguments";
the host makes the call and hands the result back as a `tool` message.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx

from . import __version__
from .mcp_server import PROTOCOL

SYSTEM = (
    "You are a helpful assistant with access to tools. Call a tool when it would help "
    "you answer; you may call several. When you have what you need, answer briefly and "
    "say which tool results you used."
)


class StdioClient:
    """Talks JSON-RPC to an MCP server running as a child process."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "pocketrag.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env={**os.environ, **(env or {})},
        )
        self._id = 0

    @property
    def pid(self) -> int:
        return self.proc.pid

    def make(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        msg = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        return msg

    def exchange(self, req: dict) -> dict:
        self._write(req)
        while True:
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read()[-800:] if self.proc.stderr else ""
                raise RuntimeError(f"The MCP server exited. {err}".strip())
            msg = json.loads(line)
            if msg.get("id") == req["id"]:
                return msg

    def notify(self, method: str) -> dict:
        msg = {"jsonrpc": "2.0", "method": method}
        self._write(msg)
        return msg

    def _write(self, msg: dict) -> None:
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def handshake(client: StdioClient) -> tuple[dict, dict]:
    req = client.make(
        "initialize",
        {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "pocketrag-host", "version": __version__},
        },
    )
    return req, client.exchange(req)


def list_tools(env: dict[str, str] | None = None) -> list[dict]:
    client = StdioClient(env)
    try:
        handshake(client)
        client.notify("notifications/initialized")
        return client.exchange(client.make("tools/list"))["result"]["tools"]
    finally:
        client.close()


def _text(resp: dict) -> str:
    if "error" in resp:
        return f"Error {resp['error'].get('code')}: {resp['error'].get('message')}"
    parts = resp.get("result", {}).get("content", [])
    return "\n".join(p.get("text", "") for p in parts if p.get("type") == "text")


def run_agent(
    question: str,
    *,
    ollama_url: str,
    model: str,
    enabled: list[str] | None = None,
    env: dict[str, str] | None = None,
    max_rounds: int = 4,
) -> Iterator[dict]:
    t0 = time.perf_counter()

    def ev(frm: str, to: str, kind: str, title: str, payload=None, **extra) -> dict:
        return {
            "t": round((time.perf_counter() - t0) * 1000, 1),
            "from": frm,
            "to": to,
            "kind": kind,
            "title": title,
            "payload": payload,
            **extra,
        }

    client = StdioClient(env)
    yield ev(
        "host",
        "server",
        "spawn",
        f"Start the MCP server as a separate process (pid {client.pid})",
        {"command": [sys.executable, "-m", "pocketrag.mcp_server"], "transport": "stdio"},
    )
    try:
        req = client.make(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "pocketrag-host", "version": __version__},
            },
        )
        t = time.perf_counter()
        yield ev("host", "server", "rpc", "initialize: agree on a protocol version", req)
        resp = client.exchange(req)
        yield ev(
            "server",
            "host",
            "result",
            "Server introduces itself and its capabilities",
            resp,
            ms=round((time.perf_counter() - t) * 1000, 1),
        )
        yield ev(
            "host",
            "server",
            "notify",
            "notifications/initialized (no reply expected)",
            client.notify("notifications/initialized"),
        )
        req, t = client.make("tools/list"), time.perf_counter()
        yield ev("host", "server", "rpc", "tools/list: which tools do you have?", req)
        resp = client.exchange(req)
        tools = resp["result"]["tools"]
        yield ev(
            "server",
            "host",
            "result",
            f"{len(tools)} tools, each with a name, description and JSON schema",
            resp,
            ms=round((time.perf_counter() - t) * 1000, 1),
        )
        if enabled is not None:
            tools = [x for x in tools if x["name"] in enabled]
        fn_tools = [
            {
                "type": "function",
                "function": {
                    "name": x["name"],
                    "description": x.get("description") or "",
                    "parameters": x.get("inputSchema") or {"type": "object", "properties": {}},
                },
            }
            for x in tools
        ]
        yield ev(
            "host",
            "host",
            "convert",
            f"Rewrite {len(fn_tools)} MCP tools in the model's function-calling format",
            fn_tools,
        )

        http = httpx.Client(base_url=ollama_url, timeout=300)
        try:
            tpl = http.post("/api/show", json={"model": model}).json().get("template", "")
        except (httpx.HTTPError, ValueError):
            tpl = ""
        if tpl:
            yield ev(
                "host",
                "model",
                "template",
                "The model's chat template: how tool definitions become plain text in its prompt",
                {"template": tpl},
            )

        messages: list[dict] = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": question},
        ]
        for rnd in range(1, max_rounds + 1):
            body = {
                "model": model,
                "messages": messages,
                "tools": fn_tools,
                "stream": False,
                "options": {"temperature": 0, "num_ctx": 8192},
            }
            yield ev(
                "host",
                "model",
                "model-request",
                f"Round {rnd}: the conversation so far, plus {len(fn_tools)} tool definitions",
                body,
                round=rnd,
            )
            t = time.perf_counter()
            r = http.post("/api/chat", json=body)
            r.raise_for_status()
            j = r.json()
            msg = j.get("message", {})
            calls = msg.get("tool_calls") or []
            usage = {
                "prompt_tokens": j.get("prompt_eval_count"),
                "answer_tokens": j.get("eval_count"),
                "ms": round((time.perf_counter() - t) * 1000, 1),
            }
            title = (
                "The model asks the host to call "
                + ", ".join(c.get("function", {}).get("name", "?") for c in calls)
                if calls
                else "The model answers without calling a tool"
                if rnd == 1
                else "The model writes its final answer"
            )
            yield ev(
                "model", "host", "model-response", title, {"message": msg}, round=rnd, usage=usage
            )
            messages.append({k: msg[k] for k in ("role", "content", "tool_calls") if k in msg})
            if not calls:
                yield ev("host", "user", "answer", "Answer", {"text": msg.get("content", "")})
                return
            for c in calls:
                fn = c.get("function", {})
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {"input": args}
                req, t = (
                    client.make("tools/call", {"name": fn.get("name"), "arguments": args}),
                    time.perf_counter(),
                )
                yield ev("host", "server", "rpc", f"tools/call {fn.get('name')}", req, round=rnd)
                resp = client.exchange(req)
                text = _text(resp)
                is_err = "error" in resp or resp.get("result", {}).get("isError")
                yield ev(
                    "server",
                    "host",
                    "result",
                    f"{fn.get('name')} returned "
                    f"{'an error' if is_err else str(len(text)) + ' characters'}",
                    resp,
                    round=rnd,
                    ms=round((time.perf_counter() - t) * 1000, 1),
                    error=bool(is_err),
                )
                messages.append({"role": "tool", "content": text, "tool_name": fn.get("name")})
                yield ev(
                    "host",
                    "host",
                    "append",
                    "Add the result to the conversation as a 'tool' message",
                    messages[-1],
                    round=rnd,
                )
        yield ev(
            "host",
            "user",
            "answer",
            f"Stopped after {max_rounds} rounds without a final answer",
            {"text": ""},
        )
    except Exception as exc:  # report, don't crash the stream
        yield ev("host", "user", "error", f"{type(exc).__name__}: {exc}")
    finally:
        client.close()
        yield ev("host", "server", "exit", "Close the server's stdin; the process exits")

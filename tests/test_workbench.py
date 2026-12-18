"""The lab's tabs: knowledge base, context budget, model queue and the MCP server."""

import threading
import time

import pytest
from fastapi.testclient import TestClient
from test_pipeline import FakeLLM

from pocketrag.chunking import Chunk
from pocketrag.config import Settings
from pocketrag.context import fit_context
from pocketrag.mcp_host import list_tools
from pocketrag.mcp_server import calculate, handle
from pocketrag.modelqueue import ModelQueue, QueueFull
from pocketrag.server import create_app
from pocketrag.store import Hit


def client(retriever, tmp_path):
    s = Settings(ollama_url="http://127.0.0.1:9", db_path=tmp_path / "main.db")
    return TestClient(create_app(s, retriever=retriever, llm=FakeLLM()))


# -- knowledge base --------------------------------------------------------------------
def test_upload_index_and_ask_a_new_collection(retriever, tmp_path):
    c = client(retriever, tmp_path)
    col = c.post("/kb", json={"name": "My notes"}).json()
    assert col["slug"] == "my-notes" and col["chunks"] == 0
    r = c.post(
        "/kb/my-notes/files",
        params={"name": "rocket-log.md"},
        content=b"# Rocket log\n\nOur rocket burns kerosene and liquid oxygen.\n",
    )
    assert r.status_code == 201 and r.json()["index"]["added"] == 1
    files = c.get("/kb/my-notes/files").json()
    assert files["items"][0]["name"] == "rocket-log.md" and files["items"][0]["chunks"] >= 1
    chunks = c.get("/kb/my-notes/chunks", params={"source": "rocket-log.md"}).json()["chunks"]
    assert "kerosene" in chunks[0]["text"]
    body = c.post(
        "/ask", json={"question": "What does a rocket burn?", "collection": "my-notes"}
    ).json()
    assert {s["source"] for s in body["sources"]} == {"rocket-log.md"}
    assert c.delete("/kb/my-notes/files/rocket-log.md").json()["index"]["removed"] == 1
    assert c.delete("/kb/my-notes").status_code == 200
    assert c.get("/kb/my-notes/files").status_code == 404


def test_bundled_collection_is_read_only_and_types_are_checked(retriever, tmp_path):
    c = client(retriever, tmp_path)
    r = c.post("/kb/fastapi-docs/files", params={"name": "x.md"}, content=b"hi")
    assert r.status_code == 403
    c.post("/kb", json={"name": "Notes"})
    assert c.post("/kb/notes/files", params={"name": "x.exe"}, content=b"hi").status_code == 400
    assert c.post("/ask", json={"question": "q", "collection": "nope"}).status_code == 404


def test_oversized_upload_is_refused_without_buffering_it(retriever, tmp_path):
    from pocketrag.kb import MAX_UPLOAD

    c = client(retriever, tmp_path)
    c.post("/kb", json={"name": "Notes"})

    def chunks():  # no content-length, so the server has to count as it reads
        for _ in range(MAX_UPLOAD // 65536 + 2):
            yield b"x" * 65536

    r = c.post("/kb/notes/files", params={"name": "big.md"}, content=chunks())
    assert r.status_code == 413
    assert c.get("/kb/notes/files").json()["items"] == []


# -- context window --------------------------------------------------------------------
def _hits(n):
    return [Hit(Chunk(f"f{i}.md", 0, f"Section {i}", "word " * 200), 1.0) for i in range(1, n + 1)]


def _history(turns):
    out = []
    for t in range(turns):
        out += [
            {"role": "user", "content": f"question {t} " * 40},
            {"role": "assistant", "content": f"answer {t} " * 80},
        ]
    return out


def test_fit_drops_whole_oldest_turns_first():
    fit = fit_context("system", _history(4), _hits(3), "now?", window=1400, reserve=200)
    dropped = [p for p in fit.parts if p["dropped"]]
    assert dropped and all(p["kind"] == "history" for p in dropped)
    assert dropped[0]["turn"] == 1 and len(fit.history) % 2 == 0
    assert fit.used <= 1200 and len(fit.hits) == 3


def test_fit_passages_strategy_and_none():
    fit = fit_context(
        "s", _history(2), _hits(5), "q", window=1300, reserve=200, strategy="passages"
    )
    dropped = [p["n"] for p in fit.parts if p["dropped"]]
    assert 5 in dropped and 1 not in dropped  # lowest-ranked passages go first
    assert len(fit.history) == 4
    over = fit_context("s", _history(4), _hits(5), "q", window=600, strategy="none")
    assert not any(p["dropped"] for p in over.parts) and over.report()["over"] > 0


def test_ask_reports_the_context_plan(retriever, tmp_path):
    c = client(retriever, tmp_path)
    seen = []
    c.app.state.bus.publish = lambda node, state, **d: seen.append((node, state, d))
    c.post(
        "/ask",
        json={
            "question": "What does a rocket burn?",
            "budget": 2048,
            "history": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
            ],
        },
    )
    plan = next(d for n, st, d in seen if n == "context")
    assert plan["window"] == 2048 and [p["kind"] for p in plan["parts"]][1:3] == ["history"] * 2


# -- model queue -----------------------------------------------------------------------
def test_queue_limits_concurrency_and_rejects_when_full():
    q = ModelQueue(slots=1, max_waiting=1)
    order = []

    def job(name, hold):
        with q.slot():
            order.append(name)
            time.sleep(hold)

    a = threading.Thread(target=job, args=("a", 0.2))
    a.start()
    time.sleep(0.05)
    b = threading.Thread(target=job, args=("b", 0))
    b.start()
    time.sleep(0.05)
    assert q.state()["active"] == 1 and q.state()["waiting"] == 1
    with pytest.raises(QueueFull), q.slot():
        pass
    a.join()
    b.join()
    assert order == ["a", "b"] and q.state()["served"] == 2 and q.state()["rejected"] == 1


def test_queue_endpoint(retriever, tmp_path):
    c = client(retriever, tmp_path)
    assert c.post("/queue", json={"slots": 3}).json()["slots"] == 3


# -- MCP -------------------------------------------------------------------------------
def test_mcp_protocol_messages():
    init = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "pocketrag-lab"
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [
        t["name"]
        for t in handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    ]
    assert {"search_docs", "calculator", "get_time", "get_weather"} <= set(names)
    call = handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "calculator", "arguments": {"expression": "37 * 91"}},
        }
    )
    assert call["result"]["content"][0]["text"] == "3367"
    assert handle({"jsonrpc": "2.0", "id": 4, "method": "nope"})["error"]["code"] == -32601


def test_calculator_never_runs_code():
    assert calculate("sqrt(16) + 2 ** 3") == 12
    for bad in ("__import__('os')", "open('x')", "(1).real", "9 ** 9999"):
        with pytest.raises(ValueError):
            calculate(bad)


def test_custom_tools_over_a_real_stdio_server(retriever, tmp_path):
    c = client(retriever, tmp_path)
    tool = {
        "name": "get_order",
        "description": "Look up an order",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
        "response": "Order {id}: shipped",
    }
    assert c.put("/mcp/custom", json=[tool]).status_code == 200
    assert c.put("/mcp/custom", json=[{**tool, "name": "calculator"}]).status_code == 400
    tools = c.get("/mcp/tools").json()["tools"]
    assert any(t["name"] == "get_order" and t["custom"] for t in tools)
    env = {"POCKETRAG_MCP_TOOLS": str(tmp_path / "mcp-tools.json")}
    assert "get_order" in [t["name"] for t in list_tools(env)]


def test_compare_runs_all_three_search_types(retriever, tmp_path):
    r = client(retriever, tmp_path).get("/compare", params={"q": "How do I read a cookie?", "k": 3})
    assert r.status_code == 200
    body = r.json()
    assert body["terms"] == ["cookie", "do", "how", "read"]
    assert body["vector"]["dims"] > 0
    for mode in ("keyword", "dense", "hybrid"):
        assert len(body[mode]) <= 3
        for row in body[mode]:
            assert {"id", "dense_rank", "keyword_rank", "matched"} <= set(row)


class ToolLLM(FakeLLM):
    """Asks for the calculator once, then answers."""

    def tool_calls(self, messages, tools, max_tokens=None):
        self.offered = [t["function"]["name"] for t in tools]
        if any(m["role"] == "tool" for m in messages):
            return [], {}
        return [{"function": {"name": "calculator", "arguments": {"expression": "37*91"}}}], {}


def test_chat_calls_tools_and_their_results_reach_the_prompt(retriever, tmp_path):
    s = Settings(ollama_url="http://127.0.0.1:9", db_path=tmp_path / "main.db")
    llm = ToolLLM()
    c = TestClient(create_app(s, retriever=retriever, llm=llm))
    body = c.post(
        "/ask",
        json={"question": "What is 37*91?", "tools": ["calculator", "get_time", "search_docs"]},
    ).json()
    assert body["answer"]
    assert llm.offered == ["calculator", "get_time"]  # search_docs: retrieval already ran
    final = llm.calls[-1]
    tool_msgs = [m for m in final if m["role"] == "tool"]
    assert tool_msgs and tool_msgs[0]["content"] == "3367"
    assert "call tools" in final[0]["content"]


def test_chat_without_tools_offers_none(retriever, tmp_path):
    s = Settings(ollama_url="http://127.0.0.1:9", db_path=tmp_path / "main.db")
    llm = ToolLLM()
    TestClient(create_app(s, retriever=retriever, llm=llm)).post(
        "/ask", json={"question": "What does a rocket burn?"}
    )
    assert not hasattr(llm, "offered")
    assert all(m["role"] != "tool" for m in llm.calls[-1])

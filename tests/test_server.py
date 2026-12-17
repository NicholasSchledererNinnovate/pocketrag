from fastapi.testclient import TestClient
from test_pipeline import FakeLLM

from pocketrag.config import Settings
from pocketrag.server import create_app


def client(retriever):
    s = Settings(ollama_url="http://127.0.0.1:9")  # nothing listens there
    return TestClient(create_app(s, retriever=retriever, llm=FakeLLM()))


def test_health_and_ready(retriever):
    c = client(retriever)
    assert c.get("/health").json()["status"] == "ok"
    r = c.get("/ready")
    assert r.status_code == 503  # Ollama unreachable in tests
    assert r.json()["detail"]["chunks"] > 0


def test_search(retriever):
    r = client(retriever).get("/search", params={"q": "rocket propellant", "k": 2})
    assert r.status_code == 200
    assert r.json()["results"][0]["source"] == "rockets.md"


def test_ask_json(retriever):
    r = client(retriever).post("/ask", json={"question": "What does a rocket burn?"})
    body = r.json()
    assert body["citations"] == [1]
    assert body["sources"][0]["source"] == "rockets.md"


def test_no_citation_without_passages(retriever):
    """With the passages switched off, nothing was sent, so no [n] counts as a citation."""
    off = {"context": False}
    body = client(retriever).post("/ask", json={"question": "rocket", "switches": off}).json()
    assert body["sources"] and body["sent"] == 0 and body["citations"] == []


def test_ask_stream_sse(retriever):
    r = client(retriever).post(
        "/ask", json={"question": "What does a rocket burn?", "stream": True}
    )
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [line.split(": ", 1)[1] for line in r.text.splitlines() if line.startswith("event:")]
    assert events[0] == "sources" and events[-1] == "done" and "token" in events


def test_validation(retriever):
    assert client(retriever).post("/ask", json={"question": ""}).status_code == 422


def test_events_report_each_step(retriever):
    app_client = client(retriever)
    bus = app_client.app.state.bus
    seen = []
    bus.publish = lambda node, state, **data: seen.append((node, state))  # capture in-process
    app_client.post("/ask", json={"question": "What does a rocket burn?"})
    nodes = [n for n, s in seen if s == "start"]
    assert nodes[:2] == ["client", "api"]
    for node in ("embed", "vector", "keyword", "fusion", "prompt", "generate", "answer"):
        assert node in nodes
    assert seen[-1] == ("client", "end")


def test_diagram_and_console_pages(retriever):
    c = client(retriever)
    assert "pocketrag" in c.get("/").text
    assert c.get("/console").status_code == 200
    for asset in ("css/app.css", "css/views.css", "js/app.js", "js/views/kb.js", "js/console.js"):
        assert c.get(f"/static/{asset}").status_code == 200, asset


def test_ingest_endpoint_reports_each_step(retriever, docs):
    s = Settings(ollama_url="http://127.0.0.1:9", docs_dir=docs)
    c = TestClient(create_app(s, retriever=retriever, llm=FakeLLM()))
    seen = []
    c.app.state.bus.publish = lambda node, state, **data: seen.append((node, state))
    body = c.post("/ingest", json={"force": True}).json()
    assert body["added"] == 2 and body["total"] > 0
    for node in ("ingest", "source", "extract", "chunk", "embed_docs", "store"):
        assert (node, "end") in seen
    unchanged = c.post("/ingest", json={}).json()
    assert unchanged["unchanged"] == 2 and unchanged["added"] == 0


def test_request_id_header(retriever):
    r = client(retriever).get("/search", params={"q": "rocket"})
    assert len(r.headers["x-request-id"]) == 6


def test_switches_change_the_pipeline(retriever):
    c = client(retriever)
    seen = []
    c.app.state.bus.publish = lambda node, state, **data: seen.append((node, state))
    off = {"vector": False, "keyword": False, "generate": False}
    body = c.post("/ask", json={"question": "rocket", "switches": off}).json()
    assert body["sources"] == [] and "switched off" in body["answer"]
    assert ("vector", "skip") in seen and ("generate", "skip") in seen
    assert ("embed", "start") not in seen
    seen.clear()
    kw = c.post("/ask", json={"question": "rocket", "switches": {"vector": False}}).json()
    assert kw["sources"] and ("embed", "skip") in seen and ("keyword", "start") in seen


def test_build_messages_switches():
    from pocketrag.pipeline import build_messages

    assert len(build_messages("q", [], instructions=False)) == 1
    assert build_messages("q", [], context=False)[-1]["content"] == "q"


def test_topology(retriever):
    t = client(retriever).get("/topology").json()
    assert {"api", "ollama", "store", "docs"} <= t.keys() and t["store"]["chunks"] > 0

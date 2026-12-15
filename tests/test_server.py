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


def test_ask_stream_sse(retriever):
    r = client(retriever).post(
        "/ask", json={"question": "What does a rocket burn?", "stream": True}
    )
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [line.split(": ", 1)[1] for line in r.text.splitlines() if line.startswith("event:")]
    assert events[0] == "sources" and events[-1] == "done" and "token" in events


def test_validation(retriever):
    assert client(retriever).post("/ask", json={"question": ""}).status_code == 422

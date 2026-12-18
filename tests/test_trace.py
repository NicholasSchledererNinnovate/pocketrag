import json

from fastapi.testclient import TestClient
from test_pipeline import FakeLLM

from pocketrag.config import Settings
from pocketrag.retrieval import Mode
from pocketrag.server import create_app
from pocketrag.trace import trace


def test_trace_yields_every_phase_in_order(retriever):
    events = list(trace("What does a rocket burn?", retriever, FakeLLM(), k=3))
    phases = [d["phase"] for e, d in events if e == "phase"]
    assert phases == [
        "received",
        "embed_query",
        "dense_search",
        "keyword_search",
        "fusion",
        "prompt",
        "generate",
        "first_token",
    ]
    fusion = next(d for e, d in events if e == "phase" and d["phase"] == "fusion")
    assert fusion["results"][0]["source"] == "rockets.md"
    assert {"dense_rank", "keyword_rank"} <= fusion["results"][0].keys()
    done = events[-1][1]
    assert events[-1][0] == "done" and done["citations"] == [1]
    assert done["sources"][0]["n"] == 1


def test_keyword_mode_skips_embedding(retriever):
    phases = [
        d["phase"]
        for e, d in trace("rocket", retriever, FakeLLM(), mode=Mode.keyword)
        if e == "phase"
    ]
    assert "embed_query" not in phases and "keyword_search" in phases


def test_trace_endpoint_and_ui(retriever):
    c = TestClient(create_app(Settings(ollama_url="http://127.0.0.1:9"), retriever, FakeLLM()))
    r = c.post("/trace", json={"question": "What does a rocket burn?"})
    events = [ln[7:] for ln in r.text.splitlines() if ln.startswith("event: ")]
    assert events[0] == "phase" and events[-1] == "done" and "token" in events
    datas = [json.loads(ln[6:]) for ln in r.text.splitlines() if ln.startswith("data: ")]
    assert datas[-1]["answer"].startswith("Rockets")
    ui = c.get("/console")
    assert ui.status_code == 200 and "pocketrag" in ui.text
    assert "/trace" in c.get("/static/js/console.js").text
    assert c.get("/info").json()["embedder"] == "hash:512"

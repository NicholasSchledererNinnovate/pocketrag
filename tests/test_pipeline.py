import json

import httpx

from pocketrag.embeddings import OllamaEmbedder
from pocketrag.evaluate import Question, eval_answers, is_abstention
from pocketrag.llm import OllamaChat
from pocketrag.pipeline import NO_ANSWER, RAG, build_messages, cited_indices


class FakeLLM:
    """Cites passage 1 if the question mentions rockets, otherwise abstains."""

    def __init__(self):
        self.calls = []

    def stream(self, messages):
        self.calls.append(messages)
        user = messages[-1]["content"]
        if "rocket" in user.lower().split("question:")[-1]:
            yield "Rockets burn propellant [1]."
        else:
            yield NO_ANSWER

    def complete(self, messages, fmt=None):
        return json.dumps({"faithful": 1, "correct": 1})


def test_answer_has_citations_mapped_to_sources(retriever):
    ans = RAG(retriever, FakeLLM(), k=3).ask("What does a rocket burn?")
    assert ans.citations == [1]
    assert ans.cited_sources == ["rockets.md"]


def test_prompt_contains_numbered_sources(retriever):
    hits = retriever.search("rocket fuel", k=2)
    msgs = build_messages("q?", hits)
    assert "[1] source: rockets.md" in msgs[1]["content"]
    assert "ONLY" in msgs[0]["content"]


def test_cited_indices_ignores_out_of_range():
    assert cited_indices("a [1] b [3][9] c [0]", 3) == [1, 3]


def test_eval_answers_summary(retriever):
    qs = [
        Question("q1", "What does a rocket burn?", ["rockets.md"], "propellant"),
        Question("q2", "How do I bake bread?", [], None),
    ]
    report = eval_answers(RAG(retriever, FakeLLM(), k=3), qs, judge_llm=FakeLLM())
    s = report["summary"]
    assert s["abstention_on_unanswerable"] == 1.0
    assert s["citation_rate"] == 1.0
    assert s["cited_gold_rate"] == 1.0
    assert s["faithfulness"] == 1.0
    assert is_abstention("I don't know based on the provided documents")


def test_ollama_clients_speak_the_api():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen[request.url.path] = body
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[3.0, 4.0] for _ in body["input"]]})
        lines = [{"message": {"content": "hi "}}, {"message": {"content": "there"}, "done": True}]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))

    transport = httpx.MockTransport(handler)
    emb = OllamaEmbedder("nomic-embed-text", query_prefix="search_query: ")
    emb._client = httpx.Client(base_url="http://x", transport=transport)
    vec = emb.embed_query("hello")
    assert seen["/api/embed"]["input"] == ["search_query: hello"]
    assert abs(float((vec**2).sum()) - 1.0) < 1e-6  # normalised

    chat = OllamaChat("qwen3:4b")
    chat._client = httpx.Client(base_url="http://x", transport=transport)
    assert "".join(chat.stream([{"role": "user", "content": "q"}])) == "hi there"
    assert seen["/api/chat"]["think"] is False
    assert seen["/api/chat"]["options"]["temperature"] == 0

    instruct = OllamaChat("qwen3:4b-instruct-2507-q4_K_M")
    instruct._client = httpx.Client(base_url="http://x", transport=transport)
    "".join(instruct.stream([{"role": "user", "content": "q"}]))
    assert "think" not in seen["/api/chat"]

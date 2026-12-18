import json
import sqlite3
from pathlib import Path

import pytest

from pocketrag.embeddings import HashEmbedder
from pocketrag.evaluate import load_questions
from pocketrag.facts import build_facts, parse_page
from pocketrag.ingest import ingest
from pocketrag.pipeline import NO_ANSWER
from pocketrag.ragsql import (
    SETS,
    RagArm,
    RouterArm,
    SqlArm,
    UnsafeQuery,
    first_number,
    load_pages,
    mentioned_pages,
    run_arm,
    run_select,
    score_aggregate,
)
from pocketrag.retrieval import Mode, Retriever
from pocketrag.store import VectorStore

CORPUS = Path(__file__).resolve().parents[1] / "data" / "fastapi-docs"

AGGREGATE = [json.loads(x) for x in SETS["aggregate"].read_text().splitlines() if x]


@pytest.fixture(scope="module")
def corpus_db(tmp_path_factory) -> str:
    path = tmp_path_factory.mktemp("ragsql") / "idx.db"
    store = VectorStore(path)
    ingest(CORPUS, store, HashEmbedder())
    build_facts(store.db, CORPUS)
    store.db.close()
    return str(path)


# -- ground truth ------------------------------------------------------------------------
@pytest.mark.parametrize("item", AGGREGATE, ids=[i["id"] for i in AGGREGATE])
def test_reference_sql_matches_expected_answer(corpus_db, item):
    _, rows = run_select(corpus_db, item["reference_sql"])
    if item["kind"] == "set":
        assert {r[0] for r in rows} == set(item["expected"])
    else:
        assert rows[0][0] == item["expected"]


def test_mention_truth_agrees_with_raw_files():
    """Ground truth for 'which pages mention X' is a plain case-sensitive search of the files."""
    files = {p.name: p.read_text() for p in CORPUS.glob("*.md")}
    for item in AGGREGATE:
        if "mention" in item["question"]:
            term = item["question"].split("`")[1]
            pages = {name for name, text in files.items() if term in text}
            expected = len(pages) if item["kind"] == "count" else set(item["expected"])
            assert (len(pages) if item["kind"] == "count" else pages) == expected


def test_question_sets_load_and_point_at_real_files():
    names = {p.name for p in CORPUS.glob("*.md")}
    for q in load_questions(SETS["exact"]):
        assert set(q.gold_sources) <= names
    for item in AGGREGATE:
        expected = item["expected"]
        if item["kind"] != "count":
            assert set(expected if isinstance(expected, list) else [expected]) <= names


def test_parse_page_counts_boxes_and_examples():
    text = "# T { #t }\n\n## A\n\n/// tip\nx\n///\n\n{* ../a.py *}\n\n```py\n# not a heading\n```\n"
    facts, headings = parse_page("t.md", text)
    assert (facts.title, facts.sections, facts.code_examples, facts.tips) == ("T", 1, 2, 1)
    assert headings == [(2, "A")]


# -- query safety ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sql", ["DELETE FROM pages", "SELECT 1; DROP TABLE pages", "PRAGMA writable_schema=1"]
)
def test_run_select_rejects_non_select(corpus_db, sql):
    with pytest.raises(UnsafeQuery):
        run_select(corpus_db, sql)


def test_run_select_is_read_only(corpus_db):
    with pytest.raises(sqlite3.OperationalError):
        run_select(corpus_db, "WITH x AS (SELECT 1) INSERT INTO pages(source) SELECT * FROM x")


def test_run_select_hides_vectors_and_caps_rows(corpus_db):
    cols, rows = run_select(corpus_db, "SELECT embedding FROM chunks", max_rows=3)
    assert cols == ["embedding"] and rows == [["<binary>"]] * 3


# -- scoring -----------------------------------------------------------------------------
PAGES = {
    "query-params.md": "Query Parameters",
    "query-params-str-validations.md": "Query Parameters and String Validations",
    "cors.md": "CORS (Cross-Origin Resource Sharing)",
    "testing.md": "Testing",
}


def test_mentioned_pages_prefers_longest_names():
    text = "See Query Parameters and String Validations and cors.md."
    assert mentioned_pages(text, PAGES) == {"query-params-str-validations.md", "cors.md"}
    assert mentioned_pages("query-params-str-validations", PAGES) == {
        "query-params-str-validations.md"
    }


def test_first_number_ignores_citations_and_commas():
    assert first_number("Per [2], there are 1,234 pages.") == 1234
    assert first_number("No numbers") is None


def test_score_aggregate():
    one = {"kind": "one", "expected": "cors.md"}
    many = {"kind": "set", "expected": ["cors.md", "testing.md"]}
    assert score_aggregate({"kind": "count", "expected": 40}, "There are 40 pages [1].", PAGES)
    assert score_aggregate({"kind": "count", "expected": 892, "tolerance": 1}, "About 891.9", PAGES)
    assert score_aggregate(one, "It is cors.md.", PAGES) == 1.0
    assert score_aggregate(many, "Only cors.md", PAGES) == pytest.approx(2 / 3)
    assert score_aggregate(one, NO_ANSWER, PAGES) == 0.0


# -- arms with a scripted model ---------------------------------------------------------
class ScriptedLLM:
    """Replays canned replies to complete() in order; stream() yields a fixed answer."""

    def __init__(self, replies, streamed="Answer [1]."):
        self.replies = list(replies)
        self.streamed = streamed
        self.prompts = []

    def complete(self, messages, fmt=None):
        self.prompts.append(messages)
        return self.replies.pop(0)

    def stream(self, messages):
        yield self.streamed


def test_sql_arm_runs_query_and_answers_from_rows(corpus_db):
    llm = ScriptedLLM(
        [
            json.dumps({"sql": "SELECT source, words FROM pages ORDER BY words DESC LIMIT 1"}),
            "bigger-applications.md is the longest.",
        ]
    )
    res = SqlArm(corpus_db, llm).answer("Which page is longest?")
    assert res.sources == ["bigger-applications.md"] and res.llm_calls == 2
    assert '"words": 2847' in llm.prompts[1][0]["content"]


def test_sql_arm_retries_once_with_the_error(corpus_db):
    llm = ScriptedLLM(
        [
            json.dumps({"sql": "SELECT nope FROM pages"}),
            json.dumps({"sql": "SELECT COUNT(*) AS n FROM pages"}),
            "40",
        ]
    )
    res = SqlArm(corpus_db, llm).answer("How many pages?")
    assert res.error is None and res.text == "40" and res.llm_calls == 3
    assert "no such column" in llm.prompts[1][-1]["content"]


def test_sql_arm_gives_up_after_two_bad_queries(corpus_db):
    llm = ScriptedLLM(['{"sql": "DROP TABLE pages"}', "not json at all"])
    res = SqlArm(corpus_db, llm).answer("?")
    assert res.text == NO_ANSWER and res.error


def test_router_and_run_arm_end_to_end(corpus_db):
    store = VectorStore(corpus_db)
    retriever = Retriever(store, HashEmbedder())
    llm = ScriptedLLM(
        [
            json.dumps({"route": "sql"}),
            json.dumps({"sql": "SELECT COUNT(*) FROM pages"}),
            "There are 40 pages.",
        ]
    )
    rag = RagArm(retriever, llm, Mode.hybrid, 5)
    arm = RouterArm(llm, SqlArm(corpus_db, llm), rag)
    summary, rows = run_arm(
        "router", arm, {"aggregate": AGGREGATE[:1]}, load_pages(corpus_db), None, lambda _: None
    )
    assert rows[0]["route"] == "sql" and rows[0]["score"] == 1.0
    assert summary.by_set["aggregate"]["correct"] == 1.0 and summary.llm_calls_per_q == 3


def test_rag_arm_reports_retrieved_sources(corpus_db):
    retriever = Retriever(VectorStore(corpus_db), HashEmbedder())
    res = RagArm(retriever, ScriptedLLM([]), Mode.keyword, 5).answer("How do I use TestClient?")
    assert res.sources[0] == "testing.md" and res.llm_calls == 1


def test_sets_exist():
    for path in SETS.values():
        assert Path(path).exists()

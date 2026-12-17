import numpy as np
import pytest

from pocketrag.chunking import Chunk
from pocketrag.embeddings import HashEmbedder
from pocketrag.ingest import ingest
from pocketrag.retrieval import Mode, reciprocal_rank_fusion
from pocketrag.store import Hit, VectorStore, fts_query, porter_stems


@pytest.mark.parametrize("mode", list(Mode))
def test_each_mode_finds_the_right_document(retriever, mode):
    top = retriever.search("what propellant does a rocket burn", k=2, mode=mode)
    assert top[0].chunk.source == "rockets.md"


def test_keyword_search_handles_punctuation_safely(retriever):
    # Quotes, colons and operators must not break the FTS5 query.
    assert retriever.search('cats: "fish" OR (NEAR', k=3, mode=Mode.keyword)
    assert fts_query("?!") == ""


def test_incremental_ingest_skips_unchanged_and_removes_deleted(docs, tmp_path):
    store, emb = VectorStore(tmp_path / "i.db"), HashEmbedder()
    first = ingest(docs, store, emb, size=50, overlap=10)
    assert first.added == 2
    second = ingest(docs, store, emb, size=50, overlap=10)
    assert (second.added, second.unchanged) == (0, 2)
    (docs / "cats.md").unlink()
    third = ingest(docs, store, emb, size=50, overlap=10)
    assert third.removed == 1
    assert {h.chunk.source for h in store.keyword_search("cats fish rocket", 10)} == {"rockets.md"}


def test_refuses_to_mix_embedding_models(tmp_path):
    store = VectorStore(tmp_path / "m.db")
    store.check_embedder("ollama:a")
    with pytest.raises(RuntimeError, match="built with ollama:a"):
        store.check_embedder("ollama:b")


def test_dense_search_on_empty_store(tmp_path):
    assert VectorStore(tmp_path / "e.db").dense_search(np.ones(4, np.float32), 3) == []


def _hits(ids):
    return [Hit(Chunk(i, 0, "", i), 0.0) for i in ids]


def test_rrf_rewards_agreement_between_lists():
    fused = reciprocal_rank_fusion([_hits(["a", "b", "c"]), _hits(["b", "d", "a"])], k=4)
    order = [h.chunk.source for h in fused]
    assert order[:2] == ["b", "a"] or order[:2] == ["a", "b"]
    assert set(order) == {"a", "b", "c", "d"}
    assert fused[0].score == pytest.approx(1 / 61 + 1 / 62)


def test_porter_stems_match_the_index_tokenizer():
    stems = porter_stems("Reading cookies in response_model_exclude_unset?")
    assert stems["cookies"] == "cooki" and stems["reading"] == "read"
    assert stems["response_model_exclude_unset"] == "respons model exclud unset"
    assert "?" not in stems and porter_stems("?!") == {}

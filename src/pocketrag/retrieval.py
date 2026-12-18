"""Retrievers: keyword (BM25), dense (embeddings) and hybrid (Reciprocal Rank Fusion)."""

from __future__ import annotations

from enum import StrEnum

from .embeddings import Embedder
from .store import Hit, VectorStore


class Mode(StrEnum):
    keyword = "keyword"
    dense = "dense"
    hybrid = "hybrid"


def reciprocal_rank_fusion(rankings: list[list[Hit]], k: int, c: int = 60) -> list[Hit]:
    """Fuse ranked lists by summing 1 / (c + rank).

    RRF only uses ranks, so it needs no score calibration between BM25 (unbounded) and cosine
    similarity (-1..1). c=60 is the constant from Cormack et al. (2009) and works well untuned.
    """
    scores: dict[str, float] = {}
    chunks = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.chunk.id] = scores.get(hit.chunk.id, 0.0) + 1.0 / (c + rank)
            chunks[hit.chunk.id] = hit.chunk
    best = sorted(scores, key=lambda cid: scores[cid], reverse=True)[:k]
    return [Hit(chunks[cid], scores[cid]) for cid in best]


class Retriever:
    def __init__(self, store: VectorStore, embedder: Embedder, candidates: int = 30) -> None:
        self.store = store
        self.embedder = embedder
        self.candidates = candidates  # how deep each list goes before fusion

    def search(self, query: str, k: int = 5, mode: Mode = Mode.hybrid) -> list[Hit]:
        if mode is Mode.keyword:
            return self.store.keyword_search(query, k)
        if mode is Mode.dense:
            return self.store.dense_search(self.embedder.embed_query(query), k)
        dense = self.store.dense_search(self.embedder.embed_query(query), self.candidates)
        keyword = self.store.keyword_search(query, self.candidates)
        return reciprocal_rank_fusion([dense, keyword], k)

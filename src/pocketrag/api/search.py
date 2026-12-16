"""Retrieval without a model: one search, or all three kinds side by side."""

from __future__ import annotations

import re
import time

import httpx
from fastapi import APIRouter, HTTPException

from ..kb import DEFAULT
from ..retrieval import Mode, reciprocal_rank_fusion
from ..store import fts_query
from .state import AppState, source


def router(st: AppState) -> APIRouter:
    r = APIRouter(tags=["search"])

    @r.get("/search")
    def search(q: str, k: int = 5, mode: Mode = Mode.hybrid, collection: str = DEFAULT) -> dict:
        hits = st.retrieve(q, k, mode, collection)
        return {
            "query": q,
            "mode": mode.value,
            "results": [source(i, h) for i, h in enumerate(hits, 1)],
        }

    @r.get("/compare")
    def compare(q: str, k: int = 5, collection: str = DEFAULT) -> dict:
        """The same question through keyword, vector and hybrid search, side by side.

        Uses the plain retriever, so the diagram does not light up for it.
        """
        ret = st.retriever_for(collection, instrumented=False)
        t0 = time.perf_counter()
        try:
            with st.lock:
                vec = ret.embedder.embed_query(q)
                t_embed = time.perf_counter()
                dense = ret.store.dense_search(vec, ret.candidates)
                t_dense = time.perf_counter()
                keyword = ret.store.keyword_search(q, ret.candidates)
                t_kw = time.perf_counter()
        except httpx.HTTPError as exc:
            raise HTTPException(503, f"Embedding backend unavailable: {exc}") from exc
        hybrid = reciprocal_rank_fusion([dense, keyword], k)
        rank = {
            name: {h.chunk.id: i for i, h in enumerate(hits, 1)}
            for name, hits in (("dense", dense), ("keyword", keyword))
        }
        terms = sorted({t for t in re.findall(r"[A-Za-z0-9_]+", q.lower()) if len(t) > 1})

        def row(i: int, h) -> dict:
            low = h.chunk.text.lower()
            return {
                **source(i, h),
                "id": h.chunk.id,
                "dense_rank": rank["dense"].get(h.chunk.id),
                "keyword_rank": rank["keyword"].get(h.chunk.id),
                "matched": [t for t in terms if re.search(rf"\b{re.escape(t)}", low)],
            }

        def ms(a: float, b: float) -> float:
            return round((b - a) * 1000, 1)

        return {
            "query": q,
            "terms": terms,
            "fts": fts_query(q),
            "candidates": ret.candidates,
            "vector": {"dims": len(vec), "head": [round(float(x), 3) for x in vec[:8]]},
            "ms": {
                "embed": ms(t0, t_embed),
                "dense": ms(t_embed, t_dense),
                "keyword": ms(t_dense, t_kw),
            },
            "keyword": [row(i, h) for i, h in enumerate(keyword[:k], 1)],
            "dense": [row(i, h) for i, h in enumerate(dense[:k], 1)],
            "hybrid": [row(i, h) for i, h in enumerate(hybrid, 1)],
        }

    return r

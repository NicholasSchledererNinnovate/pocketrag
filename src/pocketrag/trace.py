"""Run one question through the pipeline and report every phase as it happens.

This is the "glass box" version of RAG.ask: the same steps, but each one yields an event
with its timing and what it produced, so a UI (or a test) can show where time goes and
why a given passage ended up in the prompt.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

from .pipeline import NO_ANSWER, ChatModel, build_messages, cited_indices
from .retrieval import Mode, Retriever, reciprocal_rank_fusion
from .store import Hit


def _brief(hits: list[Hit]) -> list[dict]:
    return [
        {
            "id": h.chunk.id,
            "source": h.chunk.source,
            "section": h.chunk.heading,
            "score": round(h.score, 4),
        }
        for h in hits
    ]


def trace(
    question: str,
    retriever: Retriever,
    llm: ChatModel,
    k: int = 5,
    mode: Mode = Mode.hybrid,
    candidates: int = 30,
) -> Iterator[tuple[str, dict]]:
    """Yield (event, data) pairs: phase events in order, then tokens, then done."""
    t0 = time.perf_counter()

    def ms(since: float) -> float:
        return round((time.perf_counter() - since) * 1000, 1)

    yield "phase", {"phase": "received", "where": "app", "ms": 0.0, "question": question}

    dense: list[Hit] = []
    keyword: list[Hit] = []
    if mode in (Mode.dense, Mode.hybrid):
        t = time.perf_counter()
        qvec = retriever.embedder.embed_query(question)
        yield (
            "phase",
            {
                "phase": "embed_query",
                "where": "model",
                "ms": ms(t),
                "model": retriever.embedder.name,
                "dims": int(qvec.shape[0]),
            },
        )
        t = time.perf_counter()
        dense = retriever.store.dense_search(qvec, candidates)
        yield (
            "phase",
            {"phase": "dense_search", "where": "index", "ms": ms(t), "results": _brief(dense[:k])},
        )
    if mode in (Mode.keyword, Mode.hybrid):
        t = time.perf_counter()
        keyword = retriever.store.keyword_search(question, candidates)
        yield (
            "phase",
            {
                "phase": "keyword_search",
                "where": "index",
                "ms": ms(t),
                "results": _brief(keyword[:k]),
            },
        )

    t = time.perf_counter()
    if mode is Mode.hybrid:
        hits = reciprocal_rank_fusion([dense, keyword], k)
    else:
        hits = (dense or keyword)[:k]
    d_rank = {h.chunk.id: i for i, h in enumerate(dense, 1)}
    k_rank = {h.chunk.id: i for i, h in enumerate(keyword, 1)}
    fused = [
        {**b, "dense_rank": d_rank.get(b["id"]), "keyword_rank": k_rank.get(b["id"])}
        for b in _brief(hits)
    ]
    yield (
        "phase",
        {"phase": "fusion", "where": "app", "ms": ms(t), "mode": mode.value, "results": fused},
    )

    t = time.perf_counter()
    messages = build_messages(question, hits)
    prompt = "\n\n".join(m["content"] for m in messages)
    yield (
        "phase",
        {
            "phase": "prompt",
            "where": "app",
            "ms": ms(t),
            "chars": len(prompt),
            "approx_tokens": len(prompt) // 4,
            "messages": messages,
        },
    )

    t_gen = time.perf_counter()
    yield (
        "phase",
        {
            "phase": "generate",
            "where": "model",
            "ms": 0.0,
            "model": getattr(llm, "model", "unknown"),
        },
    )
    text, ttft, pieces = "", None, 0
    stream = llm.stream(messages) if hits else iter([NO_ANSWER])
    for piece in stream:
        if ttft is None:
            ttft = ms(t_gen)
            yield "phase", {"phase": "first_token", "where": "model", "ms": ttft}
        text += piece
        pieces += 1
        yield "token", {"text": piece}
    gen_ms = ms(t_gen)
    citations = cited_indices(text, len(hits))
    yield (
        "done",
        {
            "total_ms": ms(t0),
            "generate_ms": gen_ms,
            "ttft_ms": ttft,
            "pieces": pieces,
            "pieces_per_s": round(pieces / (gen_ms / 1000), 1) if gen_ms else None,
            "citations": citations,
            "answer": text,
            "sources": [
                {"n": i, "source": h.chunk.source, "section": h.chunk.heading, "text": h.chunk.text}
                for i, h in enumerate(hits, 1)
            ],
        },
    )

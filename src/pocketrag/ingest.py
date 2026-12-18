"""Incremental indexing: only files whose content changed are re-chunked and re-embedded."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .chunking import chunk_document
from .embeddings import Embedder
from .loaders import iter_documents
from .store import VectorStore, sha256


@dataclass
class IngestReport:
    added: int = 0
    unchanged: int = 0
    removed: int = 0
    chunks: int = 0


# on_event(node, state, **data): lets a UI watch each file move through the pipeline.
EventFn = Callable[..., None]


def _quiet(*_args, **_kwargs) -> None:
    return None


def ingest(
    root: Path,
    store: VectorStore,
    embedder: Embedder,
    size: int = 220,
    overlap: int = 40,
    on_event: EventFn | None = None,
    force: bool = False,
) -> IngestReport:
    """Index every supported file under root. `force` re-embeds files even if unchanged."""
    emit = on_event or _quiet
    store.check_embedder(embedder.name)
    report = IngestReport()
    seen: set[str] = set()
    docs = list(iter_documents(root))
    emit("ingest", "plan", files=len(docs))
    for source, text in docs:
        seen.add(source)
        emit("source", "start", file=source)
        emit("source", "end", file=source, suffix=Path(source).suffix, chars=len(text))
        digest = sha256(f"{size}:{overlap}:{text}")
        if not force and store.document_hash(source) == digest:
            report.unchanged += 1
            emit("extract", "skip", file=source, reason="unchanged since last index")
            continue

        t = time.perf_counter()
        emit("extract", "start", file=source)
        emit(
            "extract",
            "end",
            file=source,
            chars=len(text),
            words=len(text.split()),
            preview=text[:400],
            ms=_ms(t),
        )

        t = time.perf_counter()
        emit("chunk", "start", file=source)
        chunks = chunk_document(source, text, size=size, overlap=overlap)
        emit(
            "chunk",
            "end",
            file=source,
            n=len(chunks),
            size=size,
            overlap=overlap,
            ms=_ms(t),
            chunks=[
                {
                    "id": c.id,
                    "heading": c.heading,
                    "words": len(c.text.split()),
                    "text": c.text[:260],
                }
                for c in chunks[:6]
            ],
        )

        t = time.perf_counter()
        emit("embed_docs", "start", file=source, n=len(chunks))
        vectors = embedder.embed_documents([c.indexed_text() for c in chunks])
        has = len(chunks) > 0
        emit(
            "embed_docs",
            "end",
            file=source,
            n=len(chunks),
            model=embedder.name,
            ms=_ms(t),
            dims=int(vectors.shape[1]) if has else 0,
            sample=[round(float(x), 4) for x in vectors[0][:24]] if has else [],
        )

        t = time.perf_counter()
        emit("store", "start", file=source)
        store.replace_document(source, digest, chunks, vectors)
        report.added += 1
        report.chunks += len(chunks)
        emit("store", "end", file=source, rows=len(chunks), ms=_ms(t))
    report.removed = store.remove_missing(seen)
    return report


def _ms(t: float) -> float:
    return round((time.perf_counter() - t) * 1000, 1)

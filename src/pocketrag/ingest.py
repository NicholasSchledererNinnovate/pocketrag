"""Incremental indexing: only files whose content changed are re-chunked and re-embedded."""

from __future__ import annotations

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


def ingest(
    root: Path, store: VectorStore, embedder: Embedder, size: int = 220, overlap: int = 40
) -> IngestReport:
    store.check_embedder(embedder.name)
    report = IngestReport()
    seen: set[str] = set()
    for source, text in iter_documents(root):
        seen.add(source)
        digest = sha256(f"{size}:{overlap}:{text}")
        if store.document_hash(source) == digest:
            report.unchanged += 1
            continue
        chunks = chunk_document(source, text, size=size, overlap=overlap)
        vectors = embedder.embed_documents([c.indexed_text() for c in chunks])
        store.replace_document(source, digest, chunks, vectors)
        report.added += 1
        report.chunks += len(chunks)
    report.removed = store.remove_missing(seen)
    return report

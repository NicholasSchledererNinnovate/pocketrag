"""One SQLite file holds everything: chunk text, vectors, and a full-text (BM25) index.

Why not a vector database? At personal scale (up to ~100k chunks) brute-force cosine over a
numpy matrix takes a few milliseconds, and SQLite's built-in FTS5 gives us BM25 for free. One
file is easy to inspect, copy and delete. The `VectorStore` boundary keeps a swap to
LanceDB/Qdrant/pgvector a single-class change if the corpus grows.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .chunking import Chunk

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (source TEXT PRIMARY KEY, sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    rowid INTEGER PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    source TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    heading TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_source ON chunks(source);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    heading, text, content='chunks', content_rowid='rowid', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, heading, text) VALUES (new.rowid, new.heading, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, heading, text)
    VALUES ('delete', old.rowid, old.heading, old.text);
END;
"""


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 OR-query of quoted terms."""
    terms = {t for t in re.findall(r"[A-Za-z0-9_]+", text.lower()) if len(t) > 1}
    return " OR ".join(f'"{t}"' for t in sorted(terms))


def porter_stems(text: str) -> dict[str, str]:
    """Each word of `text` (as fts_query splits it) and the term(s) FTS5's porter tokenizer stores.

    Only for showing the stems in the lab; keyword search itself is unchanged.
    """
    words = sorted({w for w in re.findall(r"[A-Za-z0-9_]+", text.lower()) if len(w) > 1})
    if not words:
        return {}
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize='porter unicode61')")
        db.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, 'instance')")
        db.executemany("INSERT INTO t(rowid, x) VALUES (?, ?)", list(enumerate(words, 1)))
        rows = db.execute("SELECT doc, term FROM v ORDER BY doc, offset").fetchall()
    finally:
        db.close()
    stems: dict[int, list[str]] = {}
    for doc, term in rows:
        stems.setdefault(doc, []).append(term)
    return {w: " ".join(stems.get(i, [w])) for i, w in enumerate(words, 1)}


class VectorStore:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        # check_same_thread=False: the API server calls in from worker threads; it serialises
        # access with a lock, see api/state.py.
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._matrix: np.ndarray | None = None
        self._rowids: np.ndarray | None = None

    # -- bookkeeping -------------------------------------------------------------------
    def check_embedder(self, name: str) -> None:
        """Refuse to mix vectors from two different embedding models in one index."""
        row = self.db.execute("SELECT value FROM meta WHERE key='embedder'").fetchone()
        if row is None:
            self.db.execute("INSERT INTO meta VALUES ('embedder', ?)", (name,))
            self.db.commit()
        elif row[0] != name:
            raise RuntimeError(
                f"Index at {self.path} was built with {row[0]}, not {name}. "
                "Use another --db or delete it to re-index."
            )

    def document_hash(self, source: str) -> str | None:
        row = self.db.execute("SELECT sha256 FROM documents WHERE source=?", (source,)).fetchone()
        return row[0] if row else None

    def replace_document(
        self, source: str, digest: str, chunks: list[Chunk], vectors: np.ndarray
    ) -> None:
        with self.db:
            self.db.execute("DELETE FROM chunks WHERE source=?", (source,))
            self.db.executemany(
                "INSERT INTO chunks(id, source, ordinal, heading, text, embedding) "
                "VALUES (?,?,?,?,?,?)",
                [
                    (c.id, c.source, c.ordinal, c.heading, c.text, v.astype(np.float32).tobytes())
                    for c, v in zip(chunks, vectors, strict=True)
                ],
            )
            self.db.execute("INSERT OR REPLACE INTO documents VALUES (?, ?)", (source, digest))
        self._matrix = None

    def remove_missing(self, keep: set[str]) -> int:
        stale = [s for (s,) in self.db.execute("SELECT source FROM documents") if s not in keep]
        with self.db:
            for s in stale:
                self.db.execute("DELETE FROM chunks WHERE source=?", (s,))
                self.db.execute("DELETE FROM documents WHERE source=?", (s,))
        self._matrix = None
        return len(stale)

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    def _chunk(self, rowid: int) -> Chunk:
        source, ordinal, heading, text = self.db.execute(
            "SELECT source, ordinal, heading, text FROM chunks WHERE rowid=?", (rowid,)
        ).fetchone()
        return Chunk(source, ordinal, heading, text)

    # -- search ------------------------------------------------------------------------
    def _load_matrix(self) -> tuple[np.ndarray, np.ndarray]:
        if self._matrix is None:
            rows = self.db.execute("SELECT rowid, embedding FROM chunks ORDER BY rowid").fetchall()
            self._rowids = np.array([r[0] for r in rows], dtype=np.int64)
            self._matrix = (
                np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
                if rows
                else np.zeros((0, 1), np.float32)
            )
        return self._matrix, self._rowids  # type: ignore[return-value]

    def dense_search(self, query_vec: np.ndarray, k: int) -> list[Hit]:
        matrix, rowids = self._load_matrix()
        if len(rowids) == 0:
            return []
        scores = matrix @ query_vec.astype(np.float32)
        top = np.argsort(-scores)[:k]
        return [Hit(self._chunk(int(rowids[i])), float(scores[i])) for i in top]

    def keyword_search(self, query: str, k: int) -> list[Hit]:
        q = fts_query(query)
        if not q:
            return []
        rows = self.db.execute(
            "SELECT rowid, bm25(chunks_fts, 2.0, 1.0) AS s FROM chunks_fts "
            "WHERE chunks_fts MATCH ? ORDER BY s LIMIT ?",
            (q, k),
        ).fetchall()
        # FTS5's bm25() is "lower is better"; flip it so every retriever returns higher=better.
        return [Hit(self._chunk(rowid), -score) for rowid, score in rows]

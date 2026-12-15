"""Embedding backends. Ollama for real use; a deterministic hashing embedder for tests/CI."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Protocol

import httpx
import numpy as np


class Embedder(Protocol):
    name: str

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


class OllamaEmbedder:
    """Calls Ollama's /api/embed endpoint in batches. Vectors are L2-normalised."""

    def __init__(
        self,
        model: str,
        url: str = "http://localhost:11434",
        query_prefix: str = "",
        doc_prefix: str = "",
        batch_size: int = 32,
        timeout: float = 120.0,
    ) -> None:
        self.name = f"ollama:{model}"
        self.model = model
        self.query_prefix = query_prefix
        self.doc_prefix = doc_prefix
        self.batch_size = batch_size
        self._client = httpx.Client(base_url=url, timeout=timeout)

    def _embed(self, inputs: list[str]) -> np.ndarray:
        resp = self._client.post("/api/embed", json={"model": self.model, "input": inputs})
        if resp.status_code == 404:
            raise RuntimeError(f"Model '{self.model}' not found. Run: ollama pull {self.model}")
        resp.raise_for_status()
        return np.asarray(resp.json()["embeddings"], dtype=np.float32)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        batches = [
            self._embed([self.doc_prefix + t for t in texts[i : i + self.batch_size]])
            for i in range(0, len(texts), self.batch_size)
        ]
        return _normalize(np.vstack(batches)) if batches else np.zeros((0, 0), np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return _normalize(self._embed([self.query_prefix + text]))[0]


class HashEmbedder:
    """Feature-hashing bag of words. No model download, fully deterministic.

    It is a weak semantic model on purpose: it lets the whole pipeline and test suite run in
    CI with no network or GPU, and gives a floor that a real embedding model should beat.
    """

    def __init__(self, dim: int = 512) -> None:
        self.name = f"hash:{dim}"
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for tok in re.findall(r"[a-z0-9_]+", text.lower()):
            h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        return v

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), np.float32)
        return _normalize(np.vstack([self._vec(t) for t in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        return _normalize(self._vec(text)[None, :])[0]


def build_embedder(kind: str, settings) -> Embedder:  # settings: pocketrag.config.Settings
    if kind == "hash":
        return HashEmbedder()
    if kind == "ollama":
        return OllamaEmbedder(
            settings.embed_model, settings.ollama_url, settings.query_prefix, settings.doc_prefix
        )
    raise ValueError(f"Unknown embedder '{kind}'. Use 'ollama' or 'hash'.")

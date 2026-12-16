"""Settings, read from environment variables so nothing is hard-coded to one machine."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(f"POCKETRAG_{name}", default)


@dataclass(frozen=True)
class Settings:
    # Where Ollama is listening. The default is Ollama's own default.
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://localhost:11434"))
    # Small models that fit comfortably in 16 GB of unified memory together.
    chat_model: str = field(
        default_factory=lambda: _env("CHAT_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
    )
    embed_model: str = field(default_factory=lambda: _env("EMBED_MODEL", "nomic-embed-text"))
    # nomic-embed-text was trained with task prefixes; other models ignore them harmlessly,
    # but set both to "" for models that were not (e.g. bge-m3).
    query_prefix: str = field(default_factory=lambda: _env("QUERY_PREFIX", "search_query: "))
    doc_prefix: str = field(default_factory=lambda: _env("DOC_PREFIX", "search_document: "))
    # "ollama" for real embeddings, "hash" for the offline embedder (CI, demos, no models).
    embedder: str = field(default_factory=lambda: _env("EMBEDDER", "ollama"))
    db_path: Path = field(default_factory=lambda: Path(_env("DB", "pocketrag.db")))
    # Folder the API re-indexes from when asked (POST /ingest). Compose mounts it at /docs.
    docs_dir: Path = field(default_factory=lambda: Path(_env("DOCS", "data/fastapi-docs")))
    # Chunking, measured in words (a cheap, tokenizer-free stand-in for tokens).
    chunk_words: int = field(default_factory=lambda: int(_env("CHUNK_WORDS", "220")))
    chunk_overlap: int = field(default_factory=lambda: int(_env("CHUNK_OVERLAP", "40")))
    # Context window to request from Ollama; its default is small on many versions.
    num_ctx: int = field(default_factory=lambda: int(_env("NUM_CTX", "8192")))
    # Create (or update) and index the starter guide collection when the server starts.
    seed_guide: bool = field(default_factory=lambda: _env("SEED_GUIDE", "1") == "1")

    @property
    def kb_dir(self) -> Path:
        """Uploaded collections (knowledge base). Next to the index, so on the same volume."""
        return Path(_env("KB", str(self.db_path.parent / "kb")))

import os
from pathlib import Path

import pytest

os.environ.setdefault("POCKETRAG_SEED_GUIDE", "0")  # tests index what they need themselves

from pocketrag.embeddings import HashEmbedder
from pocketrag.ingest import ingest
from pocketrag.retrieval import Retriever
from pocketrag.store import VectorStore

CORPUS = Path(__file__).resolve().parents[1] / "data" / "fastapi-docs"


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    d = tmp_path / "docs"
    d.mkdir()
    (d / "cats.md").write_text(
        "# Cats\n\nCats are small carnivorous mammals that purr.\n\n"
        "## Food\n\nCats eat fish and chicken.\n"
    )
    (d / "rockets.md").write_text(
        "# Rockets\n\nA rocket engine burns propellant to produce thrust.\n\n"
        "## Fuel\n\nLiquid hydrogen and liquid oxygen are common propellants.\n"
    )
    return d


@pytest.fixture
def retriever(docs: Path, tmp_path: Path) -> Retriever:
    store = VectorStore(tmp_path / "idx.db")
    emb = HashEmbedder()
    ingest(docs, store, emb, size=50, overlap=10)
    return Retriever(store, emb)

"""HTTP API. Run with `pocketrag serve` or `uvicorn pocketrag.server:create_app --factory`.

`create_app` builds the shared state once and mounts one router per area (see `api/`):

  system      GET /health /ready /info /topology /events, and the pages / and /console
  search      GET /search, GET /compare (keyword, vector and hybrid side by side)
  answers     POST /ask (cited answer, optionally streamed), POST /trace, GET /attention/...
  knowledge   POST /ingest, /kb/... collections, uploads, files and their chunks
  load        /queue (model slots and waiting line), /sim/... simulated users
  tools       /mcp/... list MCP tools, define custom ones, run the tool-calling loop
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import answers, challenges, knowledge, load, middleware, search, system, tools
from .api.state import AppState
from .api.system import STATIC
from .config import Settings
from .embeddings import build_embedder
from .llm import OllamaChat
from .pipeline import ChatModel
from .retrieval import Retriever
from .store import VectorStore


def create_app(
    settings: Settings | None = None,
    retriever: Retriever | None = None,
    llm: ChatModel | None = None,
) -> FastAPI:
    """The app. Pass a retriever or a model to replace the real ones (the tests do)."""
    s = settings or Settings()
    if retriever is None:
        store = VectorStore(s.db_path)
        embedder = build_embedder(s.embedder, s)
        store.check_embedder(embedder.name)
        retriever = Retriever(store, embedder)
    st = AppState(s, retriever, llm or OllamaChat(s.chat_model, s.ollama_url, s.num_ctx))

    app = FastAPI(title="pocketrag", version=__version__)
    app.state.bus = st.bus
    app.state.queue = st.queue
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    middleware.install(app, st.bus)
    for area in (system, search, answers, knowledge, load, tools, challenges):
        app.include_router(area.router(st))
    if s.seed_guide:
        st.seed_guide()
    return app

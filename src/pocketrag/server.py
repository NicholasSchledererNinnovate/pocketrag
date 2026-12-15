"""HTTP API. Run with `pocketrag serve` or `uvicorn pocketrag.server:create_app --factory`.

Endpoints
  GET  /health   liveness: the process is up (used by Docker's HEALTHCHECK)
  GET  /ready    readiness: index has chunks and Ollama answers (503 otherwise)
  GET  /search   retrieval only, no LLM
  POST /ask      answer with citations; `"stream": true` returns Server-Sent Events
  POST /trace    the same pipeline as SSE, one event per phase with timings (powers the UI)
  GET  /         the web UI
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .embeddings import build_embedder
from .llm import OllamaChat
from .pipeline import RAG, ChatModel, cited_indices
from .retrieval import Mode, Retriever
from .store import Hit, VectorStore
from .trace import trace

STATIC = Path(__file__).parent / "static"

log = logging.getLogger("pocketrag")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid
    stream: bool = False


class TraceRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid


def _source(i: int, hit: Hit) -> dict:
    c = hit.chunk
    return {
        "n": i,
        "source": c.source,
        "section": c.heading,
        "score": round(hit.score, 4),
        "text": c.text,
    }


def create_app(
    settings: Settings | None = None,
    retriever: Retriever | None = None,
    llm: ChatModel | None = None,
) -> FastAPI:
    s = settings or Settings()
    if retriever is None:
        store = VectorStore(s.db_path)
        embedder = build_embedder(s.embedder, s)
        store.check_embedder(embedder.name)
        retriever = Retriever(store, embedder)
    llm = llm or OllamaChat(s.chat_model, s.ollama_url, s.num_ctx)
    lock = threading.Lock()  # one SQLite connection: serialise retrieval

    app = FastAPI(title="pocketrag", version=__version__)

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        log.info(
            json.dumps(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - start) * 1000, 1),
                }
            )
        )
        return response

    def retrieve(q: str, k: int, mode: Mode) -> list[Hit]:
        try:
            with lock:
                return retriever.search(q, k=k, mode=mode)
        except httpx.HTTPError as exc:
            raise HTTPException(503, f"Embedding backend unavailable: {exc}") from exc

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/ready")
    def ready() -> dict:
        with lock:
            chunks = retriever.store.count()
        try:
            httpx.get(f"{s.ollama_url}/api/version", timeout=2).raise_for_status()
            ollama = "ok"
        except httpx.HTTPError:
            ollama = "unreachable"
        body = {"chunks": chunks, "embedder": retriever.embedder.name, "ollama": ollama}
        if chunks == 0 or ollama != "ok":
            raise HTTPException(503, body)
        return body

    @app.get("/search")
    def search(q: str, k: int = 5, mode: Mode = Mode.hybrid) -> dict:
        hits = retrieve(q, k, mode)
        return {
            "query": q,
            "mode": mode.value,
            "results": [_source(i, h) for i, h in enumerate(hits, 1)],
        }

    @app.post("/ask")
    def ask(req: AskRequest):
        hits = retrieve(req.question, req.k, req.mode)
        rag = RAG(retriever, llm, req.k, req.mode)
        sources = [_source(i, h) for i, h in enumerate(hits, 1)]

        if req.stream:

            def events() -> Iterator[str]:
                yield f"event: sources\ndata: {json.dumps(sources)}\n\n"
                text = ""
                try:
                    for piece in rag.stream(req.question, hits):
                        text += piece
                        yield f"event: token\ndata: {json.dumps(piece)}\n\n"
                except httpx.HTTPError as exc:
                    yield f"event: error\ndata: {json.dumps(str(exc))}\n\n"
                    return
                done = {"citations": cited_indices(text, len(hits))}
                yield f"event: done\ndata: {json.dumps(done)}\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")

        try:
            text = "".join(rag.stream(req.question, hits))
        except httpx.HTTPError as exc:
            raise HTTPException(503, f"LLM backend unavailable: {exc}") from exc
        return {"answer": text, "citations": cited_indices(text, len(hits)), "sources": sources}

    @app.post("/trace")
    def trace_endpoint(req: TraceRequest):
        def events() -> Iterator[str]:
            phase = "received"
            try:
                with lock:  # retrieval phases touch SQLite; generation happens after
                    steps = trace(req.question, retriever, llm, req.k, req.mode)
                    for event, data in steps:
                        phase = data.get("phase", phase)
                        yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
                        if phase == "generate":
                            break
                for event, data in steps:
                    yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
            except httpx.HTTPError as exc:
                err = {"phase": phase, "error": f"{type(exc).__name__}: {exc}"}
                yield f"event: error\ndata: {json.dumps(err)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/", include_in_schema=False)
    def ui() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/info")
    def info() -> dict:
        return {
            "version": __version__,
            "chat_model": s.chat_model,
            "embedder": retriever.embedder.name,
            "ollama_url": s.ollama_url,
        }

    return app

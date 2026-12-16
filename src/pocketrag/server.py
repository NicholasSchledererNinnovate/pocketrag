"""HTTP API. Run with `pocketrag serve` or `uvicorn pocketrag.server:create_app --factory`.

Endpoints
  GET  /health   liveness: the process is up (used by Docker's HEALTHCHECK)
  GET  /ready    readiness: index has chunks and Ollama answers (503 otherwise)
  GET  /search   retrieval only, no LLM
  POST /ask      answer with citations; `"stream": true` returns Server-Sent Events
  POST /trace    the same pipeline as SSE, one event per phase with timings (powers the console)
  GET  /events   live Server-Sent Events: which part of the system each request is in
  POST /ingest   re-index the documents folder, reporting each file's steps on /events
  GET  /         the live system diagram
  GET  /console  the ask-and-inspect console
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import socket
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
from .events import EventBus, InstrumentedRetriever, LLMProxy, current_rid, new_rid
from .ingest import ingest as run_ingest
from .llm import OllamaChat
from .pipeline import ChatModel, build_messages, cited_indices
from .retrieval import Mode, Retriever
from .store import Hit, VectorStore
from .trace import trace

STATIC = Path(__file__).parent / "static"

log = logging.getLogger("pocketrag")


class Switches(BaseModel):
    """Parts of the pipeline the lab can switch off, to see what each one contributes."""

    vector: bool = Field(True, description="Vector (meaning) search")
    keyword: bool = Field(True, description="Keyword (BM25) search")
    context: bool = Field(True, description="Put the retrieved passages in the prompt")
    instructions: bool = Field(True, description="System prompt: answer from passages, cite")
    generate: bool = Field(True, description="Call the language model at all")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid
    stream: bool = False
    switches: Switches = Field(default_factory=Switches)

    def effective_mode(self) -> Mode | None:
        """None means no retrieval at all."""
        sw = self.switches
        if sw.vector and sw.keyword:
            return self.mode
        return Mode.dense if sw.vector else Mode.keyword if sw.keyword else None


class IngestRequest(BaseModel):
    force: bool = Field(False, description="Re-embed every file, even unchanged ones")


class TraceRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid


TRACKED = {"/ask", "/search", "/trace"}


async def _report_when_sent(body, bus: EventBus, rid: str, start: float, status: int):
    """Pass the response through, then report the request finished (streams included)."""
    ok = status < 400
    try:
        async for chunk in body:
            yield chunk
    except Exception:
        ok = False
        raise
    finally:
        ms = round((time.perf_counter() - start) * 1000, 1)
        state = "end" if ok else "error"
        bus.publish("api", state, rid=rid, ms=ms, status=status)
        bus.publish("client", state, rid=rid, ms=ms, status=status)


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
    bus = EventBus()
    retriever = InstrumentedRetriever(retriever, bus)
    llm = LLMProxy(llm, bus, embedder=getattr(retriever.embedder, "_inner", None))
    lock = threading.Lock()  # one SQLite connection: serialise retrieval

    app = FastAPI(title="pocketrag", version=__version__)
    app.state.bus = bus

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = time.perf_counter()
        path = request.url.path
        if path in TRACKED:
            rid = new_rid()
            current_rid.set(rid)
            bus.publish("client", "start", rid=rid, path=path)
            bus.publish("api", "start", rid=rid, path=path)
        response = await call_next(request)
        if path in TRACKED:
            response.headers["x-request-id"] = rid
            response.body_iterator = _report_when_sent(
                response.body_iterator, bus, rid, start, response.status_code
            )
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
        sw, mode = req.switches, req.effective_mode()
        for node, on in (("vector", sw.vector), ("keyword", sw.keyword)):
            if not on:
                bus.publish(node, "skip", reason="switched off")
        if mode is None:
            for node in ("embed", "fusion"):
                bus.publish(node, "skip", reason="no search is switched on")
        elif mode is Mode.keyword:
            bus.publish("embed", "skip",
                        reason="vector search is off, so the question isn't embedded")
        hits = retrieve(req.question, req.k, mode) if mode else []
        sources = [_source(i, h) for i, h in enumerate(hits, 1)]
        messages = build_messages(req.question, hits, sw.instructions, sw.context)

        def generate() -> Iterator[str]:
            if not sw.generate:
                for node in ("prompt", "generate", "answer"):
                    bus.publish(node, "skip", reason="generation is switched off")
                yield ("Generation is switched off, so no answer was written. "
                       "The passages retrieval found are listed under Sources.")
                return
            yield from llm.stream(messages)

        if req.stream:

            def events() -> Iterator[str]:
                yield f"event: sources\ndata: {json.dumps(sources)}\n\n"
                text = ""
                try:
                    for piece in generate():
                        text += piece
                        yield f"event: token\ndata: {json.dumps(piece)}\n\n"
                except httpx.HTTPError as exc:
                    yield f"event: error\ndata: {json.dumps(str(exc))}\n\n"
                    return
                done = {"citations": cited_indices(text, len(hits))}
                yield f"event: done\ndata: {json.dumps(done)}\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")

        try:
            text = "".join(generate())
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
                        if phase == "fusion" and event == "phase":
                            retriever.publish_trace_fusion(req.mode, data.get("results", []))
                        yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
                        if phase == "generate":
                            break
                for event, data in steps:
                    yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
            except httpx.HTTPError as exc:
                err = {"phase": phase, "error": f"{type(exc).__name__}: {exc}"}
                yield f"event: error\ndata: {json.dumps(err)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    ingest_lock = threading.Lock()

    @app.post("/ingest")
    def ingest_endpoint(req: IngestRequest) -> dict:
        if not ingest_lock.acquire(blocking=False):
            raise HTTPException(409, "Indexing is already running")
        rid = new_rid()

        def emit(node: str, state: str, **data) -> None:
            bus.publish(node, state, rid=rid, **data)

        try:
            store = getattr(retriever.store, "_inner", retriever.store)
            embedder = getattr(retriever.embedder, "_inner", retriever.embedder)
            start = time.perf_counter()
            emit("ingest", "start", folder=str(s.docs_dir), force=req.force)
            try:
                with lock:  # searches wait while the index is rewritten
                    report = run_ingest(s.docs_dir, store, embedder, s.chunk_words,
                                        s.chunk_overlap, on_event=emit, force=req.force)
                    total = store.count()
            except (httpx.HTTPError, OSError, SystemExit) as exc:
                emit("ingest", "error", error=str(exc))
                raise HTTPException(503, f"Indexing failed: {exc}") from exc
            body = {"rid": rid, "added": report.added, "unchanged": report.unchanged,
                    "removed": report.removed, "chunks": report.chunks, "total": total,
                    "ms": round((time.perf_counter() - start) * 1000, 1)}
            emit("ingest", "end", **{k: v for k, v in body.items() if k != "rid"})
            return body
        finally:
            ingest_lock.release()

    @app.get("/", include_in_schema=False)
    def diagram() -> FileResponse:
        return FileResponse(STATIC / "diagram.html")

    @app.get("/console", include_in_schema=False)
    def console() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/events")
    async def events(request: Request) -> StreamingResponse:
        q = bus.subscribe()

        async def stream():
            try:
                yield "retry: 2000\n\n"
                while not await request.is_disconnected():
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15)
                        yield f"data: {json.dumps(ev)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                bus.unsubscribe(q)

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    @app.get("/topology")
    def topology() -> dict:
        """Where each part really runs, so the diagram can show the machines and hops."""
        url = httpx.URL(s.ollama_url)
        return {
            "api": {"host": socket.gethostname(), "in_container": Path("/.dockerenv").exists(),
                    "python": platform.python_version(), "pid": os.getpid()},
            "ollama": {"url": s.ollama_url, "host": url.host, "port": url.port,
                       "chat_model": s.chat_model, "embedder": retriever.embedder.name},
            "store": {"path": str(s.db_path), "chunks": retriever.store.count()},
            "docs": {"path": str(s.docs_dir)},
        }

    @app.get("/info")
    def info() -> dict:
        return {
            "version": __version__,
            "chat_model": s.chat_model,
            "embedder": retriever.embedder.name,
            "ollama_url": s.ollama_url,
        }

    return app

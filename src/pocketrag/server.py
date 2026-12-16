"""HTTP API. Run with `pocketrag serve` or `uvicorn pocketrag.server:create_app --factory`.

Endpoints
  GET  /health   liveness: the process is up (used by Docker's HEALTHCHECK)
  GET  /ready    readiness: index has chunks and Ollama answers (503 otherwise)
  GET  /search   retrieval only, no LLM
  POST /ask      answer with citations; `"stream": true` returns Server-Sent Events
  POST /trace    the same pipeline as SSE, one event per phase with timings (powers the console)
  GET  /events   live Server-Sent Events: which part of the system each request is in
  POST /ingest   re-index a collection, reporting each file's steps on /events
  /kb/...        knowledge base: collections, uploads, files and their chunks
  /queue         the model queue: slots and waiting limit
  /sim/...       simulated users, to load the queue
  /mcp/...       the MCP lab: list tools, define custom ones, run the tool-calling loop
  GET  /         the live system diagram
  GET  /console  the ask-and-inspect console
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .attention import MODEL as ATTN_MODEL
from .attention import AttentionStore
from .attention import available as attn_available
from .config import Settings
from .context import fit_context
from .embeddings import build_embedder
from .events import EventBus, InstrumentedRetriever, LLMProxy, current_rid, new_rid
from .ingest import ingest as run_ingest
from .kb import DEFAULT, KnowledgeBase
from .llm import OllamaChat
from .mcp_host import list_tools as mcp_list_tools
from .mcp_host import run_agent
from .mcp_server import BUILTIN_NAMES
from .modelqueue import ModelQueue, QueueFull
from .pipeline import SYSTEM_PROMPT, ChatModel, build_messages, cited_indices
from .retrieval import Mode, Retriever, reciprocal_rank_fusion
from .simulate import SimConfig, Simulator, default_questions
from .store import Hit, VectorStore, fts_query
from .tools import call_rounds
from .tools import definitions as tool_defs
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


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=12000)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid
    stream: bool = False
    switches: Switches = Field(default_factory=Switches)
    collection: str = DEFAULT
    history: list[Turn] = Field(default_factory=list, max_length=60,
                                description="Earlier turns, oldest first, for follow-ups")
    budget: int | None = Field(None, ge=256, le=32768,
                               description="Context window to plan for (tokens). Default: num_ctx")
    reserve: int = Field(512, ge=0, le=4096, description="Tokens kept free for the answer")
    strategy: Literal["oldest", "passages", "none"] = "oldest"
    tools: list[str] = Field(default_factory=list, max_length=40,
                             description="Tools the model may call before answering")

    def effective_mode(self) -> Mode | None:
        """None means no retrieval at all."""
        sw = self.switches
        if sw.vector and sw.keyword:
            return self.mode
        return Mode.dense if sw.vector else Mode.keyword if sw.keyword else None


class IngestRequest(BaseModel):
    force: bool = Field(False, description="Re-embed every file, even unchanged ones")
    collection: str = DEFAULT


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class QueueConfig(BaseModel):
    slots: int | None = Field(None, ge=1, le=16)
    max_waiting: int | None = Field(None, ge=0, le=500)


class SimRequest(BaseModel):
    users: int = Field(6, ge=1, le=20)
    per_user: int = Field(2, ge=1, le=5)
    arrival: Literal["burst", "steady"] = "burst"
    spacing_ms: int = Field(1500, ge=0, le=20000)
    think_ms: int = Field(1000, ge=0, le=20000)
    max_tokens: int = Field(120, ge=8, le=600)
    collection: str = DEFAULT
    questions: list[str] = Field(default_factory=list, max_length=50)


class CustomTool(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,47}$")
    description: str = Field(min_length=1, max_length=800)
    inputSchema: dict = Field(default_factory=lambda: {"type": "object", "properties": {}})
    response: str = Field("", max_length=4000,
                          description="What the tool returns; {arg} is replaced by that argument")


class McpRun(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    tools: list[str] | None = Field(None, description="Tool names to offer; None offers all")
    collection: str = DEFAULT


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


TOOLS_NOTE = (
    "\n\nYou can also call tools, for what the passages cannot give: arithmetic, the current "
    "time, the weather or the user's own tools. A fact from a tool is never cited with [n]: "
    "write the tool's name in brackets after it instead, like (calculator). Cite [n] only for "
    "facts taken from that passage."
)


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
    base_llm = llm or OllamaChat(s.chat_model, s.ollama_url, s.num_ctx)
    base_retriever = retriever
    bus = EventBus()
    retriever = InstrumentedRetriever(base_retriever, bus)
    llm = LLMProxy(base_llm, bus, embedder=base_retriever.embedder)
    lock = threading.Lock()  # SQLite connections are shared: serialise retrieval and indexing
    kb = KnowledgeBase(s.kb_dir, s.docs_dir, base_retriever.store)
    plain: dict[str, Retriever] = {DEFAULT: base_retriever}
    live: dict[str, Retriever] = {DEFAULT: retriever}
    queue = ModelQueue(on_change=lambda st: bus.publish("queue", "state", rid="queue", **st))
    custom_tools_path = s.db_path.parent / "mcp-tools.json"

    def retriever_for(slug: str, instrumented: bool = True) -> Retriever:
        if slug not in plain:
            try:
                store = kb.store(slug)
            except KeyError:
                raise HTTPException(404, f"No collection called '{slug}'") from None
            plain[slug] = Retriever(store, base_retriever.embedder, base_retriever.candidates)
            live[slug] = InstrumentedRetriever(plain[slug], bus)
        return (live if instrumented else plain)[slug]

    app = FastAPI(title="pocketrag", version=__version__)
    attention = AttentionStore()
    app.state.bus = bus
    app.state.queue = queue
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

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
        if path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"  # always pick up a fresh deploy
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

    def retrieve(q: str, k: int, mode: Mode, collection: str = DEFAULT) -> list[Hit]:
        r = retriever_for(collection)
        try:
            with lock:
                return r.search(q, k=k, mode=mode)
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
    def search(q: str, k: int = 5, mode: Mode = Mode.hybrid, collection: str = DEFAULT) -> dict:
        hits = retrieve(q, k, mode, collection)
        return {
            "query": q,
            "mode": mode.value,
            "results": [_source(i, h) for i, h in enumerate(hits, 1)],
        }

    @app.get("/compare")
    def compare(q: str, k: int = 5, collection: str = DEFAULT) -> dict:
        """The same question through keyword, vector and hybrid search, side by side.

        Uses the plain retriever, so the diagram does not light up for it.
        """
        r = retriever_for(collection, instrumented=False)
        t0 = time.perf_counter()
        try:
            with lock:
                vec = r.embedder.embed_query(q)
                t_embed = time.perf_counter()
                dense = r.store.dense_search(vec, r.candidates)
                t_dense = time.perf_counter()
                keyword = r.store.keyword_search(q, r.candidates)
                t_kw = time.perf_counter()
        except httpx.HTTPError as exc:
            raise HTTPException(503, f"Embedding backend unavailable: {exc}") from exc
        hybrid = reciprocal_rank_fusion([dense, keyword], k)
        rank = {name: {h.chunk.id: i for i, h in enumerate(hits, 1)}
                for name, hits in (("dense", dense), ("keyword", keyword))}
        terms = sorted({t for t in re.findall(r"[A-Za-z0-9_]+", q.lower()) if len(t) > 1})

        def row(i: int, h) -> dict:
            low = h.chunk.text.lower()
            return {**_source(i, h), "id": h.chunk.id,
                    "dense_rank": rank["dense"].get(h.chunk.id),
                    "keyword_rank": rank["keyword"].get(h.chunk.id),
                    "matched": [t for t in terms if re.search(rf"\b{re.escape(t)}", low)]}

        ms = lambda a, b: round((b - a) * 1000, 1)  # noqa: E731
        return {
            "query": q, "terms": terms, "fts": fts_query(q), "candidates": r.candidates,
            "vector": {"dims": len(vec), "head": [round(float(x), 3) for x in vec[:8]]},
            "ms": {"embed": ms(t0, t_embed), "dense": ms(t_embed, t_dense),
                   "keyword": ms(t_dense, t_kw)},
            "keyword": [row(i, h) for i, h in enumerate(keyword[:k], 1)],
            "dense": [row(i, h) for i, h in enumerate(dense[:k], 1)],
            "hybrid": [row(i, h) for i, h in enumerate(hybrid, 1)],
        }

    @app.get("/attention/{rid}")
    def attention_state(rid: str):
        """Whether the small model has read this answer yet, and its tokens once it has."""
        why = attn_available()
        if why:
            return {"state": "unavailable", "error": why, "model": ATTN_MODEL}
        item = attention.get(rid)
        if not item:
            return {"state": "missing", "model": ATTN_MODEL}
        out = {k: item.get(k) for k in ("state", "error", "ms", "first", "answer_offset")}
        out["model"] = ATTN_MODEL
        if item.get("state") == "ready":
            out["tokens"] = item["tokens"]
            out["layers"] = int(item["attn"].shape[0])
        return out

    @app.get("/attention/{rid}/at")
    def attention_at(rid: str, pos: int = Query(0, ge=0), layer: int | None = Query(None)):
        """Where the answer token at character `pos` looked: one weight per earlier token."""
        item = attention.get(rid)
        if layer is not None and item and item.get("state") == "ready":
            layer = max(0, min(layer, item["attn"].shape[0] - 1))
        out = attention.weights(rid, pos, layer)
        if out is None:
            raise HTTPException(409, "attention for this answer isn't ready")
        return out

    @app.post("/ask")
    def ask(req: AskRequest):
        fn_tools = (tool_defs(req.tools, custom_tools_path)
                    if req.tools and req.switches.generate else [])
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
        if sw.generate and queue.full():
            raise HTTPException(429, "The model queue is full. Try again in a moment.")
        rid = current_rid.get() or new_rid()
        hits = retrieve(req.question, req.k, mode, req.collection) if mode else []
        fit = fit_context(SYSTEM_PROMPT if sw.instructions else "",
                          [t.model_dump() for t in req.history], hits, req.question,
                          window=req.budget or s.num_ctx, reserve=req.reserve,
                          strategy=req.strategy, context=sw.context)
        bus.publish("context", "plan", collection=req.collection, **fit.report())
        hits = fit.hits
        sources = [_source(i, h) for i, h in enumerate(hits, 1)]
        messages = build_messages(req.question, hits, sw.instructions, sw.context, fit.history)

        def generate() -> Iterator[str]:
            if not sw.generate:
                for node in ("prompt", "generate", "answer"):
                    bus.publish(node, "skip", reason="generation is switched off")
                yield ("Generation is switched off, so no answer was written. "
                       "The passages retrieval found are listed under Sources.")
                return
            with queue.slot(lambda st, **d: bus.publish("queue", st, rid=rid, **d)):
                msgs = messages
                if fn_tools and msgs and msgs[0]["role"] == "system":
                    msgs = [{"role": "system", "content": msgs[0]["content"] + TOOLS_NOTE},
                            *msgs[1:]]
                if fn_tools:  # the model may call tools first; their results join the prompt
                    msgs = call_rounds(base_llm, msgs, fn_tools, custom_tools_path,
                                       lambda node, state, **d: bus.publish(node, state, rid=rid,
                                                                            **d),
                                       max_tokens=req.reserve or None)
                # The answer may use the room reserved for it, no more: a small model at
                # temperature 0 can otherwise repeat itself until the window is full.
                # Without the tool list: Ollama can't report token probabilities alongside tools,
                # and the tool results are already in the conversation.
                answer = ""
                for piece in llm.stream(msgs, max_tokens=req.reserve or None):
                    answer += piece
                    yield piece
                attention.put(rid, msgs, answer)  # read real attention in the background

        if req.stream:

            def events() -> Iterator[str]:
                yield f"event: sources\ndata: {json.dumps(sources)}\n\n"
                text = ""
                try:
                    for piece in generate():
                        text += piece
                        yield f"event: token\ndata: {json.dumps(piece)}\n\n"
                except (httpx.HTTPError, QueueFull) as exc:
                    yield f"event: error\ndata: {json.dumps(str(exc))}\n\n"
                    return
                done = {"citations": cited_indices(text, len(hits))}
                yield f"event: done\ndata: {json.dumps(done)}\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")

        try:
            text = "".join(generate())
        except QueueFull as exc:
            raise HTTPException(429, str(exc)) from exc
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

    def index_collection(slug: str, force: bool = False) -> dict:
        if not ingest_lock.acquire(blocking=False):
            raise HTTPException(409, "Indexing is already running")
        rid = new_rid()

        def emit(node: str, state: str, **data) -> None:
            bus.publish(node, state, rid=rid, **data)

        try:
            try:
                col = kb.get(slug)
            except KeyError:
                raise HTTPException(404, f"No collection called '{slug}'") from None
            store = kb.store(slug)
            embedder = base_retriever.embedder
            start = time.perf_counter()
            emit("ingest", "start", folder=str(col.files_dir), force=force, collection=slug,
                 name=col.name)
            try:
                with lock:  # searches wait while the index is rewritten
                    report = run_ingest(col.files_dir, store, embedder, s.chunk_words,
                                        s.chunk_overlap, on_event=emit, force=force)
                    total = store.count()
            except (httpx.HTTPError, OSError, SystemExit) as exc:
                emit("ingest", "error", error=str(exc))
                raise HTTPException(503, f"Indexing failed: {exc}") from exc
            body = {"rid": rid, "added": report.added, "unchanged": report.unchanged,
                    "removed": report.removed, "chunks": report.chunks, "total": total,
                    "ms": round((time.perf_counter() - start) * 1000, 1)}
            emit("ingest", "end", collection=slug,
                 **{k: v for k, v in body.items() if k != "rid"})
            return body
        finally:
            ingest_lock.release()

    @app.post("/ingest")
    def ingest_endpoint(req: IngestRequest) -> dict:
        return index_collection(req.collection, req.force)

    # ---- knowledge base -------------------------------------------------------------
    def kb_call(fn, *args):
        try:
            with lock:
                return fn(*args)
        except KeyError as exc:
            raise HTTPException(404, f"Not found: {exc.args[0]}") from None
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    def describe(col) -> dict:
        files = kb.files(col.slug)
        return {"slug": col.slug, "name": col.name, "builtin": col.builtin,
                "created": col.created, "files": len(files),
                "bytes": sum(f["bytes"] for f in files), "chunks": kb.store(col.slug).count()}

    @app.get("/kb")
    def kb_list() -> dict:
        with lock:
            return {"default": DEFAULT, "collections": [describe(c) for c in kb.all()]}

    @app.post("/kb", status_code=201)
    def kb_create(req: CollectionCreate) -> dict:
        return kb_call(lambda: describe(kb.create(req.name)))

    @app.delete("/kb/{slug}")
    def kb_delete(slug: str) -> dict:
        kb_call(kb.delete, slug)
        plain.pop(slug, None)
        live.pop(slug, None)
        return {"deleted": slug}

    @app.get("/kb/{slug}/files")
    def kb_files(slug: str) -> dict:
        return kb_call(lambda: {**describe(kb.get(slug)), "items": kb.files(slug)})

    @app.get("/kb/{slug}/chunks")
    def kb_chunks(slug: str, source: str) -> dict:
        return {"source": source, "chunks": kb_call(kb.chunks, slug, source)}

    @app.post("/kb/{slug}/files", status_code=201)
    async def kb_upload(slug: str, name: str, request: Request) -> dict:
        data = await request.body()
        saved = await run_in_threadpool(kb_call, kb.save, slug, name, data)
        report = await run_in_threadpool(index_collection, slug)
        return {"saved": saved, "index": report}

    @app.delete("/kb/{slug}/files/{name}")
    def kb_remove(slug: str, name: str) -> dict:
        kb_call(kb.remove, slug, name)
        return {"removed": name, "index": index_collection(slug)}

    # ---- model queue and simulated users ---------------------------------------------
    @app.get("/queue")
    def queue_state() -> dict:
        return queue.state()

    @app.post("/queue")
    def queue_config(cfg: QueueConfig) -> dict:
        return queue.configure(cfg.slots, cfg.max_waiting)

    def sim_request(user: int, question: str, cfg: SimConfig, stop: threading.Event) -> None:
        """One simulated request: the real retrieval, queue and model, minus the token events."""
        rid, t0 = new_rid(), time.perf_counter()
        ms = lambda: round((time.perf_counter() - t0) * 1000, 1)  # noqa: E731

        def pub(state: str, **d) -> None:
            bus.publish("sim", state, rid=rid, user=user, at=ms(), **d)

        pub("arrive", question=question[:160])
        try:
            r = retriever_for(cfg.collection, instrumented=False)
            pub("retrieve")
            with lock:
                pub("retrieving")
                hits = r.search(question, k=5, mode=Mode.hybrid)
            pub("retrieved")
            messages = build_messages(question, hits)
            names = {"wait": "queued", "admit": "admitted", "reject": "rejected"}
            with queue.slot(lambda st, **d: st in names and pub(names[st], **d)):
                first, n = None, 0
                detailed = getattr(base_llm, "stream_detailed", None)
                items = (detailed(messages, top=0, max_tokens=cfg.max_tokens) if detailed
                         else ({"text": x} for x in base_llm.stream(messages)))
                usage: dict = {}
                for item in items:
                    if stop.is_set():
                        break
                    if item.get("usage"):
                        usage = item["usage"]
                    if not item.get("text"):
                        continue
                    if first is None:
                        first = ms()
                        pub("first_token")
                    n += 1
                pub("done", tokens=usage.get("answer_tokens") or n, stopped=stop.is_set())
        except QueueFull:
            pass  # already reported as "rejected"
        except Exception as exc:  # noqa: BLE001 - one user's failure shouldn't stop the run
            pub("error", error=f"{type(exc).__name__}: {exc}"[:300])

    sim = Simulator(sim_request, bus.publish)

    @app.get("/sim")
    def sim_state() -> dict:
        return {**sim.state(), "queue": queue.state(), "questions": default_questions()}

    @app.post("/sim/start")
    def sim_start(req: SimRequest) -> dict:
        retriever_for(req.collection, instrumented=False)  # 404 early for an unknown name
        try:
            run = sim.start(SimConfig(**req.model_dump()))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"run": run}

    @app.post("/sim/stop")
    def sim_stop() -> dict:
        sim.stop()
        return sim.state()

    # ---- MCP lab ---------------------------------------------------------------------
    def mcp_env(collection: str = DEFAULT) -> dict[str, str]:
        try:
            db = kb.get(collection).db_path
        except KeyError:
            raise HTTPException(404, f"No collection called '{collection}'") from None
        return {"POCKETRAG_MCP_TOOLS": str(custom_tools_path), "POCKETRAG_MCP_DB": str(db)}

    def read_custom() -> list[dict]:
        try:
            return json.loads(custom_tools_path.read_text())
        except (OSError, ValueError):
            return []

    @app.get("/mcp/tools")
    def mcp_tools() -> dict:
        try:
            tools = mcp_list_tools(mcp_env())
        except (OSError, RuntimeError, KeyError, ValueError) as exc:
            raise HTTPException(503, f"The MCP server didn't start: {exc}") from None
        custom = {t["name"] for t in read_custom()}
        return {"tools": [{**t, "custom": t["name"] in custom} for t in tools],
                "custom": read_custom()}

    @app.put("/mcp/custom")
    def mcp_custom(tools: list[CustomTool]) -> dict:
        names = [t.name for t in tools]
        clash = sorted(set(names) & BUILTIN_NAMES)
        if clash:
            raise HTTPException(400, f"{', '.join(clash)} is a built-in tool name")
        if len(set(names)) != len(names):
            raise HTTPException(400, "Two custom tools have the same name")
        for t in tools:
            if t.inputSchema.get("type") != "object":
                raise HTTPException(400, f"{t.name}: the input schema must be a JSON object "
                                         'schema ({"type": "object", ...})')
        custom_tools_path.parent.mkdir(parents=True, exist_ok=True)
        custom_tools_path.write_text(json.dumps([t.model_dump() for t in tools], indent=2))
        return {"custom": read_custom()}

    @app.post("/mcp/run")
    def mcp_run(req: McpRun) -> StreamingResponse:
        env = mcp_env(req.collection)

        def lines() -> Iterator[str]:
            for ev in run_agent(req.question, ollama_url=s.ollama_url, model=s.chat_model,
                                enabled=req.tools, env=env):
                yield json.dumps(ev) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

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
            "store": {"path": str(s.db_path), "chunks": retriever.store.count(),
                      "kb": str(s.kb_dir)},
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

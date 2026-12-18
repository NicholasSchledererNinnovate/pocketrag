"""Answers: the full pipeline (/ask), the same as phases (/trace), and the answer's attention."""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from ..attention import MODEL as ATTENTION_MODEL
from ..attention import available as attention_available
from ..context import fit_context
from ..events import current_rid, new_rid
from ..modelqueue import QueueFull
from ..pipeline import SYSTEM_PROMPT, build_messages, cited_indices
from ..retrieval import Mode
from ..tools import call_rounds
from ..tools import definitions as tool_definitions
from ..trace import trace
from .schemas import AskRequest, TraceRequest
from .state import AppState, source

TOOLS_NOTE = (
    "\n\nYou can also call tools, for what the passages cannot give: arithmetic, the current "
    "time, the weather, the user's reminders and calendar, or their own tools. A fact from a "
    "tool is never cited with [n]: write the tool's name in brackets after it instead, like "
    "(calculator). Cite [n] only for facts taken from that passage. When a tool did what the "
    "user asked (set a reminder, booked an event, listed their calendar), just confirm the "
    "result in a sentence or two and leave the passages out."
)


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def router(st: AppState) -> APIRouter:
    r = APIRouter(tags=["answers"])
    s, bus = st.settings, st.bus

    def report_switched_off(req: AskRequest, mode: Mode | None) -> None:
        """Tell the diagram which steps this request skips, and why."""
        sw = req.switches
        for node, on in (("vector", sw.vector), ("keyword", sw.keyword)):
            if not on:
                bus.publish(node, "skip", reason="switched off")
        if mode is None:
            for node in ("embed", "fusion"):
                bus.publish(node, "skip", reason="no search is switched on")
        elif mode is Mode.keyword:
            bus.publish(
                "embed", "skip", reason="vector search is off, so the question isn't embedded"
            )

    @r.post("/ask")
    def ask(req: AskRequest):
        sw, mode = req.switches, req.effective_mode()
        tools = (
            tool_definitions(req.tools, st.custom_tools_path) if req.tools and sw.generate else []
        )
        report_switched_off(req, mode)
        if sw.generate and st.queue.full():
            raise HTTPException(429, "The model queue is full. Try again in a moment.")
        rid = current_rid.get() or new_rid()
        hits = st.retrieve(req.question, req.k, mode, req.collection) if mode else []
        fit = fit_context(
            SYSTEM_PROMPT if sw.instructions else "",
            [t.model_dump() for t in req.history],
            hits,
            req.question,
            window=req.budget or s.num_ctx,
            reserve=req.reserve,
            strategy=req.strategy,
            context=sw.context,
        )
        bus.publish("context", "plan", rid=rid, collection=req.collection, **fit.report())
        hits = fit.hits
        sources = [source(i, h) for i, h in enumerate(hits, 1)]
        messages = build_messages(req.question, hits, sw.instructions, sw.context, fit.history)
        # Passages the model really saw: a citation can only point at one of these.
        sent = len(hits) if sw.context else 0

        def generate() -> Iterator[str]:
            if not sw.generate:
                for node in ("prompt", "generate", "answer"):
                    bus.publish(node, "skip", reason="generation is switched off")
                yield (
                    "Generation is switched off, so no answer was written. "
                    "The passages retrieval found are listed under Sources."
                )
                return

            def publish(node: str, state: str, **d) -> None:
                bus.publish(node, state, rid=rid, **d)

            with st.queue.slot(lambda state, **d: publish("queue", state, **d)):
                msgs = messages
                if tools:  # the model may call tools first; their results join the prompt
                    if msgs and msgs[0]["role"] == "system":
                        msgs = [
                            {"role": "system", "content": msgs[0]["content"] + TOOLS_NOTE},
                            *msgs[1:],
                        ]
                    msgs = call_rounds(
                        st.base_llm,
                        msgs,
                        tools,
                        st.custom_tools_path,
                        publish,
                        max_tokens=req.reserve or None,
                    )
                # The answer may use the room reserved for it, no more: a small model at
                # temperature 0 can otherwise repeat itself until the window is full. It streams
                # without the tool list: Ollama can't report token probabilities alongside
                # tools, and the tool results are already in the conversation.
                answer = ""
                for piece in st.llm.stream(msgs, max_tokens=req.reserve or None):
                    answer += piece
                    yield piece
                st.attention.put(rid, msgs, answer)  # read real attention in the background

        if req.stream:

            def events() -> Iterator[str]:
                yield _sse("sources", sources)
                text = ""
                try:
                    for piece in generate():
                        text += piece
                        yield _sse("token", piece)
                except (httpx.HTTPError, QueueFull) as exc:
                    yield _sse("error", str(exc))
                    return
                yield _sse("done", {"citations": cited_indices(text, sent), "sent": sent})

            return StreamingResponse(events(), media_type="text/event-stream")

        try:
            text = "".join(generate())
        except QueueFull as exc:
            raise HTTPException(429, str(exc)) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(503, f"LLM backend unavailable: {exc}") from exc
        return {
            "answer": text,
            "citations": cited_indices(text, sent),
            "sent": sent,
            "sources": sources,
        }

    @r.post("/trace")
    def trace_endpoint(req: TraceRequest):
        def events() -> Iterator[str]:
            phase = "received"
            try:
                with st.lock:  # retrieval phases touch SQLite; generation happens after
                    steps = trace(req.question, st.retriever, st.llm, req.k, req.mode)
                    for event, data in steps:
                        phase = data.get("phase", phase)
                        if phase == "fusion" and event == "phase":
                            st.retriever.publish_trace_fusion(req.mode, data.get("results", []))
                        yield _sse(event, data)
                        if phase == "generate":
                            break
                for event, data in steps:
                    yield _sse(event, data)
            except httpx.HTTPError as exc:
                yield _sse("error", {"phase": phase, "error": f"{type(exc).__name__}: {exc}"})

        return StreamingResponse(events(), media_type="text/event-stream")

    @r.get("/attention/{rid}")
    def attention_state(rid: str) -> dict:
        """Whether the small model has read this answer yet, and its tokens once it has."""
        why = attention_available()
        if why:
            return {"state": "unavailable", "error": why, "model": ATTENTION_MODEL}
        item = st.attention.get(rid)
        if not item:
            return {"state": "missing", "model": ATTENTION_MODEL}
        out = {k: item.get(k) for k in ("state", "error", "ms", "first", "answer_offset")}
        out["model"] = ATTENTION_MODEL
        if item.get("state") == "ready":
            out["tokens"] = item["tokens"]
            out["layers"] = item["layers"]
        return out

    @r.get("/attention/{rid}/view")
    def attention_view(rid: str, layer: int | None = Query(None, ge=0)) -> Response:
        """Every answer token's attention in one layer (default: all averaged), gzipped.

        Mostly zeros, so it compresses about tenfold; the browser unpacks it by itself.
        """
        body = st.attention.view(rid, layer)
        if body is None:
            raise HTTPException(409, "attention for this answer isn't ready")
        return Response(body, media_type="application/json", headers={"Content-Encoding": "gzip"})

    return r

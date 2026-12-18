"""Health, readiness, the live event stream, where things run, and the two web pages."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import socket
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from .. import __version__
from .state import AppState

STATIC = Path(__file__).resolve().parent.parent / "static"


def router(st: AppState) -> APIRouter:
    r = APIRouter(tags=["system"])
    s = st.settings

    @r.get("/health")
    def health() -> dict:
        """Liveness: the process is up. Used by Docker's HEALTHCHECK."""
        return {"status": "ok", "version": __version__}

    @r.get("/ready")
    def ready() -> dict:
        """Readiness: the index has chunks and Ollama answers (503 otherwise)."""
        with st.lock:
            chunks = st.retriever.store.count()
        try:
            httpx.get(f"{s.ollama_url}/api/version", timeout=2).raise_for_status()
            ollama = "ok"
        except httpx.HTTPError:
            ollama = "unreachable"
        body = {"chunks": chunks, "embedder": st.retriever.embedder.name, "ollama": ollama}
        if chunks == 0 or ollama != "ok":
            raise HTTPException(503, body)
        return body

    @r.get("/info")
    def info() -> dict:
        return {
            "version": __version__,
            "chat_model": s.chat_model,
            "embedder": st.retriever.embedder.name,
            "ollama_url": s.ollama_url,
        }

    @r.get("/topology")
    def topology() -> dict:
        """Where each part really runs, so the diagram can show the machines and hops."""
        url = httpx.URL(s.ollama_url)
        return {
            "api": {
                "host": socket.gethostname(),
                "in_container": Path("/.dockerenv").exists(),
                "python": platform.python_version(),
                "pid": os.getpid(),
            },
            "ollama": {
                "url": s.ollama_url,
                "host": url.host,
                "port": url.port,
                "chat_model": s.chat_model,
                "embedder": st.retriever.embedder.name,
            },
            "store": {
                "path": str(s.db_path),
                "chunks": st.retriever.store.count(),
                "kb": str(s.kb_dir),
            },
            "docs": {"path": str(s.docs_dir)},
        }

    @r.get("/events")
    async def events(request: Request) -> StreamingResponse:
        """Live Server-Sent Events: which part of the system each request is in."""
        q = st.bus.subscribe()

        async def stream():
            try:
                yield "retry: 2000\n\n"
                while not await request.is_disconnected():
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15)
                        yield f"data: {json.dumps(ev)}\n\n"
                    except TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                st.bus.unsubscribe(q)

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    @r.get("/", include_in_schema=False)
    def app_page() -> FileResponse:
        return FileResponse(STATIC / "app.html")

    @r.get("/console", include_in_schema=False)
    def console_page() -> FileResponse:
        return FileResponse(STATIC / "console.html")

    return r

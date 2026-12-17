"""Request bookkeeping: a request id, live start/end events, a JSON access log."""

from __future__ import annotations

import json
import logging
import time

from fastapi import FastAPI, Request

from ..events import EventBus, current_rid, new_rid

log = logging.getLogger("pocketrag")

# Requests the live diagram follows from the client to the answer.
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


def install(app: FastAPI, bus: EventBus) -> None:
    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = time.perf_counter()
        path = request.url.path
        tracked = path in TRACKED
        if tracked:
            rid = new_rid()
            current_rid.set(rid)
            bus.publish("client", "start", rid=rid, path=path)
            bus.publish("api", "start", rid=rid, path=path)
        response = await call_next(request)
        if path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"  # always pick up a fresh deploy
        if tracked:
            response.headers["x-request-id"] = rid
            response.body_iterator = _report_when_sent(
                response.body_iterator, bus, rid, start, response.status_code
            )
        log.info(
            json.dumps(
                {
                    "method": request.method,
                    "path": path,
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - start) * 1000, 1),
                }
            )
        )
        return response

"""Live events: every request reports which part of the system it is in, as it happens.

The system diagram on `/` subscribes to `GET /events` (Server-Sent Events) and lights up the
node and connection for each step. Components are wrapped once in `create_app`, so every
endpoint (`/ask`, `/search`, `/trace`) reports the same way without knowing about the UI.

Event shape: {"rid": "a1b2c3", "node": "embed", "state": "start" | "end", "t": epoch_ms, ...}
Nodes, top to bottom: client, api, embed, vector, keyword, fusion, prompt, generate, answer.
"""

from __future__ import annotations

import asyncio
import contextvars
import time
import uuid
from collections.abc import Iterator
from typing import Any

from .retrieval import Mode, Retriever

current_rid: contextvars.ContextVar[str | None] = contextvars.ContextVar("rid", default=None)


def new_rid() -> str:
    return uuid.uuid4().hex[:6]


class EventBus:
    """Fan out events to any number of SSE subscribers. Safe to publish from worker threads."""

    def __init__(self, maxsize: int = 500) -> None:
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._maxsize = maxsize

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(self._maxsize)
        self._subs.add((asyncio.get_running_loop(), q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs = {(loop, s) for loop, s in self._subs if s is not q}

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def publish(self, node: str, state: str, **data: Any) -> None:
        event = {
            "rid": data.pop("rid", None) or current_rid.get() or "-",
            "node": node,
            "state": state,
            "t": round(time.time() * 1000),
            **data,
        }
        for loop, q in list(self._subs):
            try:
                loop.call_soon_threadsafe(_put, q, event)
            except RuntimeError:  # loop closed: subscriber is gone
                self._subs.discard((loop, q))


def _put(q: asyncio.Queue, event: dict) -> None:
    if not q.full():  # a slow viewer drops events rather than slowing requests down
        q.put_nowait(event)


class _Step:
    """Context manager: publish start, then end with the elapsed milliseconds."""

    def __init__(self, bus: EventBus, node: str, **data: Any) -> None:
        self.bus, self.node, self.data = bus, node, data

    def __enter__(self) -> dict:
        self.t = time.perf_counter()
        self.bus.publish(self.node, "start", **self.data)
        self.extra: dict = {}
        return self.extra

    def __exit__(self, exc_type, exc, tb) -> None:
        ms = round((time.perf_counter() - self.t) * 1000, 1)
        state = "error" if exc_type else "end"
        self.bus.publish(self.node, state, ms=ms, **self.extra)


class _Proxy:
    """Delegates everything to the wrapped object except the methods we instrument."""

    def __init__(self, inner: Any, bus: EventBus) -> None:
        self._inner, self._bus = inner, bus

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class EmbedderProxy(_Proxy):
    def embed_query(self, text: str):
        with _Step(self._bus, "embed", model=getattr(self._inner, "name", "")) as extra:
            vec = self._inner.embed_query(text)
            extra["dims"] = int(getattr(vec, "shape", [0])[0])
            return vec


class StoreProxy(_Proxy):
    def dense_search(self, query_vec, k: int):
        with _Step(self._bus, "vector") as extra:
            hits = self._inner.dense_search(query_vec, k)
            extra["hits"] = len(hits)
            return hits

    def keyword_search(self, query: str, k: int):
        with _Step(self._bus, "keyword") as extra:
            hits = self._inner.keyword_search(query, k)
            extra["hits"] = len(hits)
            return hits


class LLMProxy(_Proxy):
    def stream(self, messages: list[dict]) -> Iterator[str]:
        bus = self._bus
        chars = sum(len(m.get("content", "")) for m in messages)
        bus.publish("prompt", "start")
        bus.publish("prompt", "end", ms=0.0, approx_tokens=chars // 4)
        t = time.perf_counter()
        bus.publish("generate", "start", model=getattr(self._inner, "model", ""))
        pieces, first = 0, None
        try:
            for piece in self._inner.stream(messages):
                if first is None:
                    first = round((time.perf_counter() - t) * 1000, 1)
                    bus.publish("generate", "first_token", ms=first)
                pieces += 1
                yield piece
        except Exception:
            bus.publish("generate", "error", ms=round((time.perf_counter() - t) * 1000, 1))
            raise
        ms = round((time.perf_counter() - t) * 1000, 1)
        bus.publish("generate", "end", ms=ms, ttft_ms=first, pieces=pieces)
        bus.publish("answer", "start")
        bus.publish("answer", "end", ms=0.0, pieces=pieces)


class InstrumentedRetriever(Retriever):
    """Same retriever, with its embedder and store reporting events, and fusion reported too."""

    def __init__(self, inner: Retriever, bus: EventBus) -> None:
        super().__init__(StoreProxy(inner.store, bus), EmbedderProxy(inner.embedder, bus),
                         inner.candidates)
        self._bus = bus

    def search(self, query: str, k: int = 5, mode: Mode = Mode.hybrid):
        hits = super().search(query, k, mode)
        self.publish_fusion(mode, len(hits))
        return hits

    def publish_fusion(self, mode: Mode, n: int) -> None:
        self._bus.publish("fusion", "start", mode=mode.value)
        self._bus.publish("fusion", "end", ms=0.0, hits=n)

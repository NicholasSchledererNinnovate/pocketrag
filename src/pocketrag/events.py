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

from .attribution import Attributor, parse_passages
from .retrieval import Mode, Retriever, reciprocal_rank_fusion
from .store import Hit, fts_query, porter_stems

SHOW = 5  # hits shown per list in the live view
SNIPPET = 220  # characters of each passage sent to the live view
PROMPT_MAX = 12000  # characters of the final prompt sent to the live view


def brief(hits: list[Hit], n: int = SHOW) -> list[dict]:
    return [
        {
            "id": h.chunk.id,
            "source": h.chunk.source,
            "section": h.chunk.heading,
            "score": round(float(h.score), 4),
            "snippet": h.chunk.text[:SNIPPET],
        }
        for h in hits[:n]
    ]


current_rid: contextvars.ContextVar[str | None] = contextvars.ContextVar("rid", default=None)


def new_rid() -> str:
    return uuid.uuid4().hex[:6]


class EventBus:
    """Fan out events to any number of SSE subscribers. Safe to publish from worker threads."""

    def __init__(self, maxsize: int = 5000) -> None:
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._maxsize = maxsize

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(self._maxsize)
        self._subs.add((asyncio.get_running_loop(), q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs = {(loop, s) for loop, s in self._subs if s is not q}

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

    def __exit__(self, exc_type, *_) -> None:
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
        name = getattr(self._inner, "name", "")
        with _Step(self._bus, "embed", model=name, text=text[:500]) as extra:
            vec = self._inner.embed_query(text)
            values = [round(float(v), 4) for v in vec]
            extra.update(
                dims=len(values),
                vector=values,
                norm=round(float(sum(v * v for v in values)) ** 0.5, 3),
            )
            return vec


class StoreProxy(_Proxy):
    def dense_search(self, query_vec, k: int):
        with _Step(self._bus, "vector") as extra:
            hits = self._inner.dense_search(query_vec, k)
            extra.update(candidates=len(hits), scanned=self._inner.count(), top=brief(hits))
            return hits

    def keyword_search(self, query: str, k: int):
        with _Step(
            self._bus, "keyword", query=fts_query(query), text=query, stems=porter_stems(query)
        ) as extra:
            hits = self._inner.keyword_search(query, k)
            extra.update(candidates=len(hits), top=brief(hits))
            return hits


class LLMProxy(_Proxy):
    """Reports the prompt, then every token with its probability, alternatives and context links."""

    def __init__(self, inner: Any, bus: EventBus, embedder: Any = None) -> None:
        super().__init__(inner, bus)
        self._embedder = embedder  # the plain embedder, so attribution doesn't fire embed events

    def stream(
        self, messages: list[dict], max_tokens: int | None = None, tools: list[dict] | None = None
    ) -> Iterator[str]:
        bus = self._bus
        chars = sum(len(m.get("content") or "") for m in messages)
        bus.publish("prompt", "start")
        shown = [
            {
                "role": m.get("role", ""),
                "content": (m.get("content") or "")[:PROMPT_MAX],
                **({"tool_name": m["tool_name"]} if m.get("tool_name") else {}),
            }
            for m in messages
            if m.get("content") or m.get("role") != "assistant"
        ]
        bus.publish("prompt", "end", ms=0.0, chars=chars, approx_tokens=chars // 4, messages=shown)
        passages = parse_passages(messages)
        attrib = Attributor(passages, self._embedder)
        t = time.perf_counter()
        bus.publish(
            "generate",
            "start",
            model=getattr(self._inner, "model", ""),
            passages=[{"n": p.n, "source": p.source, "section": p.section} for p in passages],
        )
        pieces, first, usage = 0, None, {}
        detailed = getattr(self._inner, "stream_detailed", None)
        extra = {"tools": tools} if tools else {}
        source = (
            detailed(messages, max_tokens=max_tokens, **extra)
            if detailed
            else ({"text": x} for x in self._inner.stream(messages))
        )
        try:
            for item in source:
                if item.get("usage"):
                    usage = item["usage"]
                piece = item["text"]
                if not piece:
                    continue
                if first is None:
                    first = round((time.perf_counter() - t) * 1000, 1)
                    bus.publish("generate", "first_token", ms=first)
                bus.publish(
                    "generate",
                    "token",
                    text=piece,
                    i=pieces,
                    p=item.get("p"),
                    alts=item.get("alts") or [],
                )
                for link in attrib.feed(piece):
                    bus.publish("generate", "link", **link)
                pieces += 1
                yield piece
            for link in attrib.finish():
                bus.publish("generate", "link", **link)
        except Exception:
            bus.publish("generate", "error", ms=round((time.perf_counter() - t) * 1000, 1))
            raise
        ms = round((time.perf_counter() - t) * 1000, 1)
        bus.publish("generate", "end", ms=ms, ttft_ms=first, pieces=pieces, **usage)
        bus.publish("answer", "start")
        bus.publish("answer", "end", ms=0.0, pieces=pieces)


class InstrumentedRetriever(Retriever):
    """Same retriever, with its embedder and store reporting events, and fusion reported too."""

    def __init__(self, inner: Retriever, bus: EventBus) -> None:
        super().__init__(
            StoreProxy(inner.store, bus), EmbedderProxy(inner.embedder, bus), inner.candidates
        )
        self._bus = bus

    def search(self, query: str, k: int = 5, mode: Mode = Mode.hybrid):
        if mode is not Mode.hybrid:
            hits = super().search(query, k, mode)
            self.publish_fusion(mode, hits, [], [], k)
            return hits
        dense = self.store.dense_search(self.embedder.embed_query(query), self.candidates)
        keyword = self.store.keyword_search(query, self.candidates)
        t = time.perf_counter()
        hits = reciprocal_rank_fusion([dense, keyword], k)
        ms = round((time.perf_counter() - t) * 1000, 2)
        self.publish_fusion(mode, hits, dense, keyword, k, ms)
        return hits

    def publish_fusion(
        self,
        mode: Mode,
        hits: list[Hit],
        dense: list[Hit],
        keyword: list[Hit],
        k: int,
        ms: float = 0.0,
    ) -> None:
        """Report the fused ranking: where each final passage sat in each list."""
        d_rank = {h.chunk.id: i for i, h in enumerate(dense, 1)}
        k_rank = {h.chunk.id: i for i, h in enumerate(keyword, 1)}
        final = [
            {**b, "vector_rank": d_rank.get(b["id"]), "keyword_rank": k_rank.get(b["id"])}
            for b in brief(hits, k)
        ]
        self._bus.publish("fusion", "start", mode=mode.value)
        self._bus.publish("fusion", "end", ms=ms, hits=len(hits), k=k, c=60, final=final)

    def publish_trace_fusion(self, mode: Mode, results: list[dict]) -> None:
        """The /trace endpoint fuses on its own; report its already-ranked results."""
        final = [
            {**r, "vector_rank": r.get("dense_rank"), "keyword_rank": r.get("keyword_rank")}
            for r in results
        ]
        self._bus.publish("fusion", "start", mode=mode.value)
        self._bus.publish("fusion", "end", ms=0.0, hits=len(final), k=len(final), c=60, final=final)

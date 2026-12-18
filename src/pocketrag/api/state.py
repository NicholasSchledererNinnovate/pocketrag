"""Everything the routes share: settings, the index, the model, the event bus and the locks.

One `AppState` is built per app in `create_app` and handed to each router factory, so the
routes stay plain functions with no module-level globals.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from fastapi import HTTPException

from ..attention import AttentionStore
from ..config import Settings
from ..events import EventBus, InstrumentedRetriever, LLMProxy, new_rid
from ..ingest import ingest as run_ingest
from ..kb import DEFAULT, GUIDE, GUIDE_DIR, KnowledgeBase
from ..modelqueue import ModelQueue
from ..pipeline import ChatModel
from ..retrieval import Mode, Retriever
from ..store import Hit


@dataclass
class AppState:
    settings: Settings
    base_retriever: Retriever  # uninstrumented: for work the diagram shouldn't show
    base_llm: ChatModel
    bus: EventBus = field(default_factory=EventBus)
    # SQLite connections are shared across threads: serialise retrieval and indexing.
    lock: threading.Lock = field(default_factory=threading.Lock)
    ingest_lock: threading.Lock = field(default_factory=threading.Lock)
    attention: AttentionStore = field(default_factory=AttentionStore)

    def __post_init__(self) -> None:
        s = self.settings
        self.retriever = InstrumentedRetriever(self.base_retriever, self.bus)
        self.llm = LLMProxy(self.base_llm, self.bus, embedder=self.base_retriever.embedder)
        self.kb = KnowledgeBase(s.kb_dir, s.docs_dir, self.base_retriever.store)
        self.queue = ModelQueue(
            on_change=lambda st: self.bus.publish("queue", "state", rid="queue", **st)
        )
        self.custom_tools_path: Path = s.db_path.parent / "mcp-tools.json"
        self._plain: dict[str, Retriever] = {DEFAULT: self.base_retriever}
        self._live: dict[str, Retriever] = {DEFAULT: self.retriever}

    # ---- collections -----------------------------------------------------------------
    def retriever_for(self, slug: str, instrumented: bool = True) -> Retriever:
        """The retriever for one collection, created on first use."""
        if slug not in self._plain:
            try:
                store = self.kb.store(slug)
            except KeyError:
                raise HTTPException(404, f"No collection called '{slug}'") from None
            base = self.base_retriever
            self._plain[slug] = Retriever(store, base.embedder, base.candidates)
            self._live[slug] = InstrumentedRetriever(self._plain[slug], self.bus)
        return (self._live if instrumented else self._plain)[slug]

    def forget(self, slug: str) -> None:
        self._plain.pop(slug, None)
        self._live.pop(slug, None)

    def retrieve(self, q: str, k: int, mode: Mode, collection: str = DEFAULT) -> list[Hit]:
        r = self.retriever_for(collection)
        try:
            with self.lock:
                return r.search(q, k=k, mode=mode)
        except httpx.HTTPError as exc:
            raise HTTPException(503, f"Embedding backend unavailable: {exc}") from exc

    def seed_guide(self) -> None:
        """Bring the starter guide collection up to date, then index it in the background.

        Indexing needs the embedding model, which may still be starting: retry for a while.
        """
        changed = self.kb.seed(GUIDE, "pocketrag guide", GUIDE_DIR)
        if not changed and self.kb.default() == GUIDE:
            return

        def index() -> None:
            for wait in (0, 5, 15, 30, 60, 120):
                time.sleep(wait)
                try:
                    self.index_collection(GUIDE)
                    return
                except HTTPException:
                    continue

        threading.Thread(target=index, daemon=True, name="seed-guide").start()

    def index_collection(self, slug: str, force: bool = False) -> dict:
        """Re-index one collection, reporting each file's steps on the event bus."""
        if not self.ingest_lock.acquire(blocking=False):
            raise HTTPException(409, "Indexing is already running")
        rid = new_rid()

        def emit(node: str, state: str, **data) -> None:
            self.bus.publish(node, state, rid=rid, **data)

        try:
            try:
                col = self.kb.get(slug)
            except KeyError:
                raise HTTPException(404, f"No collection called '{slug}'") from None
            store = self.kb.store(slug)
            s = self.settings
            start = time.perf_counter()
            emit(
                "ingest",
                "start",
                folder=str(col.files_dir),
                force=force,
                collection=slug,
                name=col.name,
            )
            try:
                with self.lock:  # searches wait while the index is rewritten
                    report = run_ingest(
                        col.files_dir,
                        store,
                        self.base_retriever.embedder,
                        s.chunk_words,
                        s.chunk_overlap,
                        on_event=emit,
                        force=force,
                    )
                    total = store.count()
            except (httpx.HTTPError, OSError, SystemExit) as exc:
                emit("ingest", "error", error=str(exc))
                raise HTTPException(503, f"Indexing failed: {exc}") from exc
            body = {
                "rid": rid,
                "added": report.added,
                "unchanged": report.unchanged,
                "removed": report.removed,
                "chunks": report.chunks,
                "total": total,
                "ms": round((time.perf_counter() - start) * 1000, 1),
            }
            emit("ingest", "end", collection=slug, **{k: v for k, v in body.items() if k != "rid"})
            return body
        finally:
            self.ingest_lock.release()


def source(i: int, hit: Hit) -> dict:
    """One retrieved passage as the API returns it, numbered from 1."""
    c = hit.chunk
    return {
        "n": i,
        "source": c.source,
        "section": c.heading,
        "score": round(hit.score, 4),
        "text": c.text,
    }

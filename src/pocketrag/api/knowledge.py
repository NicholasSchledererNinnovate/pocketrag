"""The knowledge base: collections of uploaded files, and (re-)indexing them."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ..kb import MAX_UPLOAD
from .schemas import CollectionCreate, IngestRequest
from .state import AppState


def router(st: AppState) -> APIRouter:
    r = APIRouter(tags=["knowledge base"])
    kb = st.kb

    def call(fn, *args):
        """Run a knowledge-base operation under the index lock, as an HTTP error if it fails."""
        try:
            with st.lock:
                return fn(*args)
        except KeyError as exc:
            raise HTTPException(404, f"Not found: {exc.args[0]}") from None
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    def describe(col) -> dict:
        files = kb.files(col.slug)
        return {
            "slug": col.slug,
            "name": col.name,
            "builtin": col.builtin,
            "created": col.created,
            "files": len(files),
            "bytes": sum(f["bytes"] for f in files),
            "chunks": kb.store(col.slug).count(),
        }

    @r.post("/ingest")
    def ingest(req: IngestRequest) -> dict:
        return st.index_collection(req.collection, req.force)

    @r.get("/kb")
    def collections() -> dict:
        with st.lock:
            return {"default": kb.default(), "collections": [describe(c) for c in kb.all()]}

    @r.post("/kb", status_code=201)
    def create(req: CollectionCreate) -> dict:
        return call(lambda: describe(kb.create(req.name)))

    @r.delete("/kb/{slug}")
    def delete(slug: str) -> dict:
        call(kb.delete, slug)
        st.forget(slug)
        return {"deleted": slug}

    @r.get("/kb/{slug}/files")
    def files(slug: str) -> dict:
        return call(lambda: {**describe(kb.get(slug)), "items": kb.files(slug)})

    @r.get("/kb/{slug}/chunks")
    def chunks(slug: str, source: str) -> dict:
        return {"source": source, "chunks": call(kb.chunks, slug, source)}

    @r.post("/kb/{slug}/files", status_code=201)
    async def upload(slug: str, name: str, request: Request) -> dict:
        # Read in pieces and stop at the limit, so a huge upload never sits in memory whole.
        if int(request.headers.get("content-length") or 0) > MAX_UPLOAD:
            raise HTTPException(413, "The file is larger than 10 MB.")
        buf = bytearray()
        async for piece in request.stream():
            buf += piece
            if len(buf) > MAX_UPLOAD:
                raise HTTPException(413, "The file is larger than 10 MB.")
        data = bytes(buf)
        saved = await run_in_threadpool(call, kb.save, slug, name, data)
        report = await run_in_threadpool(st.index_collection, slug)
        return {"saved": saved, "index": report}

    @r.delete("/kb/{slug}/files/{name}")
    def remove(slug: str, name: str) -> dict:
        call(kb.remove, slug, name)
        return {"removed": name, "index": st.index_collection(slug)}

    return r

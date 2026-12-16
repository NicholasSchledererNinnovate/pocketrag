"""The model queue, and simulated users that put load on it."""

from __future__ import annotations

import threading
import time

from fastapi import APIRouter, HTTPException

from ..events import new_rid
from ..modelqueue import QueueFull
from ..pipeline import build_messages
from ..retrieval import Mode
from ..simulate import SimConfig, Simulator, default_questions
from .schemas import QueueConfig, SimRequest
from .state import AppState

# Queue states a simulated user reports, by the name the Load tab shows.
_SIM_STATES = {"wait": "queued", "admit": "admitted", "reject": "rejected"}


def router(st: AppState) -> APIRouter:
    r = APIRouter(tags=["load"])
    bus, queue = st.bus, st.queue

    def sim_request(user: int, question: str, cfg: SimConfig, stop: threading.Event) -> None:
        """One simulated request: the real retrieval, queue and model, minus the token events."""
        rid, t0 = new_rid(), time.perf_counter()

        def ms() -> float:
            return round((time.perf_counter() - t0) * 1000, 1)

        def pub(state: str, **d) -> None:
            bus.publish("sim", state, rid=rid, user=user, at=ms(), **d)

        pub("arrive", question=question[:160])
        try:
            ret = st.retriever_for(cfg.collection, instrumented=False)
            pub("retrieve")
            with st.lock:
                pub("retrieving")
                hits = ret.search(question, k=5, mode=Mode.hybrid)
            pub("retrieved")
            messages = build_messages(question, hits)
            with queue.slot(
                lambda state, **d: state in _SIM_STATES and pub(_SIM_STATES[state], **d)
            ):
                first, n = None, 0
                detailed = getattr(st.base_llm, "stream_detailed", None)
                items = (
                    detailed(messages, top=0, max_tokens=cfg.max_tokens)
                    if detailed
                    else ({"text": x} for x in st.base_llm.stream(messages))
                )
                usage: dict = {}
                for item in items:
                    if stop.is_set():
                        break
                    usage = item.get("usage") or usage
                    if not item.get("text"):
                        continue
                    if first is None:
                        first = ms()
                        pub("first_token")
                    n += 1
                pub("done", tokens=usage.get("answer_tokens") or n, stopped=stop.is_set())
        except QueueFull:
            pass  # already reported as "rejected"
        except Exception as exc:  # one user's failure shouldn't stop the run
            pub("error", error=f"{type(exc).__name__}: {exc}"[:300])

    sim = Simulator(sim_request, bus.publish)

    @r.get("/queue")
    def queue_state() -> dict:
        return queue.state()

    @r.post("/queue")
    def queue_config(cfg: QueueConfig) -> dict:
        return queue.configure(cfg.slots, cfg.max_waiting)

    @r.get("/sim")
    def sim_state() -> dict:
        return {**sim.state(), "queue": queue.state(), "questions": default_questions()}

    @r.post("/sim/start")
    def sim_start(req: SimRequest) -> dict:
        st.retriever_for(req.collection, instrumented=False)  # 404 early for an unknown name
        try:
            run = sim.start(SimConfig(**req.model_dump()))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"run": run}

    @r.post("/sim/stop")
    def sim_stop() -> dict:
        sim.stop()
        return sim.state()

    return r

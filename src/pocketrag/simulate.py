"""Simulated users: several people asking at once, to watch the queue and the wait they feel.

Each virtual user is a thread that asks its questions one after another, with a pause to
"read" in between. Users arrive all at once (burst) or one every few seconds (steady). The
requests run the real pipeline (retrieval, the model queue, Ollama), only without the
token-by-token events, so twenty users don't drown the live view.
"""

from __future__ import annotations

import json
import random
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

FALLBACK_QUESTIONS = [
    "How do I read a cookie in FastAPI?",
    "How do I allow my React app on localhost:3000 to call my API?",
    "How do I run a task after returning a response?",
    "How do I declare a required query parameter?",
    "How do I return a custom status code?",
]


def default_questions(path: Path = Path("eval/questions.jsonl")) -> list[str]:
    try:
        lines = path.read_text().splitlines()
        return [json.loads(x)["question"] for x in lines if x.strip()] or FALLBACK_QUESTIONS
    except (OSError, ValueError, KeyError):
        return FALLBACK_QUESTIONS


@dataclass
class SimConfig:
    users: int = 6
    per_user: int = 2
    arrival: str = "burst"  # burst | steady
    spacing_ms: int = 1500  # steady: gap between users arriving
    think_ms: int = 1000  # pause between one user's questions
    max_tokens: int = 120  # cap each answer so a run takes seconds, not minutes
    collection: str = "fastapi-docs"
    questions: list[str] = field(default_factory=list)


RunOne = Callable[[int, str, SimConfig, threading.Event], None]


class Simulator:
    def __init__(self, run_one: RunOne, publish: Callable[..., None]) -> None:
        self._run_one, self._publish = run_one, publish
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.run_id: str | None = None
        self.config: SimConfig | None = None

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def state(self) -> dict:
        return {
            "running": self.running,
            "run": self.run_id,
            "config": asdict(self.config) if self.config else None,
        }

    def start(self, cfg: SimConfig) -> str:
        if self.running:
            raise RuntimeError("A simulation is already running.")
        cfg.questions = [q for q in cfg.questions if q.strip()] or default_questions()
        self.config, self.run_id, self._stop = cfg, uuid.uuid4().hex[:6], threading.Event()
        rng = random.Random(self.run_id)
        start = time.perf_counter()
        self._publish(
            "sim",
            "start",
            rid=self.run_id,
            **{k: v for k, v in asdict(cfg).items() if k != "questions"},
        )

        def user(u: int) -> None:
            delay = rng.uniform(0, 0.15) if cfg.arrival == "burst" else u * cfg.spacing_ms / 1000
            if self._stop.wait(delay):
                return
            for _ in range(cfg.per_user):
                if self._stop.is_set():
                    return
                self._run_one(u, rng.choice(cfg.questions), cfg, self._stop)
                if self._stop.wait(cfg.think_ms / 1000):
                    return

        self._threads = [
            threading.Thread(target=user, args=(u,), daemon=True) for u in range(1, cfg.users + 1)
        ]
        for t in self._threads:
            t.start()

        def watch() -> None:
            for t in self._threads:
                t.join()
            ms = round((time.perf_counter() - start) * 1000)
            self._publish("sim", "finish", rid=self.run_id, ms=ms, stopped=self._stop.is_set())

        threading.Thread(target=watch, daemon=True).start()
        return self.run_id

    def stop(self) -> None:
        self._stop.set()

"""A first-come, first-served queue in front of the language model.

The model is the slow, scarce part: on one Apple GPU it can only write a few answers at once.
Without a queue every request goes straight to Ollama, which queues them itself, invisibly.
This queue makes the waiting explicit and measurable:

  slots        how many answers may be generated at the same time
  max_waiting  how many requests may wait; past that, new ones are turned away (HTTP 429)

Every change is reported, so the lab can chart queue length, waiting time and throughput.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class QueueFull(Exception):
    pass


Publish = Callable[..., None]


def _quiet(*_a, **_k) -> None:
    return None


class ModelQueue:
    def __init__(
        self, slots: int = 2, max_waiting: int = 24, on_change: Callable[[dict], None] | None = None
    ) -> None:
        self.slots, self.max_waiting = slots, max_waiting
        self.active = 0
        self.served = 0
        self.rejected = 0
        self._waiting: deque[object] = deque()
        self._cond = threading.Condition()
        self._on_change = on_change or (lambda _s: None)

    def state(self) -> dict:
        return {
            "slots": self.slots,
            "max_waiting": self.max_waiting,
            "active": self.active,
            "waiting": len(self._waiting),
            "served": self.served,
            "rejected": self.rejected,
        }

    def configure(self, slots: int | None = None, max_waiting: int | None = None) -> dict:
        with self._cond:
            if slots is not None:
                self.slots = slots
            if max_waiting is not None:
                self.max_waiting = max_waiting
            self._cond.notify_all()
        self._on_change(self.state())
        return self.state()

    def full(self) -> bool:
        return len(self._waiting) >= self.max_waiting

    @contextmanager
    def slot(self, publish: Publish = _quiet) -> Iterator[float]:
        """Wait for a free slot (FIFO), hold it while the body runs. Yields ms spent waiting."""
        ticket, start = object(), time.perf_counter()
        with self._cond:
            if len(self._waiting) >= self.max_waiting:
                self.rejected += 1
                ticket = None
            else:
                self._waiting.append(ticket)
                position = len(self._waiting)
        if ticket is None:
            self._on_change(self.state())
            publish("reject", waiting=self.max_waiting)
            raise QueueFull("The model queue is full. Try again in a moment.")
        publish("wait", position=position, active=self.active, slots=self.slots)
        self._on_change(self.state())
        with self._cond:
            while not (self._waiting[0] is ticket and self.active < self.slots):
                self._cond.wait()
            self._waiting.popleft()
            self.active += 1
            self._cond.notify_all()  # the next in line re-checks
        waited = round((time.perf_counter() - start) * 1000, 1)
        publish("admit", waited_ms=waited, active=self.active, slots=self.slots)
        self._on_change(self.state())
        try:
            yield waited
        finally:
            with self._cond:
                self.active -= 1
                self.served += 1
                self._cond.notify_all()
            publish("release")
            self._on_change(self.state())

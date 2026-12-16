"""Context window accounting: what fills the model's window, and what gets cut when it's full.

Every request is laid out as parts (instructions, earlier turns, passages, the question). Each
part's size is estimated before the call, so the server can decide what to cut. The real total
comes back from Ollama afterwards (prompt_eval_count) and the lab shows both.

Strategies when the parts don't fit in `window - reserve` (the reserve is room for the answer):
  oldest    drop the oldest conversation turns first, then the lowest-ranked passages
  passages  drop the lowest-ranked passages first, then the oldest turns
  none      cut nothing and send it anyway; a real runtime would then silently lose the start
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .store import Hit

Strategy = Literal["oldest", "passages", "none"]
PER_MESSAGE = 4  # chat-template tokens around every message (role markers, separators)


def estimate(text: str) -> int:
    """About 4 characters per token for English prose and code. Close enough to plan a budget."""
    return max(1, -(-len(text) // 4))


@dataclass
class Fit:
    window: int
    reserve: int
    strategy: Strategy
    parts: list[dict]
    history: list[dict] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)

    @property
    def used(self) -> int:
        return sum(p["tokens"] for p in self.parts if not p["dropped"])

    def report(self) -> dict:
        available = self.window - self.reserve
        return {
            "window": self.window,
            "reserve": self.reserve,
            "strategy": self.strategy,
            "available": available,
            "used": self.used,
            "over": max(0, self.used - available),
            "parts": self.parts,
        }


def fit_context(
    system: str,
    history: list[dict],
    hits: list[Hit],
    question: str,
    *,
    window: int,
    reserve: int = 512,
    strategy: Strategy = "oldest",
    context: bool = True,
) -> Fit:
    parts: list[dict] = []
    if system:
        parts.append(
            {"kind": "system", "label": "Instructions", "tokens": estimate(system) + PER_MESSAGE}
        )
    for i, m in enumerate(history):
        turn = i // 2 + 1
        who = "You" if m["role"] == "user" else "Answer"
        parts.append(
            {
                "kind": "history",
                "role": m["role"],
                "turn": turn,
                "idx": i,
                "label": f"{who} · turn {turn}",
                "tokens": estimate(m["content"]) + PER_MESSAGE,
            }
        )
    if context:
        for n, h in enumerate(hits, 1):
            c = h.chunk
            block = f"[{n}] source: {c.source} | section: {c.heading}\n{c.text}\n\n"
            parts.append(
                {
                    "kind": "passage",
                    "n": n,
                    "label": f"[{n}] {c.heading or c.source}",
                    "tokens": estimate(block),
                }
            )
    glue = "Context:\n\n\n\nQuestion: " if context else ""
    parts.append(
        {
            "kind": "question",
            "label": "Your question",
            "tokens": estimate(glue + question) + PER_MESSAGE,
        }
    )
    for p in parts:
        p["dropped"] = False

    fit = Fit(window, reserve, strategy, parts)
    available = window - reserve
    if strategy != "none" and fit.used > available:
        turns: dict[int, list[dict]] = {}
        for p in parts:
            if p["kind"] == "history":
                turns.setdefault(p["turn"], []).append(p)
        history_groups = [turns[t] for t in sorted(turns)]  # oldest first, whole turns
        passage_groups = [[p] for p in parts if p["kind"] == "passage"][::-1]  # lowest rank first
        order = (
            [*history_groups, *passage_groups]
            if strategy == "oldest"
            else [*passage_groups, *history_groups]
        )
        for group in order:
            if fit.used <= available:
                break
            for p in group:
                p["dropped"] = True
                p["why"] = "oldest turn" if p["kind"] == "history" else "lowest-ranked passage"

    fit.history = [history[p["idx"]] for p in parts if p["kind"] == "history" and not p["dropped"]]
    kept = {p["n"] for p in parts if p["kind"] == "passage" and not p["dropped"]}
    fit.hits = [h for n, h in enumerate(hits, 1) if n in kept] if context else list(hits)
    return fit

"""Retrieve, build a grounded prompt, and answer with numbered citations."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Protocol

from .retrieval import Mode, Retriever
from .store import Hit

SYSTEM_PROMPT = """You answer questions using ONLY the numbered context passages provided.
Rules:
- Cite every claim with the passage number in square brackets, like [1] or [2][3].
- If the passages do not contain the answer, reply exactly:
  "I don't know based on the provided documents."
- Be concise. Prefer short code snippets when the passages show code.
"""

NO_ANSWER = "I don't know based on the provided documents."


class ChatModel(Protocol):
    def stream(self, messages: list[dict]) -> Iterator[str]: ...
    def complete(self, messages: list[dict], fmt: str | None = None) -> str: ...


def format_context(hits: list[Hit]) -> str:
    blocks = []
    for i, hit in enumerate(hits, start=1):
        c = hit.chunk
        blocks.append(f"[{i}] source: {c.source} | section: {c.heading}\n{c.text}")
    return "\n\n".join(blocks)


def build_messages(
    question: str, hits: list[Hit], instructions: bool = True, context: bool = True,
    history: list[dict] | None = None,
) -> list[dict]:
    """The prompt. `instructions` and `context` exist so the lab can switch each part off.

    `history` is the earlier conversation (alternating user / assistant messages). It sits
    between the instructions and the new question, so the model can resolve "it" and "that".
    """
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] if instructions else []
    messages += [{"role": m["role"], "content": m["content"]} for m in history or []]
    if context:
        user = f"Context:\n\n{format_context(hits)}\n\nQuestion: {question}"
    else:
        user = question
    return [*messages, {"role": "user", "content": user}]


def cited_indices(answer: str, n_hits: int) -> list[int]:
    """Citation numbers in the answer that point at a real passage (1-based)."""
    found = {int(m) for m in re.findall(r"\[(\d+)\]", answer)}
    return sorted(i for i in found if 1 <= i <= n_hits)


@dataclass
class Answer:
    question: str
    text: str
    hits: list[Hit]
    citations: list[int] = field(default_factory=list)

    @property
    def cited_sources(self) -> list[str]:
        return sorted({self.hits[i - 1].chunk.source for i in self.citations})


class RAG:
    def __init__(self, retriever: Retriever, llm: ChatModel, k: int = 5, mode: Mode = Mode.hybrid):
        self.retriever = retriever
        self.llm = llm
        self.k = k
        self.mode = mode

    def retrieve(self, question: str) -> list[Hit]:
        return self.retriever.search(question, k=self.k, mode=self.mode)

    def stream(self, question: str, hits: list[Hit]) -> Iterator[str]:
        if not hits:
            yield NO_ANSWER
            return
        yield from self.llm.stream(build_messages(question, hits))

    def ask(self, question: str) -> Answer:
        hits = self.retrieve(question)
        text = "".join(self.stream(question, hits))
        return Answer(question, text, hits, cited_indices(text, len(hits)))

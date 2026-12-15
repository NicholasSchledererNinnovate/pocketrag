"""Minimal Ollama chat client with streaming."""

from __future__ import annotations

import json
import math
from collections.abc import Iterator

import httpx


class OllamaChat:
    def __init__(
        self,
        model: str,
        url: str = "http://localhost:11434",
        num_ctx: int = 8192,
        timeout: float = 300.0,
    ) -> None:
        self.model = model
        self.num_ctx = num_ctx
        self._client = httpx.Client(base_url=url, timeout=timeout)

    @staticmethod
    def is_reasoning_model(model: str) -> bool:
        """Hybrid "thinking" families. Instruct builds (e.g. qwen3:4b-instruct-2507) don't think.

        Note: some Ollama versions ignore think=false for qwen3:4b and put the reasoning in the
        answer, which is why the default chat model is the instruct build.
        """
        name = model.lower()
        families = ("qwen3", "deepseek-r1", "gpt-oss")
        return name.startswith(families) and "instruct" not in name

    def _payload(
        self, messages: list[dict], stream: bool, fmt: str | None, top: int = 0
    ) -> dict:
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "options": {"temperature": 0, "num_ctx": self.num_ctx},
        }
        # Reasoning models (qwen3, deepseek-r1...) can skip their thinking phase for RAG,
        # where the answer is mostly reading, not reasoning. It cuts latency a lot on a laptop.
        if self.is_reasoning_model(self.model):
            payload["think"] = False
        if fmt:
            payload["format"] = fmt
        if top:  # per-token probabilities and the top alternatives (Ollama 0.12+)
            payload["logprobs"] = True
            payload["top_logprobs"] = top
        return payload

    def stream(self, messages: list[dict]) -> Iterator[str]:
        for piece in self.stream_detailed(messages, top=0):
            yield piece["text"]

    def stream_detailed(self, messages: list[dict], top: int = 3) -> Iterator[dict]:
        """Yield {"text", "p", "alts"}: each piece with its probability and the runner-up tokens.

        p and alts are None/[] when the server doesn't report probabilities.
        """
        with self._client.stream(
            "POST", "/api/chat", json=self._payload(messages, True, None, top)
        ) as resp:
            if resp.status_code == 404:
                raise RuntimeError(f"Model '{self.model}' not found. Run: ollama pull {self.model}")
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                piece = chunk.get("message", {}).get("content", "")
                if not piece:
                    continue
                lps = chunk.get("logprobs") or []
                first = lps[0] if lps else {}
                yield {
                    "text": piece,
                    "p": _prob(first.get("logprob")),
                    "alts": [[a.get("token", ""), _prob(a.get("logprob"))]
                             for a in first.get("top_logprobs", [])[:top]],
                }

    def complete(self, messages: list[dict], fmt: str | None = None) -> str:
        resp = self._client.post("/api/chat", json=self._payload(messages, False, fmt))
        resp.raise_for_status()
        return resp.json()["message"]["content"]


def _prob(logprob: float | None) -> float | None:
    return None if logprob is None else round(math.exp(logprob), 4)

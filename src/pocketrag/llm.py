"""Minimal Ollama chat client with streaming."""

from __future__ import annotations

import json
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

    def _payload(self, messages: list[dict], stream: bool, fmt: str | None) -> dict:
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
        return payload

    def stream(self, messages: list[dict]) -> Iterator[str]:
        with self._client.stream(
            "POST", "/api/chat", json=self._payload(messages, True, None)
        ) as resp:
            if resp.status_code == 404:
                raise RuntimeError(f"Model '{self.model}' not found. Run: ollama pull {self.model}")
            resp.raise_for_status()
            for line in resp.iter_lines():
                if line:
                    piece = json.loads(line).get("message", {}).get("content", "")
                    if piece:
                        yield piece

    def complete(self, messages: list[dict], fmt: str | None = None) -> str:
        resp = self._client.post("/api/chat", json=self._payload(messages, False, fmt))
        resp.raise_for_status()
        return resp.json()["message"]["content"]

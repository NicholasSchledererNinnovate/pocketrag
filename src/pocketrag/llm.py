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

    def _payload(self, messages: list[dict], stream: bool, fmt: str | None) -> dict:
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "options": {"temperature": 0, "num_ctx": self.num_ctx},
        }
        # Reasoning models (qwen3, deepseek-r1...) can skip their thinking phase for RAG,
        # where the answer is mostly reading, not reasoning. It cuts latency a lot on a laptop.
        if any(self.model.startswith(p) for p in ("qwen3", "deepseek-r1", "gpt-oss")):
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

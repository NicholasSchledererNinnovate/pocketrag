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
        self,
        messages: list[dict],
        stream: bool,
        fmt: str | None,
        top: int = 0,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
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
        if max_tokens:
            payload["options"]["num_predict"] = max_tokens
        if tools:
            payload["tools"] = tools
        if top:  # per-token probabilities and the top alternatives (Ollama 0.12+)
            payload["logprobs"] = True
            payload["top_logprobs"] = top
        return payload

    def stream(self, messages: list[dict]) -> Iterator[str]:
        for piece in self.stream_detailed(messages, top=0):
            if piece["text"]:
                yield piece["text"]

    def stream_detailed(
        self,
        messages: list[dict],
        top: int = 3,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
    ) -> Iterator[dict]:
        """Yield {"text", "p", "alts"}: each piece with its probability and the runner-up tokens.

        p and alts are None/[] when the server doesn't report probabilities. The last item has
        empty text and a "usage" dict: Ollama's real token counts and timings for the call.
        """
        with self._client.stream(
            "POST", "/api/chat", json=self._payload(messages, True, None, top, max_tokens, tools)
        ) as resp:
            if resp.status_code == 404:
                raise RuntimeError(f"Model '{self.model}' not found. Run: ollama pull {self.model}")
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                piece = chunk.get("message", {}).get("content", "")
                if chunk.get("done"):
                    if piece:
                        yield {"text": piece, "p": None, "alts": []}
                    yield {"text": "", "p": None, "alts": [], "usage": _usage(chunk)}
                    continue
                if not piece:
                    continue
                lps = chunk.get("logprobs") or []
                first = lps[0] if lps else {}
                yield {
                    "text": piece,
                    "p": _prob(first.get("logprob")),
                    "alts": [
                        [a.get("token", ""), _prob(a.get("logprob"))]
                        for a in first.get("top_logprobs", [])[:top]
                    ],
                }

    def tool_calls(
        self, messages: list[dict], tools: list[dict], max_tokens: int | None = None
    ) -> tuple[list[dict], dict]:
        """Ask with tools offered. Returns the tool calls the model wants, or [] if it starts
        answering in words. Stops reading at the first word, so a plain answer costs little: the
        real answer is then streamed with the same prompt, which Ollama has cached."""
        calls: list[dict] = []
        usage: dict = {}
        with self._client.stream(
            "POST", "/api/chat", json=self._payload(messages, True, None, 0, max_tokens, tools)
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                msg = chunk.get("message", {})
                calls += msg.get("tool_calls") or []
                if msg.get("content", "").strip() and not calls:
                    break
                if chunk.get("done"):
                    usage = _usage(chunk)
                    break
        return calls, usage

    def complete(self, messages: list[dict], fmt: str | None = None) -> str:
        resp = self._client.post("/api/chat", json=self._payload(messages, False, fmt))
        resp.raise_for_status()
        return resp.json()["message"]["content"]


def _usage(chunk: dict) -> dict:
    ms = lambda ns: round(ns / 1e6, 1) if ns else None  # noqa: E731
    return {
        "prompt_tokens": chunk.get("prompt_eval_count"),
        "answer_tokens": chunk.get("eval_count"),
        "load_ms": ms(chunk.get("load_duration")),
        "prompt_ms": ms(chunk.get("prompt_eval_duration")),
        "eval_ms": ms(chunk.get("eval_duration")),
        "done_reason": chunk.get("done_reason"),
    }


def _prob(logprob: float | None) -> float | None:
    return None if logprob is None else round(math.exp(logprob), 4)

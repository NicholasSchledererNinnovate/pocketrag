"""Concurrency load test: many simulated users hitting one model instance at once.

It answers a practical question: when N people use the same model server at the same time,
what happens to each person's latency and to the server's total throughput?

Targets
  ollama  POST {url}/api/generate directly (isolates the model server)
  api     POST {url}/ask with stream=true (the whole RAG stack: retrieval + prompt + model)

For every concurrency level it sends `requests` requests with at most `concurrency` in flight
and records time to first token (TTFT), total latency, and generated tokens. Run it with
Ollama's OLLAMA_NUM_PARALLEL=1 and then =4 to see batching change the curve.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time
from dataclasses import asdict, dataclass

import httpx

from .llm import OllamaChat

PROMPT = "Explain in about 80 words why a web API might need CORS."


@dataclass
class Sample:
    ttft: float  # seconds until the first token arrived
    total: float  # seconds until the response finished
    tokens: int  # generated tokens (Ollama eval_count, or token events for the API)
    ok: bool


@dataclass
class LevelResult:
    concurrency: int
    requests: int
    errors: int
    wall_s: float
    req_per_s: float
    tokens_per_s: float  # total generated tokens / wall time: server throughput
    per_user_tokens_per_s: float  # median tokens / total for one request: what one user feels
    ttft_p50: float
    ttft_p95: float
    latency_p50: float
    latency_p95: float


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))
    return s[idx]


async def _one_ollama(client: httpx.AsyncClient, model: str, max_tokens: int) -> Sample:
    start = time.perf_counter()
    ttft, tokens = None, 0
    body = {
        "model": model,
        "prompt": PROMPT,
        "stream": True,
        "options": {"temperature": 0, "num_predict": max_tokens},
    }
    if OllamaChat.is_reasoning_model(model):
        body["think"] = False
    async with client.stream("POST", "/api/generate", json=body) as resp:
        resp.raise_for_status()
        async for line in resp.aiter_lines():
            if not line:
                continue
            msg = json.loads(line)
            if ttft is None and msg.get("response"):
                ttft = time.perf_counter() - start
            if msg.get("done"):
                tokens = int(msg.get("eval_count", 0))
    total = time.perf_counter() - start
    return Sample(ttft if ttft is not None else total, total, tokens, True)


async def _one_api(client: httpx.AsyncClient, question: str) -> Sample:
    start = time.perf_counter()
    ttft, tokens = None, 0
    async with client.stream("POST", "/ask", json={"question": question, "stream": True}) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if line == "event: token":
                tokens += 1  # one SSE event per streamed piece, roughly one token
                if ttft is None:
                    ttft = time.perf_counter() - start
    total = time.perf_counter() - start
    return Sample(ttft if ttft is not None else total, total, tokens, True)


async def run_level(
    url: str,
    target: str,
    concurrency: int,
    requests: int,
    model: str,
    max_tokens: int,
    timeout: float = 600.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LevelResult:
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency)

    async with httpx.AsyncClient(
        base_url=url, timeout=timeout, limits=limits, transport=transport
    ) as client:

        async def task() -> Sample:
            async with sem:
                try:
                    if target == "ollama":
                        return await _one_ollama(client, model, max_tokens)
                    return await _one_api(client, "How do I allow my frontend to call my API?")
                except httpx.HTTPError:
                    return Sample(0.0, 0.0, 0, False)

        start = time.perf_counter()
        samples = await asyncio.gather(*(task() for _ in range(requests)))
        wall = time.perf_counter() - start

    ok = [s for s in samples if s.ok]
    per_user = [s.tokens / s.total for s in ok if s.total > 0]
    return LevelResult(
        concurrency=concurrency,
        requests=requests,
        errors=len(samples) - len(ok),
        wall_s=round(wall, 2),
        req_per_s=round(len(ok) / wall, 3) if wall else 0.0,
        tokens_per_s=round(sum(s.tokens for s in ok) / wall, 1) if wall else 0.0,
        per_user_tokens_per_s=round(statistics.median(per_user), 1) if per_user else 0.0,
        ttft_p50=round(percentile([s.ttft for s in ok], 50), 2),
        ttft_p95=round(percentile([s.ttft for s in ok], 95), 2),
        latency_p50=round(percentile([s.total for s in ok], 50), 2),
        latency_p95=round(percentile([s.total for s in ok], 95), 2),
    )


def results_table(results: list[LevelResult]) -> str:
    lines = [
        "| users | req/s | server tok/s | per-user tok/s | TTFT p50 | TTFT p95 "
        "| latency p50 | latency p95 | errors |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.concurrency} | {r.req_per_s} | {r.tokens_per_s} | {r.per_user_tokens_per_s} "
            f"| {r.ttft_p50}s | {r.ttft_p95}s | {r.latency_p50}s | {r.latency_p95}s | {r.errors} |"
        )
    return "\n".join(lines)


def to_json(results: list[LevelResult]) -> str:
    return json.dumps([asdict(r) for r in results], indent=2)

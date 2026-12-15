import asyncio
import json

import httpx

from pocketrag.loadtest import percentile, results_table, run_level


def fake_ollama() -> httpx.MockTransport:
    state = {"in_flight": 0, "peak": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        state["in_flight"] += 1
        state["peak"] = max(state["peak"], state["in_flight"])
        await asyncio.sleep(0.02)
        state["in_flight"] -= 1
        lines = [{"response": "hi"}, {"response": "!", "done": True, "eval_count": 10}]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))

    transport = httpx.MockTransport(handler)
    transport.state = state
    return transport


def test_run_level_respects_concurrency_and_counts_tokens():
    t = fake_ollama()
    r = asyncio.run(run_level("http://x", "ollama", 3, 9, "llama3.2", 16, transport=t))
    assert r.errors == 0 and r.requests == 9
    assert t.state["peak"] <= 3
    assert r.tokens_per_s > 0 and r.req_per_s > 0
    assert "| 3 |" in results_table([r])


def test_errors_are_counted_not_raised():
    t = httpx.MockTransport(lambda req: httpx.Response(500))
    r = asyncio.run(run_level("http://x", "ollama", 2, 4, "m", 8, transport=t))
    assert r.errors == 4


def test_percentile():
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([], 95) == 0.0

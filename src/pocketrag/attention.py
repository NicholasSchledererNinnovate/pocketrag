"""Real attention, read from a small open model that re-reads the prompt and the answer.

Ollama does not expose attention weights, so the answer's own model can't be inspected.
Instead a small model from the same family (Qwen3 0.6B by default) reads exactly the prompt the
answer model read, followed by the answer, in one forward pass. Forward hooks keep, for every
layer, the attention each answer token paid to every earlier token, averaged over heads.

torch and transformers are optional (`pip install '.[attention]'`); without them the API says
so instead of failing. Results are kept for the last few answers only.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict

import numpy as np

MODEL = os.environ.get("POCKETRAG_ATTENTION_MODEL", "Qwen/Qwen3-0.6B")
KEEP = 6  # answers kept in memory


def available() -> str | None:
    """None when the feature can run, else the reason it can't."""
    if os.environ.get("POCKETRAG_ATTENTION", "1") == "0":
        return "attention is switched off on this server (POCKETRAG_ATTENTION=0)"
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError as exc:
        return f"attention needs torch and transformers ({exc.name} is not installed)"
    return None


def _plain(messages: list[dict]) -> list[dict]:
    """Messages as a chat template accepts them: tool calls and results become plain text."""
    out = []
    for m in messages:
        content = m.get("content") or ""
        if m["role"] == "tool":
            out.append({"role": "tool", "content": content})
        elif m["role"] == "assistant" and m.get("tool_calls") and not content:
            calls = "; ".join(
                f"{c['function']['name']}({c['function'].get('arguments')})"
                for c in m["tool_calls"]
            )
            out.append({"role": "assistant", "content": f"[calls {calls}]"})
        else:
            out.append({"role": m["role"], "content": content})
    return out


def segments(text: str, messages: list[dict], answer_at: int) -> list[tuple[int, int, str, int]]:
    """(start, end, kind, n) spans of the rendered prompt: which part each character is from.

    kind is system, history, tool, passage (n = its number), question, glue or answer.
    """
    spans: list[tuple[int, int, str, int]] = []
    cur = 0
    last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=-1)
    for i, m in enumerate(messages):
        c = m["content"]
        at = text.find(c, cur) if c else -1
        if at < 0:
            continue
        end = at + len(c)
        if m["role"] == "system":
            spans.append((at, end, "system", 0))
        elif m["role"] == "tool":
            spans.append((at, end, "tool", 0))
        elif i == last_user:
            marks = [
                (mm.start(), int(mm.group(1)))
                for mm in re.finditer(r"\[(\d+)\] source:", text[at:end])
            ]
            q = text.rfind("Question:", at, end)
            q = q if q >= 0 else (at if not marks else end)
            if marks and marks[0][0] > 0:
                spans.append((at, at + marks[0][0], "glue", 0))
            for k, (off, n) in enumerate(marks):
                stop = at + marks[k + 1][0] if k + 1 < len(marks) else q
                spans.append((at + off, stop, "passage", n))
            spans.append((q, end, "question", 0))
        else:
            spans.append((at, end, "history", 0))
        cur = end
    spans.append((answer_at, len(text), "answer", 0))
    return spans


class _Model:
    """Loaded once, on first use, and shared."""

    lock = threading.Lock()
    tok = None
    lm = None

    @classmethod
    def get(cls):
        with cls.lock:
            if cls.lm is None:
                import torch
                from transformers import AutoModelForCausalLM, AutoTokenizer

                torch.set_num_threads(max(1, os.cpu_count() or 1))
                cls.tok = AutoTokenizer.from_pretrained(MODEL)
                cls.lm = AutoModelForCausalLM.from_pretrained(
                    MODEL, dtype=torch.float32, attn_implementation="eager"
                ).eval()
            return cls.tok, cls.lm


class AttentionStore:
    def __init__(self) -> None:
        self.items: OrderedDict[str, dict] = OrderedDict()
        self.lock = threading.Lock()

    def put(self, rid: str, messages: list[dict], answer: str) -> None:
        """Remember an answer, and start reading its attention in the background."""
        if not answer.strip() or available():
            return
        item = {"state": "queued", "messages": _plain(messages), "answer": answer}
        with self.lock:
            self.items[rid] = item
            while len(self.items) > KEEP:
                self.items.popitem(last=False)
        threading.Thread(target=self._run, args=(item,), daemon=True).start()

    def get(self, rid: str) -> dict | None:
        with self.lock:
            return self.items.get(rid)

    def _run(self, item: dict) -> None:
        try:
            item["state"] = "loading model" if _Model.lm is None else "reading"
            tok, lm = _Model.get()
            item["state"] = "reading"
            t0 = time.perf_counter()
            self._read(item, tok, lm)
            item["ms"] = round((time.perf_counter() - t0) * 1000)
            item["state"] = "ready"
        except Exception as exc:  # shown to the user rather than lost in a thread
            item["state"], item["error"] = "error", f"{type(exc).__name__}: {exc}"

    @staticmethod
    def _read(item: dict, tok, lm) -> None:
        import torch

        msgs = item["messages"]
        try:
            prompt = tok.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        except TypeError:
            prompt = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        text = prompt + item["answer"]
        enc = tok(text, return_offsets_mapping=True, add_special_tokens=False)
        ids, offs = enc["input_ids"], enc["offset_mapping"]
        first = next((i for i, (a, b) in enumerate(offs) if b > len(prompt)), len(ids))
        rows: list[np.ndarray] = []

        def hook(_mod, _args, out):
            w = out[1] if isinstance(out, tuple) and len(out) > 1 else None
            if w is not None:  # (batch, heads, query, key): keep answer rows, mean over heads
                rows.append(w[0, :, first:, :].float().mean(0).to(torch.float16).numpy())

        hooks = [layer.self_attn.register_forward_hook(hook) for layer in lm.model.layers]
        try:
            with torch.no_grad():
                # Not output_attentions=True: that would keep every layer's full attention
                # (~4 GB for a long prompt). The hooks keep only the answer rows, per layer.
                lm(torch.tensor([ids]), use_cache=False)
        finally:
            for h in hooks:
                h.remove()
        if not rows:
            raise RuntimeError("the model returned no attention weights")
        spans = segments(text, msgs, len(prompt))

        def part(a: int, b: int) -> tuple[str, int]:
            mid = (a + b) // 2 if b > a else a
            for s0, s1, kind, n in spans:
                if s0 <= mid < s1:
                    return kind, n
            return "glue", 0

        toks = []
        for a, b in offs:
            kind, n = part(a, b)
            toks.append(
                {
                    "t": text[a:b],
                    "k": kind,
                    "n": n,
                    "a": a - len(prompt) if kind == "answer" else None,
                }
            )
        item.update(tokens=toks, first=first, attn=np.stack(rows), answer_offset=len(prompt))

    def weights(self, rid: str, pos: int, layer: int | None) -> dict | None:
        """Attention from the answer token covering character `pos` of the answer."""
        item = self.get(rid)
        if not item or item.get("state") != "ready":
            return None
        toks, first = item["tokens"], item["first"]
        q = next(
            (
                i
                for i in range(first, len(toks))
                if toks[i]["a"] is not None and toks[i]["a"] + len(toks[i]["t"]) > pos
            ),
            len(toks) - 1,
        )
        att = item["attn"]
        row = (
            att[:, q - first, :].astype(np.float32).mean(0)
            if layer is None
            else att[layer, q - first, :].astype(np.float32)
        )
        row = row[: q + 1]
        # The very first token soaks up a large share of attention in every transformer (an
        # "attention sink") and carries no meaning; report it, then spread the rest to 100%.
        sink = float(row[0])
        rest = row.copy()
        rest[0] = 0
        total = float(rest.sum()) or 1.0
        rest = rest / total
        share: dict[str, float] = {}
        for i, w in enumerate(rest):
            k = toks[i]["k"] + (f":{toks[i]['n']}" if toks[i]["k"] == "passage" else "")
            share[k] = share.get(k, 0.0) + float(w)
        return {
            "query": q,
            "token": toks[q]["t"],
            "sink": round(sink, 4),
            "weights": [round(float(w), 5) for w in rest],
            "share": {k: round(v, 4) for k, v in sorted(share.items(), key=lambda x: -x[1])},
        }

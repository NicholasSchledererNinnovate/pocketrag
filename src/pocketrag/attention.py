"""Real attention, read from a small open model that re-reads the prompt and the answer.

Ollama does not expose attention weights, so the answer's own model can't be inspected.
Instead a small model from the same family (Qwen3 0.6B by default) reads exactly the prompt the
answer model read, followed by the answer, in one forward pass. Forward hooks keep, for every
layer, the attention each answer token paid to every earlier token, averaged over heads.

torch and transformers are optional (`pip install '.[attention]'`); without them the API says
so instead of failing. Results are kept for the last few answers only.
"""

from __future__ import annotations

import gzip
import json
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
            item["state"] = "packing"
            self._pack_all(item)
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

    def view(self, rid: str, layer: int | None) -> bytes | None:
        """Every answer token's attention in one layer (None = all layers averaged), gzipped."""
        item = self.get(rid)
        if not item or item.get("state") != "ready":
            return None
        layer = None if layer is None else min(layer, item["layers"] - 1)
        return item["views"]["avg" if layer is None else layer]

    @staticmethod
    def _pack_all(item: dict) -> None:
        """Pack the average and every layer up front: once an answer is ready, nothing is
        left to compute, and switching layers is as quick as hovering."""
        item["layers"] = item["attn"].shape[0]
        item["views"] = {"avg": AttentionStore._pack(item, None)}
        for layer in range(item["layers"]):
            item["views"][layer] = AttentionStore._pack(item, layer)
        del item["attn"]  # the packed views are all the browser needs

    @staticmethod
    def _pack(item: dict, layer: int | None) -> bytes:
        """One layer packed for the browser as gzipped JSON (mostly zeros, so ~10x smaller).

        Per answer token (one row each): `sink`, the share the very first token took; `share`,
        the rest split by prompt part; and `heat`, 0-255 per earlier token, scaled to that row's
        strongest word other than itself. The first token soaks up a large share of attention
        in every transformer (an "attention sink") and carries no meaning, so it is reported
        apart and the rest is spread to 100%.
        """
        att, first, toks = item["attn"], item["first"], item["tokens"]
        mat = att.astype(np.float32).mean(0) if layer is None else att[layer].astype(np.float32)
        names = [t["k"] + (f":{t['n']}" if t["k"] == "passage" else "") for t in toks]
        parts = list(dict.fromkeys(names))
        part_of = np.array([parts.index(n) for n in names])
        sink, share, heat = [], [], []
        for r in range(mat.shape[0]):
            q = first + r
            row = mat[r, : q + 1].copy()
            sink.append(round(float(row[0]), 4))
            row[0] = 0
            row /= float(row.sum()) or 1.0
            by_part = np.bincount(part_of[: q + 1], weights=row, minlength=len(parts))
            share.append([round(float(v), 4) for v in by_part])
            others = row.copy()
            others[q] = 0  # a word always looks hard at itself: colour the rest on their own scale
            top = float(others.max()) or 1.0
            heat.append(np.clip(others / top * 255, 0, 255).astype(np.uint8).tolist())
        out = {"layer": layer, "parts": parts, "sink": sink, "share": share, "heat": heat}
        return gzip.compress(json.dumps(out, separators=(",", ":")).encode(), compresslevel=5)

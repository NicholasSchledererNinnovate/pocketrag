"""Live attribution: which retrieved passage each part of the answer draws on, and why.

A local model doesn't report what it attended to, so this measures it from the outside,
token by token, as the answer streams:

- cite:    the answer wrote a [n] marker, pointing at passage n.
- copy:    the last few words of the answer appear word for word in passage n.
- meaning: when a sentence ends, its embedding is compared with each passage's embedding.

These are evidence of use, not proof of cause. True causal attribution would need the model's
attention weights or re-running it without each passage.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

import numpy as np

HEADER_RE = re.compile(r"^\[(\d+)\] source: (.*?) \| section: (.*)$", re.M)
WORD_RE = re.compile(r"[a-z0-9_]+")
CITE_RE = re.compile(r"\[(\d+)\]")
COPY_WORDS = 4  # a run this long, word for word, counts as copied


@dataclass(frozen=True)
class Passage:
    n: int
    source: str
    section: str
    text: str


def parse_passages(messages: list[dict]) -> list[Passage]:
    """Recover the numbered passages from the prompt that pipeline.format_context built."""
    for m in messages:
        content = m.get("content", "")
        heads = list(HEADER_RE.finditer(content))
        if heads:
            out = []
            for i, h in enumerate(heads):
                end = heads[i + 1].start() if i + 1 < len(heads) else len(content)
                body = content[h.end() : end].strip()
                # The question follows the last passage; cut it off at the next blank-line label.
                if i + 1 == len(heads):
                    body = re.split(r"\n\n(?:Question|QUESTION)\b", body)[0]
                out.append(Passage(int(h.group(1)), h.group(2), h.group(3), body))
            return out
    return []


class Attributor:
    def __init__(self, passages: list[Passage], embedder=None) -> None:
        self.passages = passages
        self.embedder = embedder
        self.grams = [_ngrams(WORD_RE.findall(p.text.lower())) for p in passages]
        self.pvecs = None
        if embedder is not None and passages:
            try:
                self.pvecs = embedder.embed_documents([p.text for p in passages])
            except Exception:  # meaning links are optional; copy and cite still work
                self.pvecs = None
        self.text = ""
        self.tok_starts: list[int] = []  # char offset where each token starts
        self.sent_from = 0  # first token of the current sentence
        self.cited: set[tuple[int, int]] = set()

    def feed(self, piece: str) -> list[dict]:
        out: list[dict] = []
        i = len(self.tok_starts)
        # A sentence ended before this token if the text ends in . ! ? and this piece starts anew.
        ended = re.search(r"[.!?]$", self.text) and piece[:1].isspace()
        if i and (ended or "\n" in piece[:1]):
            out += self._sentence(i - 1)
        self.tok_starts.append(len(self.text))
        self.text += piece

        for m in CITE_RE.finditer(self.text, max(0, len(self.text) - len(piece) - 4)):
            n, key = int(m.group(1)), (int(m.group(1)), m.start())
            if 1 <= n <= len(self.passages) and key not in self.cited:
                self.cited.add(key)
                out.append({"kind": "cite", "n": n, "from": i, "to": i})

        words = list(WORD_RE.finditer(self.text.lower()))
        if len(words) >= COPY_WORDS and words[-1].end() > len(self.text) - len(piece) - 1:
            tail = tuple(w.group() for w in words[-COPY_WORDS:])
            start = self._tok_at(words[-COPY_WORDS].start())
            for p, grams in zip(self.passages, self.grams, strict=True):
                if tail in grams:
                    out.append(
                        {"kind": "copy", "n": p.n, "from": start, "to": i, "words": " ".join(tail)}
                    )
        return out

    def finish(self) -> list[dict]:
        return self._sentence(len(self.tok_starts) - 1) if self.tok_starts else []

    def _sentence(self, last: int) -> list[dict]:
        first, self.sent_from = self.sent_from, last + 1
        if self.pvecs is None or first > last:
            return []
        stop = self.tok_starts[last + 1] if last + 1 < len(self.tok_starts) else None
        text = self.text[self.tok_starts[first] : stop]
        text = CITE_RE.sub("", text).strip()
        if len(WORD_RE.findall(text.lower())) < 3:
            return []
        try:
            q = self.embedder.embed_query(text)
        except Exception:
            return []
        sims = [round(float(x), 3) for x in np.asarray(self.pvecs) @ np.asarray(q)]
        best = int(np.argmax(sims))
        return [
            {
                "kind": "meaning",
                "n": self.passages[best].n,
                "from": first,
                "to": last,
                "sims": sims,
                "text": text[:200],
            }
        ]

    def _tok_at(self, char: int) -> int:
        return max(0, bisect.bisect_right(self.tok_starts, char) - 1)


def _ngrams(words: list[str]) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + COPY_WORDS]) for i in range(len(words) - COPY_WORDS + 1)}

"""Structure-aware chunking for Markdown and plain text.

Each chunk keeps the path of headings above it ("Request Files > UploadFile"). That path is
prepended to the text that gets embedded and keyword-indexed, so a chunk that only says
"use it like this" still carries what "it" is. This is a cheap form of contextual retrieval.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
ANCHOR_RE = re.compile(r"\s*\{\s*#[^}]*\}\s*$")  # "Title { #title }" -> "Title"
INCLUDE_RE = re.compile(r"^\{\*.*\*\}\s*$")  # mkdocs code-include directives
FENCE_RE = re.compile(r"^(```|~~~)")


@dataclass(frozen=True)
class Chunk:
    source: str
    ordinal: int
    heading: str
    text: str

    @property
    def id(self) -> str:
        return f"{self.source}#{self.ordinal}"

    def indexed_text(self) -> str:
        """What we embed and keyword-index: heading path plus body."""
        return f"{self.heading}\n\n{self.text}" if self.heading else self.text


def _sections(text: str) -> list[tuple[str, str]]:
    """Split Markdown into (heading_path, body) sections, ignoring '#' inside code fences."""
    sections: list[tuple[str, list[str]]] = []
    stack: list[tuple[int, str]] = []
    body: list[str] = []
    in_fence = False

    def flush() -> None:
        path = " > ".join(title for _, title in stack)
        if any(line.strip() for line in body):
            sections.append((path, list(body)))
        body.clear()

    for line in text.splitlines():
        if FENCE_RE.match(line.strip()):
            in_fence = not in_fence
        match = None if in_fence else HEADING_RE.match(line)
        if match:
            flush()
            level, title = len(match.group(1)), ANCHOR_RE.sub("", match.group(2)).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            continue
        if INCLUDE_RE.match(line.strip()):
            continue
        body.append(line)
    flush()
    return [(path, "\n".join(lines).strip()) for path, lines in sections]


def _paragraphs(body: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


def _windows(words: list[str], size: int, overlap: int) -> list[list[str]]:
    step = max(1, size - overlap)
    return [words[i : i + size] for i in range(0, max(1, len(words) - overlap), step)]


def chunk_document(source: str, text: str, size: int = 220, overlap: int = 40) -> list[Chunk]:
    """Pack paragraphs into chunks of about `size` words, never crossing a heading.

    Paragraphs longer than `size` are split with a sliding window. Consecutive chunks in the
    same section share `overlap` words so a fact on a boundary is not lost.
    """
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")
    chunks: list[Chunk] = []
    for heading, body in _sections(text):
        pieces: list[list[str]] = []
        current: list[str] = []
        for para in _paragraphs(body):
            words = para.split()
            if len(words) > size:
                if current:
                    pieces.append(current)
                    current = []
                pieces.extend(_windows(words, size, overlap))
                continue
            if current and len(current) + len(words) > size:
                pieces.append(current)
                current = current[-overlap:] if overlap else []
            current = current + words
        if current:
            pieces.append(current)
        for words in pieces:
            chunks.append(Chunk(source, len(chunks), heading, " ".join(words)))
    return chunks

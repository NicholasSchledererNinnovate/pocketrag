"""Structured facts about each document, stored as plain SQL tables next to the RAG index.

This is the "do it at ingest time" half of the RAG-vs-SQL experiment (experiments/003). Some
questions are about the collection rather than about a passage: "how many pages have no code
examples?", "which page is longest?". Top-k retrieval can't answer those, because no single
chunk holds the answer. A few columns extracted once, when the documents are loaded, turn them
into one SELECT.

Tables (all derived deterministically from the Markdown, no model involved):
  pages(source, title, words, sections, code_examples, tips, notes, warnings)
  sections(source, level, heading)
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import astuple, dataclass
from pathlib import Path

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
ANCHOR_RE = re.compile(r"\s*\{\s*#[^}]*\}\s*$")  # "Title { #title }" -> "Title"
INCLUDE_RE = re.compile(r"^\{\*.*\*\}\s*$")  # mkdocs code-include directive = one code example
FENCE_RE = re.compile(r"^(```|~~~)")
BOX_RE = re.compile(r"^///\s*(tip|note|warning|danger|info|check)\b", re.I)

FACTS_SCHEMA = """
DROP TABLE IF EXISTS pages;
DROP TABLE IF EXISTS sections;
CREATE TABLE pages (
    source TEXT PRIMARY KEY,      -- file name, e.g. 'cors.md' (same as chunks.source)
    title TEXT NOT NULL,          -- the page's '# ' heading
    words INTEGER NOT NULL,       -- whitespace-separated words in the file
    sections INTEGER NOT NULL,    -- number of '##'..'######' headings
    code_examples INTEGER NOT NULL, -- fenced code blocks + included example files
    tips INTEGER NOT NULL,        -- '/// tip' boxes
    notes INTEGER NOT NULL,       -- '/// note' and '/// info' boxes
    warnings INTEGER NOT NULL     -- '/// warning' and '/// danger' boxes
);
CREATE TABLE sections (
    source TEXT NOT NULL,         -- references pages.source
    level INTEGER NOT NULL,       -- 2 for '##', 3 for '###', ...
    heading TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class PageFacts:
    source: str
    title: str
    words: int
    sections: int
    code_examples: int
    tips: int
    notes: int
    warnings: int


def parse_page(source: str, text: str) -> tuple[PageFacts, list[tuple[int, str]]]:
    title, headings, code, boxes = source, [], 0, {"tip": 0, "note": 0, "warning": 0}
    in_fence = False
    for raw in text.splitlines():
        line = raw.strip()
        if FENCE_RE.match(line):
            if not in_fence:
                code += 1
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if INCLUDE_RE.match(line):
            code += 1
        elif m := HEADING_RE.match(raw):
            level, name = len(m.group(1)), ANCHOR_RE.sub("", m.group(2)).strip()
            if level == 1 and title == source:
                title = name
            elif level > 1:
                headings.append((level, name))
        elif m := BOX_RE.match(line):
            kind = m.group(1).lower()
            boxes[{"info": "note", "check": "tip", "danger": "warning"}.get(kind, kind)] += 1
    facts = PageFacts(
        source,
        title,
        len(text.split()),
        len(headings),
        code,
        boxes["tip"],
        boxes["note"],
        boxes["warning"],
    )
    return facts, headings


def build_facts(db: sqlite3.Connection, corpus: Path) -> int:
    """(Re)build the facts tables from every .md file in `corpus`. Returns the page count."""
    files = sorted(p for p in corpus.glob("*.md"))
    with db:
        db.executescript(FACTS_SCHEMA)
        for path in files:
            facts, headings = parse_page(path.name, path.read_text(encoding="utf-8"))
            db.execute("INSERT INTO pages VALUES (?,?,?,?,?,?,?,?)", astuple(facts))
            db.executemany(
                "INSERT INTO sections VALUES (?,?,?)",
                [(path.name, level, h) for level, h in headings],
            )
    return len(files)

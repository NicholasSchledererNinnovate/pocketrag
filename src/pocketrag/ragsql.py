"""Experiment 003: is RAG overcomplicated? Vector RAG vs SQL on the same documents and model.

Five ways to answer a question, all using the same chat model and the same SQLite file:

  vector   embed the question, top-k chunks by cosine, answer with citations (classic RAG)
  keyword  one SQL full-text query (SQLite FTS5, BM25), top-k chunks, answer. No embeddings.
  hybrid   both lists fused with RRF (the lab's default)
  sql      text-to-SQL: the model writes one read-only SELECT over the chunks and a small
           `pages` facts table (see facts.py), we run it, the model answers from the rows
  router   the model first decides "sql" or "rag" per question, then uses sql or hybrid

Three question sets, each built to favour a different arm:

  semantic   eval/questions.jsonl: paraphrased "how do I" questions that avoid the docs' words
  exact      eval/rag_vs_sql/exact.jsonl: questions that name an exact identifier
  aggregate  eval/rag_vs_sql/aggregate.jsonl: counting, ranking and listing across pages,
             with ground truth computed from the files (scored without an LLM judge)

    python -m pocketrag.ragsql run              # everything, needs Ollama
    python -m pocketrag.ragsql run --no-llm     # retrieval-only, offline with --embedder hash
"""

from __future__ import annotations

import json
import re
import sqlite3
import statistics
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from .config import Settings
from .embeddings import build_embedder
from .evaluate import Question, dedupe, is_abstention, judge, load_questions
from .facts import build_facts
from .llm import OllamaChat
from .pipeline import NO_ANSWER, RAG, ChatModel, format_context
from .retrieval import Mode, Retriever
from .store import VectorStore

ROOT = Path(__file__).resolve().parents[2]
SETS = {
    "semantic": ROOT / "eval" / "questions.jsonl",
    "exact": ROOT / "eval" / "rag_vs_sql" / "exact.jsonl",
    "aggregate": ROOT / "eval" / "rag_vs_sql" / "aggregate.jsonl",
}
ARMS = ["vector", "keyword", "hybrid", "sql", "router"]
MAX_ROWS = 30
MAX_CELL = 600

# -- the text-to-SQL arm --------------------------------------------------------------------
SCHEMA_DOC = """SQLite database of a documentation site. One row per page in `pages`.

pages(source TEXT,       -- file name, e.g. 'cors.md'
      title TEXT,        -- page title
      words INTEGER,     -- page length in words
      sections INTEGER,  -- number of headings below the title
      code_examples INTEGER, tips INTEGER, notes INTEGER, warnings INTEGER)  -- counts per page
sections(source TEXT, level INTEGER, heading TEXT)  -- every heading below the title
chunks(source TEXT, ordinal INTEGER, heading TEXT, text TEXT)  -- page text in passages
chunks_fts  -- full-text index over chunks(heading, text); join on chunks_fts.rowid = chunks.rowid

Tips:
- Exact, case-sensitive mention of a term: SELECT DISTINCT source FROM chunks
  WHERE instr(text, 'Term') > 0   (LIKE is case-insensitive in SQLite)
- Passages about a topic: SELECT c.source, c.heading, c.text FROM chunks_fts
  JOIN chunks c ON c.rowid = chunks_fts.rowid WHERE chunks_fts MATCH 'word1 OR word2'
  ORDER BY bm25(chunks_fts) LIMIT 5"""

SQL_PROMPT = """{schema}

Write ONE read-only SQLite SELECT statement that gets the data needed to answer the question.
Return JSON: {{"sql": "<the query>"}}

Question: {question}"""

SQL_RETRY = """That query failed with: {error}
Return a corrected query as JSON: {{"sql": "<the query>"}}"""

ANSWER_PROMPT = """Question: {question}

To answer it, this SQL query was run against the documentation database:
{sql}

It returned these rows (JSON, at most {max_rows}):
{rows}

Answer the question using ONLY these rows. Be concise.
If the rows do not contain the answer, reply exactly: "{no_answer}\""""

ROUTE_PROMPT = """Decide how to answer a question about a documentation site.
"sql": it asks to count, rank, list or compare across pages, or about page facts such as
       titles, length, number of sections, code examples, tips or warnings, or which pages
       mention a term.
"rag": it asks what something is, how something works, or how to do something.
Return JSON: {{"route": "sql"}} or {{"route": "rag"}}

Question: {question}"""


class UnsafeQuery(ValueError):
    pass


def run_select(db_path: str, sql: str, max_rows: int = MAX_ROWS) -> tuple[list[str], list[list]]:
    """Run one SELECT on a read-only connection. Returns (columns, rows)."""
    query = sql.strip().rstrip(";").strip()
    if not re.match(r"(?is)^(select|with)\b", query):
        raise UnsafeQuery("only SELECT (or WITH ... SELECT) queries are allowed")
    if ";" in query:
        raise UnsafeQuery("only one statement is allowed")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    steps = 0

    def budget() -> int:  # abort runaway queries (e.g. accidental cross joins)
        nonlocal steps
        steps += 1
        return 1 if steps > 20_000 else 0

    con.set_progress_handler(budget, 1000)
    try:
        cur = con.execute(query)
        cols = [d[0] for d in cur.description or []]
        rows = []
        for row in cur.fetchmany(max_rows):
            cells = []
            for raw in row:
                cell = raw
                if isinstance(raw, bytes):
                    cell = "<binary>"
                elif isinstance(raw, str) and len(raw) > MAX_CELL:
                    cell = raw[:MAX_CELL] + "…"
                cells.append(cell)
            rows.append(cells)
        return cols, rows
    finally:
        con.close()


def parse_json_field(raw: str, key: str) -> str:
    try:
        value = json.loads(raw).get(key, "")
        return value if isinstance(value, str) else ""
    except (json.JSONDecodeError, AttributeError):
        m = re.search(r"(?is)(select|with)\b.*", raw)  # model ignored the JSON format
        return m.group(0).strip("`\n ") if m and key == "sql" else ""


@dataclass
class Result:
    text: str
    sources: list[str]
    llm_calls: int
    context: str = ""
    sql: str | None = None
    error: str | None = None
    route: str | None = None


class RagArm:
    def __init__(self, retriever: Retriever, llm: ChatModel, mode: Mode, k: int) -> None:
        self.rag = RAG(retriever, llm, k, mode)

    def answer(self, question: str) -> Result:
        hits = self.rag.retrieve(question)
        text = "".join(self.rag.stream(question, hits))
        return Result(text, dedupe([h.chunk.source for h in hits]), 1, format_context(hits))


class SqlArm:
    def __init__(self, db_path: str, llm: ChatModel) -> None:
        self.db_path = db_path
        self.llm = llm

    def answer(self, question: str) -> Result:
        messages = [
            {"role": "user", "content": SQL_PROMPT.format(schema=SCHEMA_DOC, question=question)}
        ]
        calls, error, cols, rows = 0, None, [], []
        sql = ""
        for _attempt in range(2):  # one retry, with the error message
            raw = self.llm.complete(messages, fmt="json")
            calls += 1
            sql = parse_json_field(raw, "sql")
            try:
                cols, rows = run_select(self.db_path, sql)
                error = None
                break
            except (sqlite3.Error, UnsafeQuery) as e:
                error = str(e)
                messages += [
                    {"role": "assistant", "content": raw},
                    {"role": "user", "content": SQL_RETRY.format(error=error)},
                ]
        if error:
            return Result(NO_ANSWER, [], calls, "", sql, error)
        table = json.dumps([dict(zip(cols, r, strict=True)) for r in rows], default=str)
        prompt = ANSWER_PROMPT.format(
            question=question, sql=sql, rows=table, max_rows=MAX_ROWS, no_answer=NO_ANSWER
        )
        text = self.llm.complete([{"role": "user", "content": prompt}])
        sources = dedupe([str(r[cols.index("source")]) for r in rows]) if "source" in cols else []
        return Result(text, sources, calls + 1, f"SQL: {sql}\nRows: {table}", sql)


class RouterArm:
    def __init__(self, llm: ChatModel, sql: SqlArm, rag: RagArm) -> None:
        self.llm, self.sql, self.rag = llm, sql, rag

    def answer(self, question: str) -> Result:
        raw = self.llm.complete(
            [{"role": "user", "content": ROUTE_PROMPT.format(question=question)}], fmt="json"
        )
        route = "sql" if parse_json_field(raw, "route").strip().lower() == "sql" else "rag"
        result = (self.sql if route == "sql" else self.rag).answer(question)
        result.llm_calls += 1
        result.route = route
        return result


# -- scoring -------------------------------------------------------------------------------
def load_pages(db_path: str) -> dict[str, str]:
    con = sqlite3.connect(db_path)
    try:
        return dict(con.execute("SELECT source, title FROM pages"))
    finally:
        con.close()


def mentioned_pages(text: str, pages: dict[str, str]) -> set[str]:
    """Pages an answer names: by file name ('request-files.md', or 'request-files' for
    multi-word names) or by exact title. Longest names are matched first and blanked out, so
    'Query Parameters and String Validations' doesn't also count as 'Query Parameters'."""
    names = []
    for source, title in pages.items():
        names.append((source, source))
        stem = source.removesuffix(".md")
        if "-" in stem:
            names.append((stem, source))
        if title:
            names.append((title, source))
    found = set()
    for name, source in sorted(names, key=lambda n: -len(n[0])):
        pattern = rf"(?<![\w-]){re.escape(name)}(?![\w-]|\.md)"
        if re.search(pattern, text):
            found.add(source)
            text = re.sub(pattern, " ", text)
    return found


def first_number(text: str) -> float | None:
    clean = re.sub(r"\[\d+\]", " ", text)  # citation markers like [1] are not answers
    clean = re.sub(r"(?<=\d),(?=\d{3})", "", clean)  # 1,000 -> 1000
    m = re.search(r"-?\d+(?:\.\d+)?", clean)
    return float(m.group(0)) if m else None


def score_aggregate(item: dict, text: str, pages: dict[str, str]) -> float:
    """1.0 for a fully right answer, else the F1 overlap for lists, else 0."""
    if is_abstention(text):
        return 0.0
    if item["kind"] == "count":
        n = first_number(text)
        return float(n is not None and abs(n - item["expected"]) <= item.get("tolerance", 0))
    expected = {item["expected"]} if item["kind"] == "one" else set(item["expected"])
    got = mentioned_pages(text, pages)
    if not got:
        return 0.0
    tp = len(expected & got)
    return 2 * tp / (len(expected) + len(got))


# -- running -------------------------------------------------------------------------------
@dataclass
class ArmSummary:
    arm: str
    by_set: dict[str, dict] = field(default_factory=dict)
    p50_seconds: float = 0.0
    llm_calls_per_q: float = 0.0
    needs_embeddings: bool = False


def _mean(xs: list[float]) -> float | None:
    return round(statistics.fmean(xs), 3) if xs else None


def run_arm(
    name: str,
    arm,
    sets: dict[str, list],
    pages: dict[str, str],
    judge_llm: ChatModel | None,
    log: Callable[[str], None],
) -> tuple[ArmSummary, list[dict]]:
    rows, secs, calls = [], [], []
    summary = ArmSummary(name, needs_embeddings=name in {"vector", "hybrid", "router"})
    for set_name, items in sets.items():
        scores: dict[str, list[float]] = {"correct": [], "gold_found": [], "abstained_ok": []}
        for item in items:
            q = item if isinstance(item, Question) else None
            question = q.question if q else item["question"]
            start = time.perf_counter()
            try:
                res = arm.answer(question)
            except Exception as e:  # one bad question must not stop the run
                res = Result(NO_ANSWER, [], 0, error=f"{type(e).__name__}: {e}")
            took = time.perf_counter() - start
            secs.append(took)
            calls.append(res.llm_calls)
            row = {
                "arm": name,
                "set": set_name,
                "id": q.id if q else item["id"],
                "seconds": round(took, 2),
                **asdict(res),
            }
            row.pop("context")
            if q is None:  # aggregate: deterministic score against computed ground truth
                row["score"] = score_aggregate(item, res.text, pages)
                scores["correct"].append(row["score"])
            elif not q.answerable:
                scores["abstained_ok"].append(float(is_abstention(res.text)))
            else:
                scores["gold_found"].append(float(bool(set(res.sources) & set(q.gold_sources))))
                if judge_llm and not is_abstention(res.text):
                    row.update(judge(judge_llm, q, res.text, res.context))
                    scores["correct"].append(float(row.get("correct", 0)))
                elif judge_llm:
                    scores["correct"].append(0.0)
            rows.append(row)
            log(
                f"{name:8} {set_name:9} {row['id']}  {took:5.1f}s  "
                f"{row.get('score', row.get('correct', ''))}"
            )
        summary.by_set[set_name] = {k: _mean(v) for k, v in scores.items()}
    summary.p50_seconds = round(statistics.median(secs), 2) if secs else 0.0
    summary.llm_calls_per_q = round(statistics.fmean(calls), 2) if calls else 0.0
    return summary, rows


def _fmt(x: float | None) -> str:
    return "-" if x is None else f"{x:.2f}"


def results_table(summaries: list[ArmSummary]) -> str:
    lines = [
        "| arm | semantic: correct | semantic: right page found | semantic: abstains when it "
        "should | exact term: correct | exact term: right page found | aggregate: correct | "
        "p50 seconds | LLM calls / question | needs an embedding model |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        sem, ex, ag = (s.by_set.get(k, {}) for k in ("semantic", "exact", "aggregate"))
        lines.append(
            f"| {s.arm} | {_fmt(sem.get('correct'))} | {_fmt(sem.get('gold_found'))} | "
            f"{_fmt(sem.get('abstained_ok'))} | {_fmt(ex.get('correct'))} | "
            f"{_fmt(ex.get('gold_found'))} | {_fmt(ag.get('correct'))} | {s.p50_seconds} | "
            f"{s.llm_calls_per_q} | {'yes' if s.needs_embeddings else 'no'} |"
        )
    return "\n".join(lines)


def retrieval_only(retriever: Retriever, sets: dict[str, list], k: int) -> str:
    """No LLM: does the right page reach the top k? Only meaningful for semantic/exact."""
    lines = [
        "| retriever | " + " | ".join(f"{s}: hit@{k}" for s in sets) + " |",
        "|---|" + "---|" * len(sets),
    ]
    for mode in (Mode.dense, Mode.keyword, Mode.hybrid):
        cells = []
        for items in sets.values():
            hits = []
            for q in items:
                if isinstance(q, Question) and q.answerable:
                    ranked = dedupe(
                        [h.chunk.source for h in retriever.search(q.question, k * 4, mode)]
                    )
                    hits.append(float(bool(set(ranked[:k]) & set(q.gold_sources))))
            cells.append(_fmt(_mean(hits)))
        label = {"dense": "vector", "keyword": "keyword (SQL FTS5)"}.get(mode.value, mode.value)
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def load_sets(names: list[str], limit: int | None) -> dict[str, list]:
    out: dict[str, list] = {}
    for name in names:
        path = SETS[name]
        if name == "aggregate":
            items: list = [json.loads(line) for line in path.read_text().splitlines() if line]
        else:
            items = load_questions(path)
        out[name] = items[:limit] if limit else items
    return out


def index_footprint(db_path: str) -> dict:
    con = sqlite3.connect(db_path)
    try:
        chunks, vec_bytes = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(embedding)), 0) FROM chunks"
        ).fetchone()
        pages = con.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        return {"chunks": chunks, "vector_bytes": vec_bytes, "pages_rows": pages}
    finally:
        con.close()


app = typer.Typer(add_completion=False, help=__doc__)


@app.command()
def run(
    arms: Annotated[str, typer.Option(help="Comma-separated: " + ",".join(ARMS))] = ",".join(ARMS),
    sets: Annotated[str, typer.Option(help="Comma-separated: " + ",".join(SETS))] = ",".join(SETS),
    k: int = 5,
    judge_answers: Annotated[
        bool, typer.Option("--judge/--no-judge", help="LLM judge for semantic and exact sets")
    ] = True,
    judge_model: Annotated[str | None, typer.Option(help="Judge model (default: chat)")] = None,
    no_llm: Annotated[bool, typer.Option("--no-llm", help="Retrieval-only, offline")] = False,
    limit: Annotated[int | None, typer.Option(help="First N questions of each set")] = None,
    corpus: Path = ROOT / "data" / "fastapi-docs",
    db: Annotated[Path | None, typer.Option(help="Index file (default: pocketrag.db)")] = None,
    embedder: Annotated[str | None, typer.Option(help="'ollama' or 'hash'")] = None,
    out: Path = Path("results/rag-vs-sql"),
) -> None:
    """Run the experiment and write a Markdown table and per-question JSON to --out."""
    s = Settings()
    db_path = str(db or s.db_path)
    store = VectorStore(db_path)
    emb = build_embedder(embedder or s.embedder, s)
    store.check_embedder(emb.name)
    if store.count() == 0:
        raise typer.BadParameter(f"{db_path} is empty. Run: pocketrag ingest {corpus}")
    start = time.perf_counter()
    build_facts(store.db, corpus)
    facts_ms = (time.perf_counter() - start) * 1000
    retriever = Retriever(store, emb)
    chosen = load_sets([x.strip() for x in sets.split(",") if x.strip()], limit)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    foot = index_footprint(db_path) | {"facts_build_ms": round(facts_ms, 1)}

    if no_llm:
        table = retrieval_only(retriever, chosen, k)
        md = f"### Retrieval only ({emb.name}, k={k})\n\n{table}\n"
        typer.echo(md)
        (out / f"{stamp}-retrieval.md").write_text(md)
        return

    llm = OllamaChat(s.chat_model, s.ollama_url, s.num_ctx)
    judge_llm = (
        OllamaChat(judge_model or s.chat_model, s.ollama_url, s.num_ctx) if judge_answers else None
    )
    rag_arms = {
        m: RagArm(retriever, llm, Mode(m if m != "vector" else "dense"), k)
        for m in ("vector", "keyword", "hybrid")
    }
    sql_arm = SqlArm(db_path, llm)
    built = {**rag_arms, "sql": sql_arm, "router": RouterArm(llm, sql_arm, rag_arms["hybrid"])}
    pages = load_pages(db_path)
    summaries, rows = [], []
    for name in [a.strip() for a in arms.split(",") if a.strip()]:
        summary, arm_rows = run_arm(name, built[name], chosen, pages, judge_llm, typer.echo)
        summaries.append(summary)
        rows += arm_rows
    table = results_table(summaries)
    md = (
        f"### RAG vs SQL ({s.chat_model}, {emb.name}, k={k}, judge: "
        f"{(judge_model or s.chat_model) if judge_answers else 'off'})\n\n{table}\n\n"
        f"Index: {foot['chunks']} chunks, {foot['vector_bytes'] / 1e6:.2f} MB of vectors; "
        f"facts table: {foot['pages_rows']} rows, built in {foot['facts_build_ms']} ms.\n"
    )
    typer.echo("\n" + md)
    (out / f"{stamp}.md").write_text(md)
    (out / f"{stamp}.json").write_text(
        json.dumps(
            {
                "chat_model": s.chat_model,
                "embedder": emb.name,
                "k": k,
                "footprint": foot,
                "summaries": [asdict(x) for x in summaries],
                "rows": rows,
            },
            indent=2,
            default=str,
        )
    )
    typer.echo(f"Wrote {out / stamp}.md and .json")


@app.command()
def facts(
    corpus: Path = ROOT / "data" / "fastapi-docs",
    db: Annotated[Path | None, typer.Option(help="Index file (default: pocketrag.db)")] = None,
) -> None:
    """Build only the facts tables, then try queries with: sqlite3 pocketrag.db"""
    con = sqlite3.connect(str(db or Settings().db_path))
    typer.echo(f"pages: {build_facts(con, corpus)} rows")


if __name__ == "__main__":
    app()

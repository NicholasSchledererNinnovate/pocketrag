"""Command line interface: pocketrag ingest | search | ask | chat | eval."""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table

from .config import Settings
from .embeddings import Embedder, build_embedder
from .evaluate import (
    check_gate,
    eval_answers,
    eval_retrieval,
    load_questions,
    retrieval_table,
    save,
)
from .ingest import ingest as run_ingest
from .llm import OllamaChat
from .pipeline import RAG
from .retrieval import Mode, Retriever
from .store import VectorStore

DEFAULT_EMBEDDER = Settings().embedder

app = typer.Typer(add_completion=False, help="Local RAG over your own documents.")
console = Console()

EmbedOpt = Annotated[
    str, typer.Option("--embedder", help="'ollama' (real model) or 'hash' (offline, for demos/CI)")
]
DbOpt = Annotated[Path | None, typer.Option("--db", help="Index file (default: pocketrag.db)")]
ModeOpt = Annotated[Mode, typer.Option("--mode", help="Retrieval mode")]


def _embedder(kind: str, s: Settings) -> Embedder:
    return build_embedder(kind, s)


def _parts(db: Path | None, embedder: str) -> tuple[Settings, VectorStore, Retriever]:
    s = Settings()
    store = VectorStore(db or s.db_path)
    emb = _embedder(embedder, s)
    store.check_embedder(emb.name)
    return s, store, Retriever(store, emb)


@app.command()
def ingest(
    path: Annotated[Path, typer.Argument(exists=True, help="File or folder to index")],
    db: DbOpt = None,
    embedder: EmbedOpt = DEFAULT_EMBEDDER,
) -> None:
    """Chunk, embed and index documents. Re-running only re-embeds changed files."""
    s = Settings()
    store = VectorStore(db or s.db_path)
    start = time.perf_counter()
    report = run_ingest(path, store, _embedder(embedder, s), s.chunk_words, s.chunk_overlap)
    console.print(
        f"[green]Indexed[/] {report.added} files ({report.chunks} chunks), "
        f"{report.unchanged} unchanged, {report.removed} removed. "
        f"Total chunks: {store.count()}. {time.perf_counter() - start:.1f}s"
    )


@app.command()
def search(
    query: str,
    k: int = 5,
    mode: ModeOpt = Mode.hybrid,
    db: DbOpt = None,
    embedder: EmbedOpt = DEFAULT_EMBEDDER,
) -> None:
    """Show the chunks retrieval returns, without calling the LLM."""
    _, _, retriever = _parts(db, embedder)
    table = Table("#", "score", "source", "section", "text")
    for i, hit in enumerate(retriever.search(query, k=k, mode=mode), start=1):
        c = hit.chunk
        table.add_row(str(i), f"{hit.score:.3f}", c.source, c.heading, c.text[:120] + "…")
    console.print(table)


def _answer(rag: RAG, question: str) -> None:
    hits = rag.retrieve(question)
    text = ""
    for piece in rag.stream(question, hits):
        text += piece
        console.print(piece, end="", highlight=False)
    console.print("\n")
    for i, hit in enumerate(hits, start=1):
        marker = "*" if f"[{i}]" in text else " "
        console.print(f"[dim]{marker}[{i}] {hit.chunk.source} › {hit.chunk.heading}[/]")  # noqa: RUF001


@app.command()
def ask(
    question: str,
    k: int = 5,
    mode: ModeOpt = Mode.hybrid,
    db: DbOpt = None,
    embedder: EmbedOpt = DEFAULT_EMBEDDER,
) -> None:
    """Answer one question with citations. Cited sources are marked with *."""
    s, _, retriever = _parts(db, embedder)
    _answer(RAG(retriever, OllamaChat(s.chat_model, s.ollama_url, s.num_ctx), k, mode), question)


@app.command()
def chat(
    k: int = 5, mode: ModeOpt = Mode.hybrid, db: DbOpt = None, embedder: EmbedOpt = DEFAULT_EMBEDDER
):
    """Interactive question loop. Empty line or Ctrl-D to quit."""
    s, _, retriever = _parts(db, embedder)
    rag = RAG(retriever, OllamaChat(s.chat_model, s.ollama_url, s.num_ctx), k, mode)
    console.print(Markdown(f"**pocketrag** · `{s.chat_model}` + `{s.embed_model}` · {mode.value}"))
    while True:
        try:
            q = console.input("[bold cyan]? [/]").strip()
        except EOFError:
            break
        if not q:
            break
        _answer(rag, q)


@app.command("eval")
def evaluate(
    questions: Annotated[Path, typer.Option(help="JSONL eval set")] = Path("eval/questions.jsonl"),
    k: int = 5,
    answers: Annotated[bool, typer.Option(help="Also run the LLM and grade answers")] = False,
    judge_model: Annotated[
        str | None, typer.Option(help="Judge model (default: chat model)")
    ] = None,
    out: Annotated[Path, typer.Option(help="Where to write results")] = Path("results"),
    db: DbOpt = None,
    embedder: EmbedOpt = DEFAULT_EMBEDDER,
    gate: Annotated[
        Path | None, typer.Option(help="Fail if scores drop below this file's floors")
    ] = None,
) -> None:
    """Compare keyword, dense and hybrid retrieval; optionally grade generated answers."""
    s, _, retriever = _parts(db, embedder)
    qs = load_questions(questions)
    scores, details = [], {}
    for mode in Mode:
        result, rows = eval_retrieval(retriever, qs, mode, k)
        scores.append(result)
        details[mode.value] = rows
    table = retrieval_table(scores)
    console.print(Markdown(f"### Retrieval ({retriever.embedder.name}, k={k})\n\n{table}"))
    payload = {
        "embedder": retriever.embedder.name,
        "k": k,
        "retrieval": [asdict(r) for r in scores],
        "per_question": details,
    }
    if answers:
        llm = OllamaChat(s.chat_model, s.ollama_url, s.num_ctx)
        if not judge_model or judge_model == s.chat_model:
            console.print(
                "[yellow]The judge is the model being graded, so its scores lean generous. "
                "Pass --judge-model with a stronger model for a fairer grade.[/]"
            )
        judge_llm = OllamaChat(judge_model, s.ollama_url, s.num_ctx) if judge_model else llm
        report = eval_answers(RAG(retriever, llm, k, Mode.hybrid), qs, judge_llm)
        payload["answers"] = {
            "chat_model": s.chat_model,
            "judge_model": judge_model or s.chat_model,
            **report,
        }
        console.print_json(json.dumps(report["summary"]))
    tag = retriever.embedder.name.replace(":", "_").replace("/", "_")
    save(out / f"eval_{tag}.json", payload)
    (out / f"retrieval_{tag}.md").write_text(table + "\n")
    console.print(f"[dim]Saved to {out}/[/]")
    if gate:
        failures = check_gate(scores, json.loads(gate.read_text()))
        if failures:
            for line in failures:
                console.print(f"[red]Gate failed:[/] {line}")
            raise typer.Exit(1)
        console.print(f"[green]Gate passed[/] ({gate})")


@app.command()
def loadtest(
    target: Annotated[str, typer.Option(help="'ollama' (model server) or 'api' (full stack)")] = (
        "ollama"
    ),
    url: Annotated[str | None, typer.Option(help="Base URL (default: Ollama URL or :8000)")] = None,
    levels: Annotated[str, typer.Option(help="Comma-separated concurrent users")] = "1,2,4,8",
    requests: Annotated[int, typer.Option(help="Requests per level")] = 16,
    max_tokens: int = 128,
    out: Annotated[Path, typer.Option(help="Where to write results")] = Path("results"),
    label: Annotated[str, typer.Option(help="Tag for the results file")] = "run",
) -> None:
    """Simulate N users hitting one model at once; report latency and throughput."""
    import asyncio

    from .loadtest import results_table, run_level, to_json

    s = Settings()
    base = url or (s.ollama_url if target == "ollama" else "http://127.0.0.1:8000")
    results = []
    for n in [int(x) for x in levels.split(",")]:
        console.print(f"[dim]{n} concurrent users x {requests} requests…[/]")
        results.append(
            asyncio.run(run_level(base, target, n, max(requests, n), s.chat_model, max_tokens))
        )
    table = results_table(results)
    console.print(Markdown(f"### Load test: {target} · {s.chat_model}\n\n{table}"))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"loadtest_{target}_{label}.md").write_text(table + "\n")
    (out / f"loadtest_{target}_{label}.json").write_text(to_json(results))
    console.print(f"[dim]Saved to {out}/[/]")


@app.command()
def serve(
    host: Annotated[
        str, typer.Option(help="Bind address. Keep 127.0.0.1 unless behind a proxy")
    ] = "127.0.0.1",
    port: int = 8000,
) -> None:
    """Run the HTTP API (needs the 'server' extra)."""
    import logging

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(message)s")  # JSON access log lines
    uvicorn.run("pocketrag.server:create_app", factory=True, host=host, port=port, access_log=False)


if __name__ == "__main__":
    app()

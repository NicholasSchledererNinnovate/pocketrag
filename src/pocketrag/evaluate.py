"""Evaluation harness.

Retrieval metrics (no LLM needed, cheap enough to run on every change):
  hit@k     did any gold document appear in the top k?
  recall@k  share of gold documents found in the top k
  MRR       1 / rank of the first gold document (rewards ranking it high)
  nDCG@k    graded ranking quality with a log discount for lower positions
Measured at document level: chunks are de-duplicated to their source file in rank order.

Answer metrics (needs the chat model, slower):
  abstention      on unanswerable questions, did it say "I don't know"?
  citation rate   on answerable questions, did it cite at least one passage?
  cited gold      did a cited passage come from a gold document?
  faithfulness    LLM-as-judge: is every claim supported by the retrieved context?
  correctness     LLM-as-judge: does it agree with the reference answer?
"""

from __future__ import annotations

import json
import math
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .pipeline import NO_ANSWER, RAG, ChatModel, format_context
from .retrieval import Mode, Retriever


@dataclass
class Question:
    id: str
    question: str
    gold_sources: list[str]
    reference_answer: str | None

    @property
    def answerable(self) -> bool:
        return bool(self.gold_sources)


def load_questions(path: Path) -> list[Question]:
    with path.open() as f:
        return [Question(**json.loads(line)) for line in f if line.strip()]


# -- retrieval metrics -------------------------------------------------------------------
def dedupe(sources: list[str]) -> list[str]:
    seen: set[str] = set()
    return [s for s in sources if not (s in seen or seen.add(s))]


def hit_at_k(ranked: list[str], gold: set[str], k: int) -> float:
    return float(any(s in gold for s in ranked[:k]))


def recall_at_k(ranked: list[str], gold: set[str], k: int) -> float:
    return len(gold & set(ranked[:k])) / len(gold)


def mrr(ranked: list[str], gold: set[str]) -> float:
    return next((1.0 / i for i, s in enumerate(ranked, start=1) if s in gold), 0.0)


def ndcg_at_k(ranked: list[str], gold: set[str], k: int) -> float:
    dcg = sum(1.0 / math.log2(i + 1) for i, s in enumerate(ranked[:k], start=1) if s in gold)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(gold), k) + 1))
    return dcg / ideal


@dataclass
class RetrievalScores:
    mode: str
    k: int
    n: int
    hit: float
    recall: float
    mrr: float
    ndcg: float
    p50_ms: float


def eval_retrieval(
    retriever: Retriever, questions: list[Question], mode: Mode, k: int = 5
) -> tuple[RetrievalScores, list[dict]]:
    rows, latencies = [], []
    answerable = [q for q in questions if q.answerable]
    for q in answerable:
        start = time.perf_counter()
        # Pull extra chunks so k distinct documents are available after de-duplication.
        hits = retriever.search(q.question, k=k * 4, mode=mode)
        latencies.append((time.perf_counter() - start) * 1000)
        ranked = dedupe([h.chunk.source for h in hits])
        gold = set(q.gold_sources)
        rows.append(
            {
                "id": q.id,
                "hit": hit_at_k(ranked, gold, k),
                "recall": recall_at_k(ranked, gold, k),
                "mrr": mrr(ranked, gold),
                "ndcg": ndcg_at_k(ranked, gold, k),
                "top": ranked[:k],
                "gold": q.gold_sources,
            }
        )

    def mean(key: str) -> float:
        return statistics.fmean(r[key] for r in rows) if rows else 0.0

    scores = RetrievalScores(
        mode.value,
        k,
        len(rows),
        mean("hit"),
        mean("recall"),
        mean("mrr"),
        mean("ndcg"),
        statistics.median(latencies) if latencies else 0.0,
    )
    return scores, rows


# -- answer metrics ----------------------------------------------------------------------
JUDGE_PROMPT = """You are grading an answer produced by a retrieval-augmented assistant.

Context passages:
{context}

Question: {question}
Reference answer: {reference}
Assistant answer: {answer}

Return JSON with two integer fields:
"faithful": 1 if every factual claim in the assistant answer is supported by the
  context passages, else 0.
"correct": 1 if the assistant answer agrees with the reference answer on the key point, else 0.
Return only the JSON object."""


def judge(llm: ChatModel, question: Question, answer: str, context: str) -> dict:
    prompt = JUDGE_PROMPT.format(
        context=context,
        question=question.question,
        reference=question.reference_answer,
        answer=answer,
    )
    raw = llm.complete([{"role": "user", "content": prompt}], fmt="json")
    try:
        data = json.loads(raw)
        return {"faithful": int(data.get("faithful", 0)), "correct": int(data.get("correct", 0))}
    except (json.JSONDecodeError, TypeError, ValueError):
        return {"faithful": 0, "correct": 0, "judge_error": raw[:200]}


def is_abstention(text: str) -> bool:
    return NO_ANSWER.lower().rstrip(".") in text.lower()


def eval_answers(rag: RAG, questions: list[Question], judge_llm: ChatModel | None) -> dict:
    rows = []
    for q in questions:
        start = time.perf_counter()
        ans = rag.ask(q.question)
        row = {
            "id": q.id,
            "answerable": q.answerable,
            "seconds": round(time.perf_counter() - start, 2),
            "abstained": is_abstention(ans.text),
            "cited": bool(ans.citations),
            "cited_gold": bool(set(ans.cited_sources) & set(q.gold_sources)),
            "answer": ans.text,
        }
        if judge_llm and q.answerable and not row["abstained"]:
            row.update(judge(judge_llm, q, ans.text, format_context(ans.hits)))
        rows.append(row)

    ans_rows = [r for r in rows if r["answerable"]]
    unans_rows = [r for r in rows if not r["answerable"]]

    def rate(rs: list[dict], key: str) -> float | None:
        vals = [r[key] for r in rs if key in r]
        return round(statistics.fmean(vals), 3) if vals else None

    summary = {
        "answerable": len(ans_rows),
        "unanswerable": len(unans_rows),
        "abstention_on_unanswerable": rate(unans_rows, "abstained"),
        "false_abstention_on_answerable": rate(ans_rows, "abstained"),
        "citation_rate": rate(ans_rows, "cited"),
        "cited_gold_rate": rate(ans_rows, "cited_gold"),
        "faithfulness": rate(ans_rows, "faithful"),
        "correctness": rate(ans_rows, "correct"),
        "median_seconds": statistics.median(r["seconds"] for r in rows) if rows else None,
    }
    return {"summary": summary, "rows": rows}


def retrieval_table(results: list[RetrievalScores]) -> str:
    lines = [
        "| mode | hit@k | recall@k | MRR | nDCG@k | p50 latency |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.mode} | {r.hit:.3f} | {r.recall:.3f} | {r.mrr:.3f} | {r.ndcg:.3f} "
            f"| {r.p50_ms:.1f} ms |"
        )
    return "\n".join(lines)


def save(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=asdict))


def check_gate(results: list[RetrievalScores], gate: dict) -> list[str]:
    """Compare scores with the floors in a gate file; return one line per failure.

    The gate maps a retrieval mode to its minimum metrics, for example
    ``{"min": {"hybrid": {"mrr": 0.75, "ndcg": 0.78}}}``. An empty list means it passed.
    """
    by_mode = {r.mode: r for r in results}
    failures = []
    for mode, floors in gate.get("min", {}).items():
        scores = by_mode.get(mode)
        if scores is None:
            failures.append(f"{mode}: no results for this mode")
            continue
        for metric, floor in floors.items():
            value = getattr(scores, metric, None)
            if value is None:
                failures.append(f"{mode}: unknown metric {metric!r}")
            elif value < floor:
                failures.append(f"{mode} {metric} {value:.3f} is below the floor {floor:.3f}")
    return failures

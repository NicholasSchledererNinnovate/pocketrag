# 001: Offline retrieval baseline

- **Date:** 2026-12-14
- **Hardware:** CI container (no GPU)
- **Models:** none: `--embedder hash` (feature-hashed bag of words, 512 dims)

## Question
How far does keyword search get on this eval set before any neural model is involved?

## Setup
```bash
pocketrag ingest data/fastapi-docs --embedder hash --db hash.db
pocketrag eval --embedder hash --db hash.db
```

## Results (k=5, 34 answerable questions)

| mode | hit@5 | recall@5 | MRR | nDCG@5 |
|---|---|---|---|---|
| keyword (BM25) | 0.941 | 0.926 | 0.783 | 0.810 |
| dense (hash) | 0.706 | 0.706 | 0.583 | 0.593 |
| hybrid | 0.941 | 0.941 | 0.782 | 0.815 |

## What I learned
BM25 is a strong baseline on API documentation, because users tend to type the exact names.
It still fails on paraphrases: "my React app is blocked calling my API" returns
`debugging.md`, not `cors.md`. Fusion didn't hurt keyword results even with a weak dense
model, which is the property that makes hybrid a safe default.

## Next
002: the same eval with `nomic-embed-text`. Hypothesis: dense beats keyword on paraphrased
questions, and hybrid beats both on MRR.

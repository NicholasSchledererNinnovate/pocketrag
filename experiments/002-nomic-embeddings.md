# 002: Real embeddings (nomic-embed-text)

- **Date:** 2026-12-16
- **Hardware:** Apple M1, 16 GB (the lab server)
- **Models:** `nomic-embed-text` through Ollama

## Question
Does a real embedding model fix the paraphrase misses from 001, and does hybrid beat both?

## Setup
```bash
pocketrag ingest data/fastapi-docs --db nomic.db
pocketrag eval --db nomic.db
```

## Results (k=5, 34 answerable questions)

| mode | hit@5 | recall@5 | MRR | nDCG@5 | p50 latency |
|---|---|---|---|---|---|
| keyword (BM25) | 0.941 | 0.926 | 0.783 | 0.810 | 1 ms |
| vector | 1.000 | 1.000 | 0.860 | 0.896 | 26 ms |
| hybrid (RRF) | 1.000 | 1.000 | 0.855 | 0.893 | 29 ms |

## What I learned
The hypothesis was half right. Real embeddings close every paraphrase miss: "my React app is
blocked" now finds `cors.md`. But hybrid does not beat vector search here; it ties on hit and
recall and trails by 0.005 MRR. On a small corpus of prose docs the keyword list adds little
that the embedder hasn't already found. Hybrid should earn its place on corpora full of exact
identifiers, which is worth testing with a second corpus.

## Next
- A cross-encoder reranker on top of hybrid: does it lift MRR, and at what latency?
- A second, identifier-heavy corpus to test where keyword search rescues exact names.
- Bootstrap confidence intervals: on 34 questions, a 0.005 MRR gap is noise.

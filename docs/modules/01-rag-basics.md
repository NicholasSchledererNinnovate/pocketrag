# Module 1: How RAG works

**Goal:** understand every stage between a question and a cited answer, and see each one.

## The pipeline

1. **Load** files (`loaders.py`): Markdown, text and PDF.
2. **Chunk** (`chunking.py`): split on headings, pack paragraphs to ~220 words, overlap 40.
   Each chunk carries its heading path, e.g. `Request Files > UploadFile`.
3. **Embed** (`embeddings.py`): each chunk becomes a vector; similar meaning, nearby vectors.
4. **Index** (`store.py`): vectors and an FTS5 keyword index in one SQLite file.
5. **Retrieve** (`retrieval.py`): BM25 keyword search, vector search, or both fused (RRF).
6. **Generate** (`pipeline.py`): the top passages go into a numbered prompt; the model must
   cite them or say "I don't know".

## Do it

```bash
source .venv/bin/activate
pocketrag ingest data/fastapi-docs
pocketrag search "UploadFile vs bytes" --mode keyword
pocketrag search "my react app is blocked calling my api" --mode keyword
pocketrag search "my react app is blocked calling my api" --mode dense
pocketrag ask "How do I return a 404 with a custom message?"
pocketrag chat
```

## What to notice

- Keyword search nails exact names (`UploadFile`) but misses paraphrases: nothing in the
  CORS page says "react" or "blocked".
- Dense search finds the CORS page by meaning, but can rank an exact-name match lower.
- Hybrid gets both. That is why most production RAG in 2026 is hybrid.

## Exercises

1. Open `pocketrag.db` with `sqlite3` and run `SELECT heading, substr(text,1,80) FROM chunks LIMIT 5;`.
2. Ask something the docs don't cover ("How do I deploy to AWS Lambda?"). Does it abstain?
3. Index your own notes: `pocketrag ingest ~/notes --db notes.db`.

## Interview talking points

- Why chunk at all? Embeddings blur long text, and the prompt has a budget.
- Why RRF? BM25 scores are unbounded and cosine is -1..1; ranks need no calibration.
- Why prepend the heading path? A chunk saying "use it like this" needs to say what "it" is.

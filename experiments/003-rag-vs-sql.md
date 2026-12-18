# 003: Is RAG overcomplicated? Vector embeddings vs SQL on the same docs

- **Date:** 2026-12-15 (designed); results pending a run on the Mac
- **Hardware:** MacBook Pro M1, 16 GB (fill in)
- **Models:** chat `qwen3:4b-instruct-2507-q4_K_M`, embeddings `nomic-embed-text`
- **Commit:** `git rev-parse --short HEAD`

## Question
For which kinds of questions do you actually need vector embeddings? When is a SQL query
(full-text search, or a query over a few structured columns) as good, or better?

## The arms
All arms use the same chat model, the same 40 FastAPI docs pages and the same SQLite file.

| arm | what happens | needs an embedding model? | LLM calls |
|---|---|---|---|
| `vector` | embed the question, top-5 chunks by cosine, answer with citations | yes | 1 |
| `keyword` | one SQL full-text query (SQLite FTS5, BM25), top-5 chunks, answer | no | 1 |
| `hybrid` | vector + keyword fused with RRF (the lab's default) | yes | 1 |
| `sql` | the model writes one read-only SELECT over the chunks and a `pages` facts table, we run it, the model answers from the rows | no | 2 (3 on a retry) |
| `router` | the model picks `sql` or `rag` for each question, then runs `sql` or `hybrid` | yes | 3 |

The `pages` table (`src/pocketrag/facts.py`) is built at ingest time from the Markdown, with
no model: title, word count, number of sections, code examples, tip, note and warning boxes.
It takes about 10 ms for 40 pages. The model only ever gets a read-only connection, only one
SELECT, at most 30 rows, and no vector columns.

## The question sets
Each set is built to favour a different approach, so the result says *when* to use which.

| set | n | example | built to favour | scored by |
|---|---|---|---|---|
| semantic (`eval/questions.jsonl`) | 38 (34 answerable + 4 unanswerable) | "My React app on localhost:3000 gets blocked when it calls my API. How do I allow it?" (never says CORS) | vectors | LLM judge vs reference; right page retrieved; abstention |
| exact term (`eval/rag_vs_sql/exact.jsonl`) | 10 | "What does `allow_credentials` control in CORSMiddleware?" | keyword SQL | LLM judge vs reference; right page retrieved |
| aggregate (`eval/rag_vs_sql/aggregate.jsonl`) | 15 | "How many pages contain at least one warning box?" (12) | SQL | exact match against ground truth computed from the files, no judge |

Aggregate answers are scored without an LLM: counts must match (within a tolerance for the
average), and page lists are scored by F1 over the pages the answer names. Each question
stores the one-line SELECT that produces its answer, and the tests check those against the
raw files, so the ground truth can't drift from the corpus.

## Hypothesis
1. **Aggregate:** every top-k RAG arm scores close to 0. No single chunk says "12 pages have
   warnings", so retrieval can't fetch the answer, and the model guesses from 5 chunks. `sql`
   scores high.
2. **Exact term:** `keyword` matches or beats `vector`. When the user types the identifier,
   BM25 is exact and embeddings add nothing. (The offline run below already shows 1.00 vs 0.60
   hit@5 with a toy embedder; the real question is whether nomic closes the gap.)
3. **Semantic paraphrases:** `vector` and `hybrid` beat `keyword` and `sql`, because the
   question shares few words with the answer. This is where embeddings earn their keep.
4. **Router:** gets most of both worlds, for one extra LLM call per question.

If (3) fails too, that is a finding as well: on API docs, SQL full-text search alone may be
enough.

## Setup
```bash
./lab setup                       # once
./lab ragsql --limit 3            # 5-minute smoke run: 3 questions per set
./lab ragsql                      # full run, about 1.5 h on an M1 (315 answers + judge)
./lab ragsql --arms keyword,sql --no-judge   # cheaper partial runs
```
Results land in `results/rag-vs-sql/<timestamp>.md` (the table) and `.json` (every answer,
SQL query, route and score). Offline, with no model at all:
```bash
pocketrag ingest data/fastapi-docs --embedder hash --db hash.db
python -m pocketrag.ragsql run --no-llm --embedder hash --db hash.db
```

## Results

> **Status: not run yet with real models.** The design, question sets and harness are in
> place and tested; the full run (`./lab ragsql`, about 1.5 h) still has to happen on the Mac.
> Only the offline retrieval check below has numbers.

### Offline retrieval check (hash embedder, not a real model; CI container)
| retriever | semantic: hit@5 | exact: hit@5 |
|---|---|---|
| vector (hash) | 0.71 | 0.60 |
| keyword (SQL FTS5) | 0.94 | 1.00 |
| hybrid | 0.94 | 0.90 |

The hash embedder is a bag-of-words stand-in, so this only shows the harness works and that
keyword search is a strong floor. The real numbers come from the run below.

### Full run (paste `results/rag-vs-sql/<timestamp>.md` here)

## What I learned
## Threats to validity
- 40 pages is small. Long-tail paraphrases and multi-hop questions would stress the arms more.
- The `pages` table is hand-designed for this corpus. That is the honest cost of the SQL
  approach: someone has to decide the columns. The schema prompt also gives the model two
  query recipes, so the `sql` arm is "text-to-SQL with good docs", not zero-shot.
- One judge model, the same as the chat model. Spot-check 10 judged answers by hand.
- Aggregate questions favour SQL by design. Read the table per set, not as one score.

## Next
- Re-run with `nomic-embed-text` swapped for a stronger embedder and see if semantic changes.
- Add a reranker arm. Add "long context" (whole page in the prompt) as a no-retrieval arm.

## LinkedIn post outline
1. Hook: "I asked the same 63 questions five ways. For a third of them, vector search
   scored ___ and a one-line SQL query scored ___."
2. The setup in one image: the results table, coloured by question type.
3. Finding 1: questions *about the collection* (count, rank, list) are a database problem,
   not a retrieval problem.
4. Finding 2: when users type exact names, plain full-text search is as good as embeddings
   (___ vs ___).
5. Finding 3: paraphrased "how do I" questions are where embeddings earn their keep
   (___ vs ___).
6. Takeaway: route, don't default. A cheap router got ___ of the best of both, for one extra
   call.
7. Link to the repo and the experiment file. Everything runs locally on a 16 GB MacBook.

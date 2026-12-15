# pocketrag: a follow-along AI engineering lab

[![ci](https://github.com/OWNER/pocketrag/actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

**Build, measure, ship and operate a local RAG system on a 16 GB laptop, one module at a time.**

pocketrag is a fully local retrieval-augmented generation system: hybrid search (BM25 +
embeddings, fused with Reciprocal Rank Fusion), answers with numbered citations, and an
"I don't know" when the documents don't cover the question. Around it is a lab: numbered
tutorial modules, an evaluation harness, a load tester, Docker deployment and a guide to
running it on a remote machine. Every module ends with exercises and results you log in
[`experiments/`](experiments/).

No cloud APIs and no API keys: [Ollama](https://ollama.com) for the models and one SQLite
file for the index.

## Start here

```bash
git clone https://github.com/OWNER/pocketrag && cd pocketrag
./lab doctor        # check what's installed
./lab setup         # venv, install, pull models
./lab up            # index the sample docs, start the API and web UI
open http://127.0.0.1:8000/   # ask a question, watch every phase light up
```

No models yet? `./lab demo` runs the web UI against a stand-in model server.

`./lab help` lists every command: `eval`, `load`, `up docker`, `remote`, and more.

## Modules

| # | Module | You learn | You ship |
|---|---|---|---|
| 0 | [Setup](docs/modules/00-setup.md) | local models, memory budgets | a working stack |
| 1 | [How RAG works](docs/modules/01-rag-basics.md) | chunking, embeddings, BM25, hybrid fusion | cited answers over your docs |
| 2 | [Measuring quality](docs/modules/02-evaluation.md) | recall, MRR, nDCG, LLM-as-judge | an eval you rerun on every change |
| 3 | [Serving an API](docs/modules/03-serving-api.md) | health vs readiness, SSE streaming, phase tracing | a FastAPI service and web UI |
| 4 | [Docker](docs/modules/04-docker.md) | multi-stage images, compose, healthchecks | one-command deploys |
| 5 | [Remote server](docs/modules/05-remote-server.md) | SSH keys, Tailscale, Docker contexts, tunnels | the stack on a headless box |
| 6 | [Many users, one model](docs/modules/06-concurrency.md) | batching, KV cache, throughput vs latency | a load test with real numbers |
| 7 | [Next](docs/modules/07-next.md) | reranking, agentic RAG, observability, vLLM | planned |

```text
$ pocketrag ask "My React app on localhost:3000 is blocked when it calls my API. How do I allow it?"
Add `CORSMiddleware` to your app and include the frontend's origin in `allow_origins` [1].
Only GET is allowed cross-origin by default, so set `allow_methods` if you need more [2].

*[1] cors.md › CORS (Cross-Origin Resource Sharing) › Use `CORSMiddleware`
*[2] cors.md › CORS (Cross-Origin Resource Sharing) › Use `CORSMiddleware`
 [3] middleware.md › Middleware › Other middlewares
```
<sub>Illustrative output: wording varies by model. Starred sources were cited.</sub>

## Ways to run it

| Command | App | Model server | Best for |
|---|---|---|---|
| `./lab up` | native Python | native Ollama | development |
| `./lab up docker` | Docker | native Ollama (Metal GPU) | a Mac |
| `./lab up docker-ollama` | Docker | Ollama in Docker, models pulled automatically | Linux servers, NVIDIA GPUs |
| `./lab remote you@host up` | Docker on another machine, over SSH | that machine's Ollama | a headless server |

## Architecture

```mermaid
flowchart LR
    subgraph Ingest
      F[Markdown / text / PDF] --> C[Heading-aware chunker<br/>~220 words, 40 overlap]
      C --> E[Embed<br/>nomic-embed-text]
      C --> K[SQLite FTS5<br/>BM25 index]
      E --> V[(SQLite<br/>vectors)]
    end
    subgraph Query
      Q[Question] --> D[Dense top-30]
      Q --> B[BM25 top-30]
      D --> R[Reciprocal Rank Fusion]
      B --> R
      R --> P[Prompt with numbered passages]
      P --> L[qwen3 4B instruct via Ollama]
      L --> A[Answer with citations<br/>or 'I don't know']
    end
    V -.-> D
    K -.-> B
```

| Piece | Choice | Why |
|---|---|---|
| Chat model | `qwen3:4b-instruct-2507-q4_K_M` | The non-thinking instruct build of Qwen3 4B, ~2.5 GB. RAG is mostly reading, not reasoning. On Ollama 0.40.22 the hybrid `qwen3:4b` ignored `think: false` and put its reasoning in the answer (65–117 s per question); this build answered in about 12 s on the lab machine. |
| Embeddings | `nomic-embed-text` | ~0.3 GB, 8k context, strong retrieval for its size. Swappable via env var (`bge-m3`, `qwen3-embedding:0.6b`). |
| Keyword search | SQLite FTS5 (BM25, Porter stemming) | Exact terms such as `UploadFile` or `Last-Event-ID` are where embeddings are weakest. Built into Python's `sqlite3`. |
| Fusion | Reciprocal Rank Fusion (c=60) | Uses ranks only, so BM25 and cosine scores need no calibration. |
| Vector store | numpy brute-force over vectors stored in SQLite | Exact search over 100k chunks is a few ms. One file to inspect or delete. The `VectorStore` class is the seam for swapping in LanceDB/pgvector later. |
| Chunking | Split on headings, pack paragraphs, overlap, prepend heading path | Chunks never straddle two topics, and each chunk carries its context ("Request Files > UploadFile"). |
| Indexing | Content-hashed, incremental | Re-running `ingest` only re-embeds changed files and drops deleted ones. Refuses to mix vectors from two embedding models. |

## CLI and API reference

```bash
pocketrag ingest PATH [--db FILE] [--embedder ollama|hash]
pocketrag search "query" [--mode keyword|dense|hybrid] [--k 5]
pocketrag ask "question"        # cited answer, streamed
pocketrag chat                  # interactive
pocketrag eval [--answers] [--judge-model M]
pocketrag loadtest --target ollama|api --levels 1,2,4,8
pocketrag serve                 # web UI at /, GET /health /ready /search, POST /ask /trace
```

Settings come from `POCKETRAG_*` environment variables or `.env` (see
[`.env.example`](.env.example) and [`config.py`](src/pocketrag/config.py)). No Ollama handy?
Everything except generation runs with `--embedder hash`, the offline embedder CI uses.

## Evaluation

[`eval/questions.jsonl`](eval/questions.jsonl) has 38 hand-written questions about the bundled
corpus: 34 with gold source documents and a reference answer, and 4 that the corpus cannot
answer (AWS Lambda, WebSocket auth, rate limiting, Gunicorn workers). Questions are phrased the
way a user would ask, not copied from headings, so keyword overlap is not free.

**Retrieval metrics** (document level, k=5): hit@k, recall@k, MRR, nDCG@k, median latency.

**Answer metrics** (`--answers`): abstention rate on unanswerable questions, false-abstention
rate, citation rate, whether a cited passage came from a gold document, plus LLM-as-judge
**faithfulness** (is every claim supported by the retrieved passages?) and **correctness**
(does it agree with the reference answer?). Use `--judge-model` to grade with a different,
ideally stronger, model than the one being graded: a model grading itself is biased.

### Results

Offline baseline, reproducible in CI (`--embedder hash`, a bag-of-words hashing embedder):

| mode | hit@5 | recall@5 | MRR | nDCG@5 |
|---|---|---|---|---|
| keyword (BM25) | 0.941 | 0.926 | 0.783 | 0.810 |
| dense (hash baseline) | 0.706 | 0.706 | 0.583 | 0.593 |
| hybrid | 0.941 | 0.941 | 0.782 | 0.815 |

With `nomic-embed-text` on an M-series MacBook: _run `pocketrag eval` and paste the table from
`results/retrieval_ollama_nomic-embed-text.md` here._

What to look for: BM25 already does well on API-heavy docs because users type the exact names.
Real embeddings should win on paraphrased questions ("my React app is blocked" → CORS) where
the hash baseline returns `debugging.md`. Hybrid should be at least as good as the better of
the two on every metric; if it is not, the fusion depth or chunk size is worth tuning.

## Project layout

```text
lab                  one entry point for every step (bash, macOS + Linux)
tools/fake_ollama.py stand-in model server for demos and UI work
Dockerfile           multi-stage, non-root, healthcheck
compose.yml          ingest job + API; Ollama on the host
compose.ollama.yml   overlay: Ollama + model pull in containers
docs/modules/        the tutorial
experiments/         lab notebook: one file per experiment
src/pocketrag/
  chunking.py    heading-aware chunker
  embeddings.py  Ollama embedder + offline hashing embedder
  store.py       SQLite: chunks, vectors, FTS5; incremental updates
  retrieval.py   keyword / dense / hybrid (RRF)
  llm.py         Ollama chat client (streaming)
  pipeline.py    grounded prompt, citations, abstention
  evaluate.py    retrieval + answer metrics, LLM-as-judge
  server.py      FastAPI service: health, readiness, search, ask, trace (SSE)
  trace.py       runs one question phase by phase, with timings
  static/        the web UI
  loadtest.py    concurrent-user load tester
  cli.py         ingest | search | ask | chat | eval | loadtest | serve
eval/questions.jsonl
data/fastapi-docs/   sample corpus (FastAPI tutorial, MIT, © Sebastián Ramírez)
tests/               33 tests, no network or models needed
```

## Why RAG in 2026

Long context windows did not replace retrieval: stuffing a whole corpus into every prompt is
slow and costly, and models still miss facts buried in the middle of long inputs. What changed
is *how* RAG is built. Enterprise teams have moved from embeddings-only search to hybrid
retrieval with reranking, and "agentic" RAG lets a model decide when and what to retrieve.
Agentic RAG is not a free win, though: one 2026 comparison found it used about 3.3× the input
tokens and was not better across the board, while plain reranking reliably helped. This
project builds the solid fixed pipeline first and measures it, which is the baseline any
agentic version has to beat.

## Roadmap

- [x] Hybrid retrieval, citations, abstention
- [x] Retrieval + answer evaluation
- [x] HTTP API with streaming
- [x] Web UI with a live phase trace
- [x] Docker, compose, CI image builds to GHCR
- [x] Remote deployment over SSH
- [x] Concurrency load test
- [ ] Reranking stage and its measured lift
- [ ] Agentic RAG vs fixed pipeline
- [ ] Eval regression gate in CI
- [ ] OpenTelemetry tracing, Prometheus metrics
- [ ] vLLM comparison on a GPU box

## License

MIT for the code. The sample corpus in `data/fastapi-docs/` is from the
[FastAPI](https://github.com/fastapi/fastapi) documentation, MIT licensed; see its LICENSE file.

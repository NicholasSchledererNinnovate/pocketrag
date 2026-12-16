# pocketrag

[![ci](https://github.com/NicholasSchledererNinnovate/pocketrag/actions/workflows/ci.yml/badge.svg)](https://github.com/NicholasSchledererNinnovate/pocketrag/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776ab)
![local](https://img.shields.io/badge/runs-100%25%20local-2e7d32)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

**A fully local RAG system you can watch think.** Ask a question and see each step happen
live: the search, the ranking, what fits in the context window, the tool calls, every
generated token and the passage it came from. You can also see the model's real attention
weights.

It runs on a 16 GB laptop with no cloud APIs and no keys. [Ollama](https://ollama.com) serves
the models and one SQLite file holds the index.

![The pipeline view: twelve stages from question to answer, lit up as a request moves through them, with the chat on the right](docs/images/pipeline.png)

## What it does

- **Hybrid search.** BM25 keyword search (SQLite FTS5) and embedding search run side by
  side, and Reciprocal Rank Fusion merges their results. You can switch between keyword,
  vector and hybrid and compare all three on the same question.
- **Grounded, cited answers.** Each answer cites numbered passages. When the documents
  don't cover the question, it says so instead of guessing.
- **Live pipeline diagram.** Every request streams its progress over Server-Sent Events, so
  the twelve stages light up as they run, with their real timings. Each stage opens to show
  what it did and links to the function that does it.
- **Token-level attribution.** Each generated token shows how sure the model was and which
  passage it is citing, copying from, or closest to in meaning. Hovering a source lights up
  the words that came from it.
- **Real attention.** A small open model (Qwen3 0.6B) re-reads the same prompt and answer,
  and forward hooks capture its attention. Hover any answer word to see which earlier words
  it attended to, per layer.
- **Tool use over MCP.** A real Model Context Protocol server provides a calculator, a clock,
  reminders, a calendar and your own tools. The model decides when to call them, and the tools
  stage shows each round. Ask "remind me to call Sam tomorrow at 9am" or "what's on this week?".
- **A built-in guide.** The default knowledge base is pocketrag's own guide: what the project
  is, how to use it, and a definition of every step in the pipeline. Each step has an "Ask the
  guide about this step" button, so the lab explains itself through its own RAG.
- **Many users, one model.** A first-come, first-served queue sits in front of the model.
  Several people can chat at once, each with their own memory, and a load tester measures
  throughput against latency.
- **An evaluation harness.** It measures hit@k, recall@k, MRR and nDCG for retrieval. For
  answers it measures abstention and citation rates, with an LLM judge grading faithfulness
  and correctness.

| Sources ranked by use, with the words each one supplied | Attention for one word of the answer |
|---|---|
| ![Context panel: passages ranked by how much the answer used them, with the answer text underlined where it copies a passage](docs/images/sources.png) | ![Attention panel: the word "origins" is selected and the prompt is shaded by how much attention each earlier word received](docs/images/attention.png) |

| Keyword vs vector vs hybrid on one question | A tool round, step by step |
|---|---|
| ![Three result lists side by side for the same question](docs/images/search-compare.png) | ![The tools stage: the model asks for the calculator and the clock, the app runs them, and the answer uses the results](docs/images/tools.png) |

## Install

```bash
git clone https://github.com/NicholasSchledererNinnovate/pocketrag && cd pocketrag
./install.sh
```

The installer first checks the machine: memory, GPU (Apple Silicon or NVIDIA), free disk,
Python, Docker and Ollama. From that it recommends how to run the app and which model fits,
then shows the plan and its memory budget before it changes anything. You can install it
on this computer, or on another one over SSH, such as a home server. Run
`./install.sh --dry-run` to see the plan with no changes made. [INSTALL.md](INSTALL.md) has
every option and explains what each step does.

```text
The plan
  Runs on      this machine (macOS, 16 GB)
  Mode         docker
  Chat model   qwen3:4b-instruct-2507-q4_K_M
  Embeddings   nomic-embed-text
  Attention    on (Qwen3 0.6B, CPU)
  Memory       about 6.3 GB while answering, of 16 GB
```

Then open http://127.0.0.1:8000/ and try a starter question such as *"Explain the fusion
step"*. Switch the knowledge base to the bundled FastAPI docs to try *"My React app on
localhost:3000 is blocked when it calls my API. How do I allow it?"*

If you don't have any models yet, `./lab demo` runs the web UI against a stand-in model
server.

## Architecture

```mermaid
flowchart LR
    subgraph Index["Indexing (once per change)"]
      F[Markdown / text / PDF] --> C[Heading-aware chunker]
      C --> E[Embed · nomic-embed-text]
      C --> K[(SQLite FTS5 · BM25)]
      E --> V[(SQLite · vectors)]
    end
    subgraph Ask["Each question"]
      Q[Question + chat memory] --> D[Vector top-30]
      Q --> B[Keyword top-30]
      D --> R[Reciprocal Rank Fusion]
      B --> R
      R --> W[Fit the context window]
      W --> T{Tools?}
      T -- MCP --> X[calculator · clock · yours]
      X --> G
      T -- no --> G[Generate · qwen3 4B via Ollama]
      G --> A[Cited answer, streamed]
      G -.-> AT[Attention · Qwen3 0.6B re-read]
    end
    V -.-> D
    K -.-> B
```

The API is one FastAPI app built from small routers (`src/pocketrag/api/`). They share a
single `AppState`, which holds the retriever, the model, the knowledge bases, the queue and
the event bus. Every request publishes its stages to that event bus. The browser has two
views: the lab (`/`) and a plain console (`/console`). Both are written in plain HTML, CSS
and JavaScript with no build step, and both subscribe to `/events`.

| Piece | Choice | Why |
|---|---|---|
| Chat model | `qwen3:4b-instruct-2507-q4_K_M` | A ~2.5 GB non-thinking instruct build. RAG is mostly reading, so this answers in seconds where the hybrid thinking build of `qwen3:4b` took over a minute. The installer picks a smaller or larger model to fit the machine. |
| Embeddings | `nomic-embed-text` | ~0.3 GB, 8k context, and strong retrieval for its size. You can swap it with one setting. |
| Keyword search | SQLite FTS5, BM25 with Porter stemming | Exact names such as `UploadFile` are where embeddings are weakest. It is built into Python's `sqlite3`. |
| Fusion | Reciprocal Rank Fusion (c=60) | Uses ranks only, so BM25 and cosine scores never need calibrating against each other. |
| Vectors | numpy brute force over vectors stored in SQLite | Exact search over 100k chunks takes a few milliseconds, and the whole index is one file. `VectorStore` is where to plug in LanceDB or pgvector later. |
| Chunking | Split on headings, pack paragraphs, overlap | A chunk never spans two topics, and each one carries its heading path ("Request Files > UploadFile"). |
| Indexing | Content-hashed and incremental | Only changed files are re-embedded. It refuses to mix vectors from two embedding models. |
| Attention | Qwen3 0.6B on the CPU, eager attention, forward hooks | Ollama doesn't expose attention weights. A smaller model from the same family re-reads the exact prompt, and the hooks keep only the answer rows, so the memory used stays small. |
| Live updates | Server-Sent Events | One-way, auto-reconnecting and plain HTTP, which is all a progress feed needs. |

## Evaluation

[`eval/questions.jsonl`](eval/questions.jsonl) has 38 hand-written questions about the bundled
corpus: 34 that the docs answer, and 4 that they don't (to test abstention). The questions
are phrased the way a user would ask them, not copied from headings, so matching keywords
alone doesn't find the answer.

Retrieval results with `nomic-embed-text`, k=5, on an Apple M1 (`pocketrag eval`):

| mode | hit@5 | recall@5 | MRR | nDCG@5 | p50 latency |
|---|---|---|---|---|---|
| keyword (BM25) | 0.941 | 0.926 | 0.783 | 0.810 | 1 ms |
| vector | **1.000** | **1.000** | **0.860** | **0.896** | 26 ms |
| hybrid (RRF) | **1.000** | **1.000** | 0.855 | 0.893 | 29 ms |

BM25 already does well, because people type exact API names. Embeddings close the remaining
gap on paraphrased questions: "my React app is blocked" finds the CORS page. On this corpus
hybrid search matches vector search. Hybrid earns its place on corpora full of identifiers,
where the keyword side has to rescue exact names. `pocketrag eval --answers` also grades the
generated answers. Use `--judge-model` to grade with a stronger model than the one being
graded, because a model grading itself is biased.

CI runs the same evaluation offline, with a hashing embedder, so a change that hurts
retrieval shows up in the pull request.

## Development

```bash
./lab setup            # venv + editable install + models
./lab up               # index the docs, start the API with live reload
pytest -q              # 72 tests, no network or models needed
ruff check src tests && ruff format --check src tests
```

CI runs on Python 3.11 and 3.13. It checks lint and formatting (ruff with the pyflakes,
bugbear, pylint, naming and simplify rule sets), runs `shellcheck` on the shell scripts,
runs the tests and the offline eval, and builds the Docker image with a compose smoke test.
On `main` it pushes the image to GHCR.

```text
install.sh              guided install: here or over SSH, sized to the hardware
lab                     every day-to-day command (setup, up, eval, load, remote, ...)
Dockerfile              multi-stage, non-root, healthcheck; WITH_ATTENTION build arg
compose*.yml            app + ingest; overlays for in-Docker Ollama, NVIDIA and live reload
src/pocketrag/
  api/                  FastAPI routers: system, search, answers, knowledge, load, tools
    state.py            AppState: everything the routers share
  chunking.py           heading-aware chunker
  embeddings.py         Ollama embedder + offline hashing embedder
  store.py              SQLite: chunks, vectors, FTS5; incremental updates
  retrieval.py          keyword / dense / hybrid (RRF)
  context.py            context-window budget: what fits, what is cut
  pipeline.py           grounded prompt, citations, abstention
  llm.py                Ollama chat client (streaming, logprobs)
  attribution.py        which passage each part of the answer draws on
  attention.py          real attention from Qwen3 0.6B
  tools.py, mcp_*.py    MCP server, host and the model's tool loop
  planner.py            reminders and calendar tools (natural times, one JSON file)
  guide/                the starter knowledge base: the project explained, step by step
  events.py             event bus behind the live diagram
  modelqueue.py         first-come, first-served model queue
  evaluate.py           retrieval + answer metrics, LLM-as-judge
  loadtest.py           concurrent-user load test
  cli.py                ingest | search | ask | chat | eval | loadtest | serve
  static/               app.html, console.html, css/, js/ (no build step)
docs/modules/           the step-by-step tutorial behind each part
tests/                  API, retrieval, chunking, attention, tools, queue
```

## Learn it step by step

The project started as a follow-along lab. Each module builds one part and ends with
exercises:

| # | Module | You learn |
|---|---|---|
| 0 | [Setup](docs/modules/00-setup.md) | local models, memory budgets |
| 1 | [How RAG works](docs/modules/01-rag-basics.md) | chunking, embeddings, BM25, hybrid fusion |
| 2 | [Measuring quality](docs/modules/02-evaluation.md) | recall, MRR, nDCG, LLM-as-judge |
| 3 | [Serving an API](docs/modules/03-serving-api.md) | health vs readiness, SSE streaming, tracing |
| 4 | [Docker](docs/modules/04-docker.md) | multi-stage images, compose, healthchecks |
| 5 | [Remote server](docs/modules/05-remote-server.md) | SSH keys, Tailscale, tunnels |
| 6 | [Many users, one model](docs/modules/06-concurrency.md) | batching, KV cache, throughput vs latency |
| 7 | [Next](docs/modules/07-next.md) | reranking, agentic RAG, observability |

## Roadmap

- [x] Hybrid retrieval, citations, abstention, evaluation
- [x] Streaming API, live pipeline diagram, token attribution
- [x] Real attention weights
- [x] MCP tools, multi-user chat, model queue
- [x] Docker, CI, guided installer, remote install over SSH
- [ ] Reranking stage and its measured lift
- [ ] Agentic RAG compared against the fixed pipeline
- [ ] Eval regression gate in CI
- [ ] OpenTelemetry traces and Prometheus metrics

## License

The code is MIT licensed. The sample corpus in `data/fastapi-docs/` comes from the
[FastAPI](https://github.com/fastapi/fastapi) documentation (MIT, © Sebastián Ramírez).

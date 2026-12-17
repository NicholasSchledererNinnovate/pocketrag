# pocketrag

[![ci](https://github.com/NicholasSchledererNinnovate/pocketrag/actions/workflows/ci.yml/badge.svg)](https://github.com/NicholasSchledererNinnovate/pocketrag/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776ab)
![local](https://img.shields.io/badge/runs-100%25%20local-2e7d32)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

**A fully local RAG system you can watch think.** Ask a question and watch every step happen
live: the two searches, the ranking, what fits in the context window, the tool calls, each
generated token and the passage it came from. You can even see the model's real attention
weights.

It runs on a 16 GB laptop with no cloud APIs and no keys. [Ollama](https://ollama.com) serves
the models, and one SQLite file holds the whole index.

> **In one line:** a retrieval-augmented chatbot I built end to end (ingestion, hybrid search,
> grounded answers, an evaluation harness with a CI quality gate, a FastAPI service, Docker and
> an installer) and then made every step of it visible, so you can see *why* it answered.

**Results at a glance** (38-question eval set, `nomic-embed-text`, k=5, Apple M1;
[details](#evaluation)):

| | hit@5 | MRR | nDCG@5 | p50 search latency |
|---|---|---|---|---|
| keyword (BM25) | 0.941 | 0.783 | 0.810 | 1 ms |
| vector | **1.000** | **0.860** | **0.896** | 26 ms |
| hybrid (RRF) | **1.000** | 0.855 | 0.893 | 29 ms |

Answers arrive in about 12 s on the M1 with `qwen3:4b-instruct` (over a minute with the
thinking build of `qwen3:4b`). 81 tests, ruff, shellcheck and an eval regression gate run on
every pull request.

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#what-you-can-do">What you can do</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#engineering-decisions">Engineering decisions</a> ·
  <a href="#evaluation">Evaluation</a> ·
  <a href="#skills-demonstrated">Skills demonstrated</a> ·
  <a href="#learn-it-step-by-step">Learn it step by step</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

![The pipeline view: twelve stages from question to answer, lit up as a request moves through them, with the chat on the right](docs/images/pipeline.png)

## Install

```bash
git clone https://github.com/NicholasSchledererNinnovate/pocketrag && cd pocketrag
./install.sh
```

The installer starts by checking the machine: memory, GPU (Apple Silicon or NVIDIA), free
disk, Python, Docker and Ollama. It then recommends how to run the app and which model fits.
Before it changes anything, it shows you the plan and its memory budget:

```text
The plan
  Runs on      this machine (macOS, 16 GB)
  Mode         docker
  Chat model   qwen3:4b-instruct-2507-q4_K_M
  Embeddings   nomic-embed-text
  Attention    on (Qwen3 0.6B, CPU)
  Memory       about 6.3 GB while answering, of 16 GB
```

It can install on this computer, or on another one over SSH, such as a home server.
`./install.sh --dry-run` prints the plan without changing anything. [INSTALL.md](INSTALL.md)
lists every option and explains what each step does.

Then open http://127.0.0.1:8000/. The default knowledge base is pocketrag's own guide, so the
starter questions work straight away. Try *"Explain the fusion step"*. To see the bundled
FastAPI docs, switch the knowledge base and ask *"My React app on localhost:3000 is blocked
when it calls my API. How do I allow it?"*

No models yet? `./lab demo` runs the whole web UI against a stand-in model server.

## What you can do

| | How it works |
|---|---|
| **Follow one question** | The Pipeline view has twelve stages, and they light up with their real timings as a request streams through over Server-Sent Events. Each stage opens up to show what it did, explains itself, and links to the function that does the work. |
| **Compare search types** | BM25 keyword search (SQLite FTS5) and embedding search run side by side, and Reciprocal Rank Fusion merges their results. You can see the words and stems sent to the keyword index, the query vector, and how each passage's final rank adds up from both lists. The Search types tab runs keyword, vector and hybrid on the same question. |
| **Check every answer** | Answers cite numbered passages, and say so when the documents don't cover the question. Every generated token shows how sure the model was, and which passage it cites, copies from or is closest to in meaning. |
| **See real attention** | A small open model (Qwen3 0.6B) re-reads the same prompt and answer, and forward hooks capture its attention. Hover any answer word to see which parts of the prompt it looked at, coloured by part, per layer. |
| **Let the model use tools** | A real Model Context Protocol server provides a calculator, a clock, reminders, a calendar and your own tools. The model decides when to call them, and the Tools view shows every round. Ask *"remind me to call Sam tomorrow at 9am"*. |
| **Bring your own documents** | Create a collection, then drop Markdown, text or PDF files on it. Indexing is incremental and content-hashed, so only changed files are re-embedded. |
| **Share one model** | Several people can chat at once, each with their own memory, behind a first-come, first-served model queue. A load tester measures throughput against latency. |
| **Learn by doing** | Six built-in challenges, each tied to a real-world scenario (an HR policy bot, a support runbook, a legal search tool, ...), from "make it say I don't know" to "make it use two tools". Each one sets the lab up (knowledge base, search type, switches, context budget), gives hints on request, and checks the result itself from the live event stream. Add your own as a JSON file in `src/pocketrag/challenges/`. |
| **Measure quality** | An evaluation harness scores retrieval (hit@k, recall@k, MRR, nDCG) and answers (abstention, citations, an LLM judge for faithfulness). |

| How hybrid ranks a passage: vector and keyword side by side, then the fused table | Attention for one answer word, coloured by prompt part |
|---|---|
| ![Row 5 open: the embedding grid, the keyword terms with their stems and the FTS5 query, and the hybrid table adding 1/(60+rank) from each list](docs/images/hybrid.png) | ![Attention panel: the word "origins" is selected and the prompt is tinted by how much attention each part received](docs/images/attention.png) |

| Keyword vs vector vs hybrid on one question | A tool round, step by step |
|---|---|
| ![The Search types tab: three ranked lists for the same question](docs/images/search-compare.png) | ![The tools stage: the model asks for the calculator and the clock, the app runs them, and the answer uses the results](docs/images/tools.png) |

<details>
<summary>More screenshots: challenges, sources ranked by use, and the phone layout</summary>

![Challenges: six preset exercises, each with its level, what it teaches and a Start button](docs/images/challenges.png)

![Context panel: passages ranked by how much the answer used them, with lines to the words each one supplied](docs/images/sources.png)

<img src="docs/images/phone.png" alt="The lab on a phone: the sidebar becomes a top bar and the pipeline shows one card per line" width="300">

</details>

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
      T -- MCP --> X[calculator · clock · planner · yours]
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

## Engineering decisions

The three choices people ask about most:

- **SQLite instead of a vector database.** The whole index (chunks, vectors and the BM25
  keyword index) is one file that Python can already open. Exact brute-force search over
  100k vectors takes a few milliseconds, so an approximate index would add a service and
  recall loss for no speed I need at this size. Swapping in pgvector or LanceDB only means
  replacing `VectorStore`.
- **Reciprocal Rank Fusion to merge keyword and vector search.** BM25 scores and cosine
  similarities live on different scales, and weighting them needs tuning per corpus. RRF
  only uses each passage's rank, so it needs no calibration. On the eval set it beat keyword
  search alone and stayed within 0.005 MRR of vector search, which makes it a safe default.
- **A small non-thinking instruct model.** RAG is mostly reading supplied passages, not
  reasoning from scratch. `qwen3:4b-instruct-2507` answers in seconds where the hybrid
  thinking build took over a minute, and it fits in 16 GB beside the embedder.

Everything else, piece by piece:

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

CI runs the same evaluation offline, with a hashing embedder, and fails the build if hybrid
or keyword scores fall below the floors in [`eval/gate.json`](eval/gate.json). A change that
hurts retrieval can't be merged without someone noticing. Each run is written up in
[`experiments/`](experiments/).

## Development

```bash
./lab setup            # venv + editable install + models
./lab up               # index the docs, start the API and web UI
./lab test             # ruff + 81 tests, no network or models needed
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
  challenges/           preset exercises the web app sets up and checks (one JSON file each)
  events.py             event bus behind the live diagram
  modelqueue.py         first-come, first-served model queue
  evaluate.py           retrieval + answer metrics, LLM-as-judge
  loadtest.py           concurrent-user load test
  cli.py                ingest | search | ask | chat | eval | loadtest | serve
  static/               app.html, console.html, css/, js/ (no build step)
docs/modules/           the step-by-step tutorial behind each part
tests/                  API, retrieval, chunking, attention, tools, queue
```

## Skills demonstrated

| Skill | Where to look |
|---|---|
| Retrieval-augmented generation: chunking, hybrid search, fusion, grounded prompts, citations, abstention | [`chunking.py`](src/pocketrag/chunking.py), [`retrieval.py`](src/pocketrag/retrieval.py), [`pipeline.py`](src/pocketrag/pipeline.py) |
| LLM evaluation: retrieval metrics, LLM-as-judge, regression gate in CI | [`evaluate.py`](src/pocketrag/evaluate.py), [`eval/`](eval/), [`experiments/`](experiments/) |
| Agents and tool use: a hand-written Model Context Protocol server, host and tool loop | [`mcp_server.py`](src/pocketrag/mcp_server.py), [`mcp_host.py`](src/pocketrag/mcp_host.py), [`tools.py`](src/pocketrag/tools.py) |
| Explainability: token confidence and attribution, real attention weights via forward hooks | [`attribution.py`](src/pocketrag/attribution.py), [`attention.py`](src/pocketrag/attention.py) |
| API design: FastAPI routers, streaming over SSE, health vs readiness, request tracing | [`api/`](src/pocketrag/api/), [`events.py`](src/pocketrag/events.py) |
| Serving many users on one model: queueing, load testing, latency vs throughput | [`modelqueue.py`](src/pocketrag/modelqueue.py), [`loadtest.py`](src/pocketrag/loadtest.py) |
| Data storage: SQLite schema, FTS5 BM25, content-hashed incremental indexing | [`store.py`](src/pocketrag/store.py), [`ingest.py`](src/pocketrag/ingest.py) |
| Testing and CI/CD: pytest, ruff, shellcheck, Docker smoke test, image push to GHCR | [`tests/`](tests/), [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| Docker and deployment: multi-stage non-root image, compose overlays, install over SSH | [`Dockerfile`](Dockerfile), [`compose.yml`](compose.yml), [`install.sh`](install.sh) |
| Frontend without a framework: live pipeline diagram in plain HTML, CSS and JavaScript | [`static/`](src/pocketrag/static/) |
| Technical writing: an eight-module tutorial and an experiment log | [`docs/modules/`](docs/modules/), [`experiments/`](experiments/) |

## Learn it step by step

The project started as a follow-along lab. Each module builds one part and ends with
exercises. For hands-on practice inside the app, open **Challenges** in the sidebar.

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

**Done**

- Hybrid retrieval with citations, abstention and an evaluation harness
- Streaming API, the live pipeline diagram and token-level attribution
- Real attention weights from a re-reading model
- MCP tools (calculator, clock, reminders, calendar), multi-user chat and the model queue
- A built-in guide collection that explains every stage through the app's own RAG
- Docker, CI and the guided installer, including remote install over SSH
- An eval regression gate that fails CI when retrieval scores drop
- A layout that works from a phone to a wide screen

**Next**

- [ ] **Reranking.** Add a cross-encoder stage, and measure its nDCG lift against its latency.
- [ ] **Agentic RAG.** Let the model decide when and what to search, and compare it with the
  fixed pipeline on the same eval set.
- [ ] **Prompt-injection guardrails.** Test with poisoned documents, measure the attack success
  rate, and check each cited sentence against its passage.
- [ ] **Observability.** Add OpenTelemetry traces and Prometheus metrics alongside the
  built-in trace.

## License

The code is MIT licensed. The sample corpus in `data/fastapi-docs/` comes from the
[FastAPI](https://github.com/fastapi/fastapi) documentation (MIT, © Sebastián Ramírez).

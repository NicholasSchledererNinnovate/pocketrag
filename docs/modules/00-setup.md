# Module 0: Setup

**Goal:** a working local AI stack on your own machine in about 15 minutes.

## Do it

```bash
git clone https://github.com/<you>/pocketrag && cd pocketrag
./lab doctor     # what you have, what you're missing
./lab setup      # .venv, install, pull qwen3:4b-instruct-2507-q4_K_M + nomic-embed-text, create .env
./lab test       # 30+ unit tests, no models needed
```

Install [Ollama](https://ollama.com/download) first if `doctor` says it is missing. On a Mac,
the Ollama app runs the server for you.

## What you should see

`doctor` ticks for Python 3.10+, Ollama and the server. `ollama list` shows both models.
Together they need about 3 GB of memory, which leaves room on a 16 GB laptop.

## Why these models

| Role | Model | Size | Alternatives |
|---|---|---|---|
| Chat | `qwen3:4b-instruct-2507-q4_K_M` | ~2.5 GB | `gemma3:4b`, `llama3.2:3b`, `qwen3:1.7b` (8 GB machines) |
| Embeddings | `nomic-embed-text` | ~0.3 GB | `bge-m3` (multilingual), `qwen3-embedding:0.6b` |

Why the instruct build: plain `qwen3:4b` is a "thinking" model. On Ollama 0.40.22 it
ignored the request to skip thinking and wrote its reasoning into the answer, taking
65–117 s per question. The instruct build answered cleanly in about 12 s.

Change them in `.env`. If you change the embedding model, re-index into a new `--db`:
vectors from two models can't be compared, and pocketrag refuses to mix them.

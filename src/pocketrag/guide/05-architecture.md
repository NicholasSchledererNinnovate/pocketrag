# How pocketrag is built

## The parts and where they run

pocketrag has four parts. The browser runs the web page, written in plain HTML, CSS and
JavaScript. The API runs in a Docker container: a FastAPI app that does retrieval, builds
prompts, runs tools and streams answers. Ollama runs natively on the host, so on a Mac it can use
the Apple GPU (Docker on macOS can't); it serves the chat model and the embedding model. The
index is one SQLite file per collection, on a Docker volume.

## The home server setup

The lab's own copy runs on a home server, an Apple M1 Mac with 16 GB of memory. Colima provides
Docker; Ollama runs natively on its GPU. The API listens only on the server's loopback address,
and Tailscale serve publishes it to the private tailnet, so it is reachable from Nick's laptop
but not from the internet. Code changes are pushed to the server with git, and the dev setup
reloads the app automatically.

## The models

- Chat model: qwen3:4b-instruct-2507 (4-bit, about 2.5 GB), the non-thinking build of Qwen3 4B.
  RAG is mostly reading, so a small, fast instruct model is a good fit. The installer picks a
  smaller or larger model to fit the machine.
- Embedding model: nomic-embed-text (about 0.3 GB, 768 numbers per passage, 8k context).
- Attention model: Qwen3 0.6B, run with PyTorch on the CPU only to read attention weights.

## The code layout

The Python package is src/pocketrag. The api folder holds the FastAPI routers (system, search,
answers, knowledge, load, tools) and AppState, the one object they share. The pipeline modules
each do one job: chunking.py, embeddings.py, store.py, retrieval.py, context.py, pipeline.py,
llm.py, attribution.py, attention.py, tools.py, planner.py, modelqueue.py and events.py. The web
page is in static: app.html, console.html, css and js. Tests are in tests and need no models.

## How the live diagram works

Every step publishes events to an in-memory event bus: start, end, timings and details such as
the passages found or the tokens written. The browser subscribes to /events, a Server-Sent
Events stream, and lights up the boxes as events arrive. Each request has an id (rid), so
several people's questions can be told apart, and the page can replay any recent one.

## Why these choices

- Hybrid search, because keyword search catches exact names and vector search catches
  paraphrases; together they beat either alone.
- Reciprocal rank fusion, because it needs no score calibration.
- SQLite for everything, because one file is easy to inspect, back up and delete, and FTS5 is
  built in.
- Server-Sent Events, because a progress feed only needs one direction and SSE reconnects by
  itself over plain HTTP.
- No front-end build step, so the code that runs is the code you read.

## How quality is measured

The evaluation harness asks 38 hand-written questions about the FastAPI docs, 4 of which the
docs can't answer. It measures retrieval with hit@5, recall@5, MRR and nDCG@5, and answers with
abstention rate, citation rate and an LLM judge for faithfulness and correctness. With
nomic-embed-text, hybrid search finds the right document in the top 5 for every answerable
question (hit@5 1.000, MRR 0.855). Run it with "./lab eval".

## Installing and running it

./install.sh checks the machine's memory, GPU, disk and tools, suggests a mode (native, docker
or docker-ollama) and a model that fits, shows the plan, and then sets it up. It can also
install on another machine over SSH. "./lab up" starts it and "./lab down" stops it. Every
setting is a POCKETRAG_ environment variable, kept in .env.

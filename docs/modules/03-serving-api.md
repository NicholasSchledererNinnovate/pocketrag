# Module 3: Serving it as an API

**Goal:** turn the CLI into a service other programs can call.

## Do it

```bash
./lab up            # index + start the API on http://127.0.0.1:8000
# in another terminal
curl localhost:8000/health
curl localhost:8000/ready
curl 'localhost:8000/search?q=cors&k=3'
curl -X POST localhost:8000/ask -H 'content-type: application/json' \
     -d '{"question": "How do I return a 404?"}'
curl -N -X POST localhost:8000/ask -H 'content-type: application/json' \
     -d '{"question": "How do I return a 404?", "stream": true}'
./lab smoke
```

Open **http://127.0.0.1:8000/** for the web UI: ask a question and watch it move through
the client, app server, index and model server, with each phase's timing and output
(the keyword and vector results, how fusion ranked them, the exact prompt, time to first
token). It is driven by `POST /trace`, which streams one event per phase:

```bash
curl -N -X POST localhost:8000/trace -H 'content-type: application/json' \
     -d '{"question": "How do I return a 404?"}'
```

No models yet? `./lab demo` starts a stand-in model server with canned answers so you
can explore the UI anywhere. Its retrieval uses a crude hashing embedder, so its search
results are deliberately worse than the real thing: compare them with `./lab up` later.

Interactive API docs: http://127.0.0.1:8000/docs

## Concepts

- **Liveness vs readiness.** `/health` says the process is alive (restart it if not).
  `/ready` says it can do useful work: the index has chunks and the model answers. Load
  balancers and Kubernetes use the same split.
- **Streaming with Server-Sent Events.** `"stream": true` sends `sources`, then `token`
  events, then `done`. Users see the first words in under a second instead of waiting.
- **Structured logs.** Every request logs one JSON line with method, path, status and ms,
  which log tools can parse.
- **Glass-box tracing.** `/trace` runs the same steps as `/ask` but reports each one. It is the
  seed of real observability (Module 7): the same phase names become trace spans.
- **Bind to 127.0.0.1.** The API has no auth. Reach it from elsewhere through a tunnel
  (Module 5), never by exposing the port.

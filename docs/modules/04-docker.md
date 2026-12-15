# Module 4: Docker

**Goal:** package the app so it runs the same on any machine.

## Do it

```bash
./lab up docker          # Mac: API in Docker, Ollama native
./lab smoke
docker compose ps
docker compose logs -f api
./lab down               # add -v to delete the index volume too

# On a Linux server, run Ollama in Docker too (and pull the models automatically):
./lab up docker-ollama
```

## What's in the box

- **`Dockerfile`**: multi-stage. The build stage installs into a virtualenv; the runtime
  stage copies only that, runs as a non-root user, and has a `HEALTHCHECK`. About 370 MB.
- **`compose.yml`**: an `ingest` job runs once and must succeed before `api` starts
  (`service_completed_successfully`). The index lives in a named volume, and your documents
  are mounted read-only from `DOCS_DIR`.
- **`compose.ollama.yml`**: an overlay that adds an `ollama` service with a healthcheck and
  a `models` job that pulls the models first. Chain: ollama healthy → models pulled →
  ingest done → api.

## Why Ollama stays native on a Mac

Docker on macOS runs Linux containers in a VM that cannot use the Apple GPU (Metal). Ollama
in a container there runs on CPU only and is several times slower. So on a Mac the app goes
in Docker and the model server runs natively; containers reach it at
`host.docker.internal:11434`. On Linux with an NVIDIA GPU, uncomment the `deploy` block in
`compose.ollama.yml`.

## Exercises

1. Change one line in `src/` and rebuild. Which layers are cached? Why does copying
   `pyproject.toml` before `src` matter?
2. Run `docker compose up` with `POCKETRAG_EMBEDDER=hash` and no Ollama at all. What does
   `/ready` say, and why does `/search` still work?
3. Point `DOCS_DIR` at your own folder and bring the stack up again.

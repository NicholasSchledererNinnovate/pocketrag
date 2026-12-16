# Installing pocketrag

```bash
./install.sh             # answer a few questions (Enter takes the suggestion)
./install.sh --yes       # take every suggestion
./install.sh --dry-run   # show the plan, change nothing
```

The installer works on macOS and Linux. On Windows, run it inside WSL. It is safe to run
again: each run rewrites `.env` and keeps the previous file as `.env.bak`.

## What it does, step by step

1. **Asks where pocketrag should run.** Choose this machine or another machine over SSH (see
   [Installing on another machine](#installing-on-another-machine)).
2. **Checks the hardware.**
   - On macOS: the chip, unified memory, and whether it has an Apple GPU.
   - On Linux: CPU, RAM, cores, and an NVIDIA GPU with its video memory (via `nvidia-smi`).
   - Free disk space.
   - Whether Python 3.11+, Docker (and whether it is running) and Ollama are installed.
3. **Recommends a setup and lets you change it:**
   - how to run it (the mode);
   - which chat model;
   - whether to include the attention heat map.
4. **Shows the plan and a memory budget.** It warns if the plan needs more than 3/4 of the
   machine's memory, or if there is less than 10 GB of free disk. It stops with a clear
   message if a tool the chosen mode needs is missing. With `--dry-run` it lists every
   missing tool instead of stopping, and then exits.
5. **Writes `.env`.** This file holds every choice. `./lab` and `docker compose` read it, so
   later commands use the same settings.
6. **Installs.** It hands over to the existing scripts (`./lab setup`, `./lab up ...`), so
   the installer itself adds no install logic of its own:
   - **native:** creates `.venv`, installs the package, and pulls the models. With
     attention on, it also installs torch and transformers (the CPU build on Linux).
   - **docker:** pulls the models into the native Ollama. The image is built on first start.
   - **docker-ollama:** nothing to do yet. Compose starts Ollama and pulls the models itself.
7. **Starts it, if you choose to.** Then open http://127.0.0.1:8000/.

## The choices

### Mode: how it runs

| Mode | App | Models (Ollama) | Pick it when |
|---|---|---|---|
| `native` | Python virtualenv | native | developing, or no Docker |
| `docker` | container | native, on the GPU | **a Mac**: Docker on macOS can't reach the Apple GPU, so Ollama stays outside |
| `docker-ollama` | container | container | **Linux**: one `docker compose` runs it all; with an NVIDIA GPU the installer adds `compose.gpu.yml` |

The suggestion depends on the machine:

- **On a Mac:** `docker` if Docker and Ollama are both installed, otherwise `native`.
- **On Linux:** `docker-ollama` if Docker is running, otherwise `native`.

### Model: sized to memory

| Choice | Ollama tag | Size | Suggested when |
|---|---|---|---|
| `small` | `llama3.2:3b` | ~2.0 GB | under 12 GB of memory |
| `medium` | `qwen3:4b-instruct-2507-q4_K_M` | ~2.5 GB | 12–31 GB (the model the lab was built and measured on) |
| `large` | `qwen3:30b-a3b-instruct-2507-q4_K_M` | ~19 GB | 32 GB or more |
| any tag | e.g. `--model mistral-nemo` | | you already have a favourite |

"Memory" means unified memory on a Mac and RAM on Linux. On Linux with an NVIDIA GPU, the
GPU's own memory counts instead, because that is where the model runs. The large model is a
mixture of experts: it holds 30B parameters but uses only 3B per token, so it is quick for
its size once loaded. The embedding model is always `nomic-embed-text` (~0.3 GB).

### Attention heat map

This feature runs a second, small model (Qwen3 0.6B) on the CPU. That model re-reads each
answer to measure where every word looked. It costs:

- about 3 GB more memory while it reads (a few seconds after each answer);
- about 1 GB more on disk for torch and transformers;
- a one-time 1.2 GB model download.

It is suggested on machines with 16 GB or more. Turn it off with `--no-attention`:

- In Docker, that builds the image without torch (`WITH_ATTENTION=0`).
- Either way it sets `POCKETRAG_ATTENTION=0`, and the attention panel then says the feature
  is switched off.

## Installing on another machine

```bash
./install.sh --where remote --host you@homeserver
```

1. It checks that it can log in with an SSH key, without a password. If it can't, it tells
   you to run `ssh-copy-id you@homeserver`.
2. It copies the project to `~/pocketrag` on that machine, leaving out `.git`, `.venv`,
   indexes and `.env`. Use `--dir` to choose another folder.
3. It runs the installer there with every option you passed. **That machine's own hardware
   decides the suggestions,** so a 64 GB Linux box with a GPU gets a different plan from your
   laptop.
4. It prints how to reach the server from your machine.

The API listens only on the server's own loopback (127.0.0.1), so nothing is exposed to its
network. Use one of these to reach it:

```bash
ssh -N -L 8000:127.0.0.1:8000 you@homeserver      # then browse to http://127.0.0.1:8000/
```

or, if both machines are on [Tailscale](https://tailscale.com), run this once on the server:

```bash
tailscale serve --bg --tcp 8000 tcp://127.0.0.1:8000
```

A dry run (`--dry-run`) streams the installer over SSH without copying anything. It is a
quick way to see what a machine would get.

## Every option

| Option | Meaning |
|---|---|
| `--where here\|remote` | this machine, or another one over SSH |
| `--host user@host` | the other machine |
| `--dir PATH` | folder on the other machine (default `~/pocketrag`) |
| `--mode native\|docker\|docker-ollama` | how it runs |
| `--model small\|medium\|large\|TAG` | chat model |
| `--attention`, `--no-attention` | include the attention heat map |
| `--docs PATH` | folder of documents to index (default: the bundled FastAPI docs) |
| `--port N` | port for the web UI and API (default 8000) |
| `--start`, `--no-start` | start it after installing |
| `--yes` | take every suggestion |
| `--dry-run` | show the plan, change nothing |

## After installing

| Task | Command |
|---|---|
| Start / stop | `./lab up [docker\|docker-ollama]`, `./lab down` |
| Use your own documents | set `DOCS_DIR` in `.env`, or add a collection in the Knowledge base tab |
| Check what's installed | `./lab doctor` |
| Measure retrieval quality | `./lab eval` |
| Change the model | edit `POCKETRAG_CHAT_MODEL` in `.env`, then `./lab setup` (pulls it) |

Every setting is a `POCKETRAG_*` environment variable, listed in
[`src/pocketrag/config.py`](src/pocketrag/config.py).

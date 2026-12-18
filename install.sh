#!/usr/bin/env bash
# install.sh: set pocketrag up on this machine or on another one, sized to its hardware.
#
#   ./install.sh                      ask a few questions, with recommended answers
#   ./install.sh --yes                take every recommended answer
#   ./install.sh --where remote --host me@server
#   ./install.sh --help               every option
#
# It checks the hardware (memory, GPU, disk) and the tools (Python, Docker, Ollama), picks a
# model that fits, shows the plan and its memory budget, and only then changes anything: it
# writes .env and hands over to ./lab, which does the installing and starting. See INSTALL.md.
# Works with macOS's bash 3.2 and with Linux.
set -euo pipefail

# Over a plain `ssh host cmd` the login PATH isn't loaded: add where Homebrew and friends live.
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

# ---- output ------------------------------------------------------------------------------
if [ -t 1 ]; then B=$'\033[1m'; D=$'\033[2m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'
else B=""; D=""; G=""; Y=""; R=""; N=""; fi
say()  { printf '%s\n' "$*"; }
section() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }
ok()   { printf '  %s✓%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$*"; }
die()  { printf '  %s✗ %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

# ---- the models it can choose from --------------------------------------------------------
# tier  ollama tag                             size on disk / in memory (GB, approximate)
MODEL_small="llama3.2:3b";                      SIZE_small=2.0
MODEL_medium="qwen3:4b-instruct-2507-q4_K_M";   SIZE_medium=2.5
MODEL_large="qwen3:30b-a3b-instruct-2507-q4_K_M"; SIZE_large=19
EMBED_MODEL="nomic-embed-text";                 SIZE_EMBED=0.3
SIZE_ATTENTION=3   # Qwen3 0.6B at full precision, plus its working memory
SIZE_APP=0.5       # the API process and its index

# ---- options -----------------------------------------------------------------------------
WHERE=""; HOST=""; REMOTE_DIR="pocketrag"; MODE=""; MODEL=""; ATTENTION=""; DOCS=""; PORT=""
YES=0; DRY=0; START=""

usage() {
  cat <<USAGE
Usage: ./install.sh [options]

Where it runs
  --where here|remote    this machine (default) or another one over SSH
  --host user@host       the other machine (with --where remote)
  --dir PATH             folder on the other machine (default: ~/pocketrag)

How it runs
  --mode native|docker|docker-ollama
                         native         Python and Ollama straight on the machine
                         docker         the app in Docker, Ollama native (best on a Mac:
                                        Docker can't use the Apple GPU)
                         docker-ollama  the app and Ollama both in Docker (Linux, NVIDIA)
  --model small|medium|large|TAG
                         small  $MODEL_small (~${SIZE_small} GB, under 12 GB of memory)
                         medium $MODEL_medium (~${SIZE_medium} GB)
                         large  $MODEL_large (~${SIZE_large} GB, 32 GB+)
                         or any Ollama tag
  --attention, --no-attention
                         the real-attention heat map: about ${SIZE_ATTENTION} GB more memory and a
                         1 GB larger install

Other
  --docs PATH            folder of documents to index (default: the bundled FastAPI docs)
  --port N               port for the web UI and API (default 8000)
  --start, --no-start    start it once installed (default: ask)
  --yes, -y              take the recommended answer to every question
  --dry-run              show the plan and change nothing
  --help, -h             this text
USAGE
}

# value OPTION "$@": the option's argument, or a clear error if it has none.
value() { [ $# -ge 2 ] && [ -n "$2" ] && [ "${2#--}" = "$2" ] || { usage >&2; die "$1 needs a value"; }; }

while [ $# -gt 0 ]; do
  case "$1" in
    --where|--host|--dir|--mode|--model|--docs|--port) value "$@" ;;
  esac
  case "$1" in
    --where) WHERE="$2"; shift ;;
    --host) HOST="$2"; shift ;;
    --dir) REMOTE_DIR="$2"; shift ;;
    --mode) MODE="$2"; shift ;;
    --model) MODEL="$2"; shift ;;
    --attention) ATTENTION=1 ;;
    --no-attention) ATTENTION=0 ;;
    --docs) DOCS="$2"; shift ;;
    --port) PORT="$2"; shift ;;
    --start) START=1 ;;
    --no-start) START=0 ;;
    --yes|-y) YES=1 ;;
    --dry-run) DRY=1 ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; die "Unknown option: $1" ;;
  esac
  shift
done
case "${PORT:-8000}" in ''|*[!0-9]*) die "--port must be a number, not '$PORT'" ;; esac

# ask "question" default [choices...]: prints the answer. With --yes, or no terminal, the
# default wins.
ask() {
  local q="$1" def="$2" ans
  shift 2
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then
    printf '  %s %s→ %s%s\n' "$q" "$D" "$def" "$N" >&2
    printf '%s' "$def"
    return
  fi
  while :; do
    if [ $# -gt 0 ]; then printf '  %s %s[%s]%s (%s) ' "$q" "$D" "$*" "$N" "$def" >/dev/tty
    else printf '  %s (%s) ' "$q" "$def" >/dev/tty; fi
    read -r ans </dev/tty || ans=""
    ans="${ans:-$def}"
    if [ $# -eq 0 ]; then printf '%s' "$ans"; return; fi
    for c in "$@"; do [ "$ans" = "$c" ] && { printf '%s' "$ans"; return; }; done
    printf '  %sPlease answer one of: %s%s\n' "$Y" "$*" "$N" >/dev/tty
  done
}
yesno() { [ "$(ask "$1" "$2" yes no)" = yes ]; }
gt() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a > b) }'; }   # gt 2.5 2 → true

# ---- 1. where ----------------------------------------------------------------------------
say "${B}pocketrag installer${N} ${D}· a local RAG lab: hybrid search, cited answers, live diagram${N}"
if [ -z "$WHERE" ]; then
  section "Where should it run?"
  say "  here    this machine"
  say "  remote  another machine you can reach over SSH (a home server, a cloud box)"
  WHERE=$(ask "Run it" here here remote)
fi

if [ "$WHERE" = remote ]; then
  [ -n "$HOST" ] || HOST=$(ask "SSH address (user@host)" "")
  [ -n "$HOST" ] || die "--where remote needs --host user@host"
  # A relative --dir is under the remote home; an absolute one is used as it is. Quoted for
  # the remote shell, so a path with spaces survives.
  # shellcheck disable=SC2088  # the ~ is for the remote shell to expand, not this one
  case "$REMOTE_DIR" in /*) rdir=$(printf '%q' "$REMOTE_DIR") ;; *) rdir='~/'"$(printf '%q' "$REMOTE_DIR")" ;; esac
  section "Installing on $HOST, in $rdir"
  ssh -o BatchMode=yes -o ConnectTimeout=8 "$HOST" true 2>/dev/null \
    || die "Can't log in to $HOST without a password. Set up an SSH key first: ssh-copy-id $HOST"
  ok "SSH works"
  # Forward every choice made so far; the other machine checks its own hardware.
  fwd=(--where here)
  [ -n "$MODE" ] && fwd+=(--mode "$MODE")
  [ -n "$MODEL" ] && fwd+=(--model "$MODEL")
  [ "$ATTENTION" = 1 ] && fwd+=(--attention)
  [ "$ATTENTION" = 0 ] && fwd+=(--no-attention)
  [ -n "$PORT" ] && fwd+=(--port "$PORT")
  [ "$YES" = 1 ] && fwd+=(--yes)
  [ "$DRY" = 1 ] && fwd+=(--dry-run)
  [ -n "$START" ] && { [ "$START" = 1 ] && fwd+=(--start) || fwd+=(--no-start); }
  if [ -n "$DOCS" ]; then
    warn "--docs is a path on $HOST; copy your documents there first"
    fwd+=(--docs "$DOCS")
  fi
  section "Running the installer on $HOST"
  if [ "$DRY" = 1 ]; then  # nothing is copied: the installer itself is streamed over SSH
    ssh "$HOST" "bash -s -- $(printf '%q ' "${fwd[@]}")" <"$0"
    exit 0
  fi
  # shellcheck disable=SC2029  # $rdir is meant to expand here; it is quoted for the far end
  tar -czf - --exclude .git --exclude .venv --exclude '*.db' --exclude results \
      --exclude __pycache__ --exclude .env --exclude .env.bak --exclude ./kb . \
    | ssh "$HOST" "mkdir -p $rdir && tar -xzf - -C $rdir"
  ok "copied"
  # shellcheck disable=SC2029
  ssh -t "$HOST" "cd $rdir && ./install.sh $(printf '%q ' "${fwd[@]}")"
  port="${PORT:-8000}"
  section "Reaching it from this machine"
  say "  The API only listens on $HOST's own loopback, so nothing is exposed to its network."
  say "  Open a tunnel and browse to http://127.0.0.1:$port/ :"
  say "      ssh -N -L $port:127.0.0.1:$port $HOST"
  say "  Or, if both machines are on Tailscale, on $HOST run once:"
  say "      tailscale serve --bg --tcp $port tcp://127.0.0.1:$port"
  exit 0
fi
[ "$WHERE" = here ] || die "--where must be here or remote"

# ---- 2. what this machine has -------------------------------------------------------------
section "Checking this machine"
OS=$(uname -s); ARCH=$(uname -m); GPU="none"; VRAM=0
if [ "$OS" = Darwin ]; then
  MEM=$(( $(sysctl -n hw.memsize) / 1073741824 ))
  CPU=$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo "$ARCH")
  [ "$ARCH" = arm64 ] && GPU="apple"
  ok "macOS on $CPU, ${MEM} GB unified memory"
  [ "$GPU" = apple ] && ok "Apple GPU (Metal): Ollama uses it when it runs natively"
elif [ "$OS" = Linux ]; then
  MEM=$(awk '/MemTotal/ {printf "%d", $2/1048576}' /proc/meminfo)
  CPU=$(awk -F': ' '/model name/ {print $2; exit}' /proc/cpuinfo 2>/dev/null || echo "$ARCH")
  ok "Linux on ${CPU:-$ARCH}, ${MEM} GB RAM, $(nproc 2>/dev/null || echo '?') cores"
  if have nvidia-smi && nvidia-smi >/dev/null 2>&1; then
    GPU="nvidia"
    VRAM=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | sort -n | tail -1)
    VRAM=$(( VRAM / 1024 ))
    ok "NVIDIA GPU, ${VRAM} GB of video memory"
  fi
else
  die "Unsupported system: $OS. Use macOS or Linux (on Windows, run it inside WSL)."
fi
DISK=$(df -Pk "$ROOT" | awk 'NR==2 {printf "%d", $4/1048576}')
ok "${DISK} GB free disk"

PY=""
for p in python3.13 python3.12 python3.11 python3; do
  if have "$p" && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    PY="$p"; break
  fi
done
[ -n "$PY" ] && ok "Python $("$PY" -c 'import platform; print(platform.python_version())')" \
             || warn "no Python 3.11+ (needed for the native mode only)"
DOCKER=0
if have docker && docker info >/dev/null 2>&1; then DOCKER=1; ok "Docker $(docker version -f '{{.Server.Version}}')"
elif have docker; then warn "Docker is installed but not running"
else warn "no Docker (needed for the docker modes only)"; fi
OLLAMA=0
if have ollama; then OLLAMA=1; ok "Ollama $(ollama --version 2>/dev/null | awk '{print $NF}')"
else warn "no Ollama (https://ollama.com/download), unless it runs in Docker"; fi

# ---- 3. recommendations ---------------------------------------------------------------------
# How to run: on a Mac, Ollama must be native to use the GPU. On Linux, all-in-Docker is the
# tidiest when Docker is there.
if [ "$OS" = Darwin ]; then
  if [ "$DOCKER" = 1 ] && [ "$OLLAMA" = 1 ]; then REC_MODE=docker; else REC_MODE=native; fi
elif [ "$DOCKER" = 1 ]; then REC_MODE=docker-ollama
else REC_MODE=native; fi

# Which model: what fits next to everything else. A GPU's own memory counts on Linux.
budget=$MEM; [ "$GPU" = nvidia ] && [ "$VRAM" -gt 0 ] && budget=$VRAM
if [ "$budget" -ge 32 ]; then REC_TIER=large
elif [ "$budget" -ge 12 ]; then REC_TIER=medium
else REC_TIER=small; fi
if [ "$MEM" -ge 16 ]; then REC_ATT=yes; else REC_ATT=no; fi

section "A few choices ${D}(Enter accepts the suggestion in round brackets)${N}"
if [ -z "$MODE" ]; then
  say "  native         Python and Ollama straight on this machine"
  say "  docker         the app in Docker, Ollama native${D} (best on a Mac: Docker can't use its GPU)${N}"
  say "  docker-ollama  the app and Ollama both in Docker${D} (Linux, NVIDIA GPUs)${N}"
  MODE=$(ask "How should it run?" "$REC_MODE" native docker docker-ollama)
fi
case "$MODE" in native|docker|docker-ollama) ;; *) die "--mode must be native, docker or docker-ollama" ;; esac

if [ -z "$MODEL" ]; then
  say ""
  say "  small   $MODEL_small${D} (~${SIZE_small} GB; under 12 GB of memory)${N}"
  say "  medium  $MODEL_medium${D} (~${SIZE_medium} GB; the one the lab was built on)${N}"
  say "  large   $MODEL_large${D} (~${SIZE_large} GB; 32 GB+, much stronger answers)${N}"
  MODEL=$(ask "Which model?" "$REC_TIER" small medium large)
fi
case "$MODEL" in
  small) CHAT="$MODEL_small"; CHAT_GB=$SIZE_small ;;
  medium) CHAT="$MODEL_medium"; CHAT_GB=$SIZE_medium ;;
  large) CHAT="$MODEL_large"; CHAT_GB=$SIZE_large ;;
  *) CHAT="$MODEL"; CHAT_GB=4 ;;   # an Ollama tag of the user's own: assume a mid-size model
esac

if [ -z "$ATTENTION" ]; then
  say ""
  say "  The attention heat map shows, for any word of an answer, which words it looked at."
  say "  It runs a second, small model (Qwen3 0.6B) on the CPU: ~${SIZE_ATTENTION} GB more memory."
  if yesno "Include it?" "$REC_ATT"; then ATTENTION=1; else ATTENTION=0; fi
fi

DOCS="${DOCS:-./data/fastapi-docs}"
[ -d "$DOCS" ] || die "--docs: no folder at $DOCS"
# The reminder and calendar tools read times in this machine's time zone.
TZ_NAME=$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*zoneinfo/||p')
TZ_NAME="${TZ_NAME:-UTC}"
PORT="${PORT:-8000}"

# ---- 4. the plan ----------------------------------------------------------------------------
need=$(awk -v c="$CHAT_GB" -v e="$SIZE_EMBED" -v a="$SIZE_ATTENTION" -v x="$ATTENTION" \
  -v p="$SIZE_APP" 'BEGIN { printf "%.1f", c + e + p + (x == 1 ? a : 0) }')
section "The plan"
say "  Runs on      this machine ($([ "$OS" = Darwin ] && echo macOS || echo "$OS"), ${MEM} GB)"
say "  Mode         $MODE"
say "  Chat model   $CHAT"
say "  Embeddings   $EMBED_MODEL"
say "  Attention    $([ "$ATTENTION" = 1 ] && echo "on (Qwen3 0.6B, CPU)" || echo off)"
say "  Documents    $DOCS"
say "  Web UI       http://127.0.0.1:$PORT/"
say "  Memory       about ${need} GB while answering, of ${MEM} GB"
if gt "$need" "$(awk -v m="$MEM" 'BEGIN { print m * 0.75 }')"; then
  warn "That is more than 3/4 of this machine's memory: pick a smaller model or drop attention."
fi
if [ "$DISK" -lt 10 ]; then warn "Under 10 GB of free disk: models and images may not fit."; fi

# The checks each mode needs, before anything changes. A dry run reports them all.
missing=0
need() { if [ "$1" = 1 ]; then return; fi; missing=1; if [ "$DRY" = 1 ]; then warn "$2"; else die "$2"; fi; }
case "$MODE" in
  native)
    need "$([ -n "$PY" ] && echo 1)" "The native mode needs Python 3.11+ (https://www.python.org/downloads/)"
    need "$OLLAMA" "The native mode needs Ollama: https://ollama.com/download" ;;
  docker)
    need "$DOCKER" "The docker mode needs Docker running (Docker Desktop, OrbStack or Colima)"
    need "$OLLAMA" "The docker mode runs Ollama natively: https://ollama.com/download" ;;
  docker-ollama)
    need "$DOCKER" "The docker-ollama mode needs Docker running" ;;
esac

if [ "$DRY" = 1 ]; then
  say ""
  [ "$missing" = 1 ] && warn "Install what's missing above first." || ok "Everything it needs is here."
  ok "Dry run: nothing was changed."
  exit 0
fi
yesno "Go ahead?" yes || { say "  Nothing was changed."; exit 0; }

# ---- 5. do it ----------------------------------------------------------------------------
section "Writing .env"
[ -f .env ] && cp .env .env.bak && ok "kept the old one as .env.bak"
compose_files="compose.yml"
[ "$MODE" = docker-ollama ] && compose_files="compose.yml:compose.ollama.yml"
[ "$MODE" = docker-ollama ] && [ "$GPU" = nvidia ] && compose_files="$compose_files:compose.gpu.yml"
cat > .env <<ENV
# Written by install.sh on $(date '+%Y-%m-%d %H:%M'). Every POCKETRAG_* setting is in
# src/pocketrag/config.py; .env.example lists the common ones.
POCKETRAG_CHAT_MODEL=$CHAT
POCKETRAG_EMBED_MODEL=$EMBED_MODEL
POCKETRAG_EMBEDDER=ollama
POCKETRAG_ATTENTION=$ATTENTION
POCKETRAG_TZ=$TZ_NAME
WITH_ATTENTION=$ATTENTION
DOCS_DIR=$DOCS
API_PORT=$PORT
COMPOSE_FILE=$compose_files
ENV
ok "wrote .env"
set -a; . ./.env; set +a   # ./lab reads the same settings
[ -n "$PY" ] && export PYTHON="$PY"   # ./lab setup builds .venv with the Python found above

case "$MODE" in
  native)
    section "Installing (./lab setup)"
    ./lab setup
    if [ "$ATTENTION" = 1 ]; then
      section "Installing the attention model's libraries (torch, transformers)"
      if [ "$OS" = Linux ]; then
        .venv/bin/pip install -q --index-url https://download.pytorch.org/whl/cpu torch
      fi
      .venv/bin/pip install -q -e '.[attention]'
      ok "installed"
    fi
    run=(./lab up) ;;
  docker)
    section "Pulling models into the native Ollama"
    ollama pull "$CHAT"; ollama pull "$EMBED_MODEL"
    run=(./lab up docker) ;;
  docker-ollama)
    run=(./lab up docker-ollama) ;;
esac

[ -n "$START" ] || { yesno "Start it now?" yes && START=1 || START=0; }
if [ "$START" = 1 ]; then
  section "Starting (${run[*]})"
  [ "$MODE" = native ] && say "  It runs in this terminal; Ctrl-C stops it."
  "${run[@]}"
  [ "$MODE" = native ] || ok "Running. Open http://127.0.0.1:$PORT/"
else
  section "Installed"
  say "  Start it with:  ${run[*]}"
  say "  Then open:      http://127.0.0.1:$PORT/"
fi

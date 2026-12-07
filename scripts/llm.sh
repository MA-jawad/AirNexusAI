#!/usr/bin/env bash
# The project's own Ollama server for "Ask AP Air" (docs/assistant.md), on 127.0.0.1:11435.
# It is NOT the system Ollama on 11434 (that one belongs to another project: never use it).
# Binary and libraries in .cache/ollama/ (release tarball, no sudo), models in
# .cache/ollama/models. Runs in the foreground, e.g. in tmux window "llm" of the session airq:
#
#   tmux new-window -d -t airq: -n llm -c ~/projects/ap-air-quality scripts/llm.sh   # start
#   tmux kill-window -t airq:llm                                                    # stop
#
# The GPU is shared: a model is loaded only when a question comes and unloaded after
# OLLAMA_KEEP_ALIVE (10 min) without questions; one chat model at a time (+ the small
# embedding model). Pull a model:  scripts/llm.sh pull qwen3:8b
# Log: data/logs/ollama.log
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
OLLAMA=.cache/ollama/bin/ollama
[[ -x $OLLAMA ]] || { echo "Ollama missing in .cache/ollama (see docs/assistant.md)"; exit 1; }
export OLLAMA_HOST=127.0.0.1:11435
export OLLAMA_MODELS="$ROOT/.cache/ollama/models"
export OLLAMA_KEEP_ALIVE=10m
export OLLAMA_MAX_LOADED_MODELS=2
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_NO_CLOUD=1
mkdir -p "$OLLAMA_MODELS" data/logs
if [[ $# -gt 0 ]]; then
  exec "$OLLAMA" "$@" # e.g. pull, list, ps (talks to our server on 11435)
fi
exec "$OLLAMA" serve 2>&1 | tee -a data/logs/ollama.log

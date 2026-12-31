#!/usr/bin/env bash
# Downloads the model Gideon uses when it can't reach Claude.
set -euo pipefail

CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/gideon/env"
if [[ -f "$CONFIG" ]]; then set -a; source "$CONFIG"; set +a; fi
MODEL="${GIDEON_OFFLINE_MODEL:-qwen3.5:4b}"

if ! command -v ollama >/dev/null 2>&1; then
    echo "Install Ollama first: https://ollama.com/download" >&2
    exit 1
fi
if ! ollama list >/dev/null 2>&1; then
    echo "Ollama is installed but not running. Start it with: ollama serve" >&2
    exit 1
fi

echo "Downloading ${MODEL}. This happens once and takes a few GB."
ollama pull "$MODEL"
echo "Done. Gideon will use ${MODEL} when it can't reach Claude."

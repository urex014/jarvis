#!/usr/bin/env bash
# ==============================================================================
# Gideon Text-to-Speech Invocation Script
# ==============================================================================

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PROJECT_DIR}/.venv/bin/python"

if [[ $# -eq 0 ]]; then
    TEXT="Diagnostics confirm all systems are operating within optimal parameters, Sir."
else
    TEXT="$*"
fi

"$PYTHON_BIN" "${PROJECT_DIR}/daemon/tts_service.py" "$TEXT"

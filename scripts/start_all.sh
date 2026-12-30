#!/usr/bin/env bash
# ==============================================================================
# Gideon Unified Subsystem Supervisor
# Starts the notch, agent bridge and wake word daemon
# ==============================================================================

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PROJECT_DIR}/.venv/bin/python"

echo "=== Initializing Gideon Core Infrastructure ==="

# 1. Start the Gideon app (the notch)
APP_BIN="${PROJECT_DIR}/src-tauri/target/release/gideon-ui"
if [[ ! -x "$APP_BIN" ]]; then
    echo "Gideon isn't built yet. Run: npm install && npm run tauri build -- --no-bundle" >&2
    exit 1
fi
if ! pgrep -x gideon-ui >/dev/null 2>&1; then
    echo "Starting the Gideon notch..."
    GIDEON_HOME="$PROJECT_DIR" nohup "$APP_BIN" > /tmp/gideon_app.log 2>&1 &
    disown
else
    echo "The Gideon notch is already running."
fi

# 2. Start agy Agent Bridge Daemon
if ! pgrep -f "daemon/agy_bridge.py" >/dev/null 2>&1; then
    echo "Starting agy Agent Bridge..."
    nohup "$PYTHON_BIN" "${PROJECT_DIR}/daemon/agy_bridge.py" > /tmp/gideon_agy_bridge.log 2>&1 &
    disown
    echo "agy Agent Bridge started."
else
    echo "agy Agent Bridge is already active."
fi

# 3. Start Wake Word Daemon
if ! pgrep -f "daemon/wake_word_daemon.py" >/dev/null 2>&1; then
    echo "Starting Wake Word Detection Daemon (Vosk offline)..."
    nohup "$PYTHON_BIN" "${PROJECT_DIR}/daemon/wake_word_daemon.py" > /tmp/gideon_wake_daemon.log 2>&1 &
    disown
    echo "Wake Word Daemon started."
else
    echo "Wake Word Daemon is already active."
fi

echo "=== All Gideon subsystems operational ==="
echo "Say 'Gideon' or 'Hey Gideon' or click the notch."

#!/usr/bin/env bash
# ==============================================================================
# Gideon Subsystem Shutdown Script
# ==============================================================================

set -euo pipefail

echo "Stopping Gideon..."

# Stop voice recording and STT
bash "$(dirname "${BASH_SOURCE[0]}")/voice_route.sh" stop >/dev/null 2>&1 || true

# Kill daemons
pkill -x gideon-ui 2>/dev/null || true
pkill -f "daemon/wake_word_daemon.py" 2>/dev/null || true
pkill -f "daemon/agy_bridge.py" 2>/dev/null || true
pkill -f "daemon/transcription_service.py" 2>/dev/null || true
pkill -f "pw-record" 2>/dev/null || true

# Clean sockets
rm -f /tmp/gideon.sock /tmp/gideon_agent.sock

echo "All Gideon subsystems deactivated, Sir."

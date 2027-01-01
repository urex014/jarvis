#!/usr/bin/env bash
# Wakes Gideon, for a keyboard shortcut. While he's listening, it sends him away.
# With --bind, makes Super+G run this on Hyprland until its config is reloaded.

set -euo pipefail

SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/wake.sh"

if [[ "${1:-}" == "--bind" ]]; then
    [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]] || exit 0
    # Super is 64 in Hyprland's list of shortcuts.
    used="$(hyprctl binds -j | python3 -c '
import json, sys
print(next((b["arg"] or b["dispatcher"] for b in json.load(sys.stdin) if b["modmask"] == 64 and b["key"].lower() == "g"), ""))')"
    if [[ "$used" == *wake.sh* ]]; then
        exit 0
    elif [[ -n "$used" ]]; then
        echo "Super+G is already used for: $used. To pick another key for Gideon, see the README."
    elif [[ "$(hyprctl keyword bind "SUPER, G, exec, bash '$SCRIPT'")" != ok ]]; then
        echo "Couldn't set up Super+G. The README explains how to add it yourself."
    fi
    exit 0
fi

python3 -c '
import socket
s = socket.socket(socket.AF_UNIX)
s.connect("/tmp/gideon.sock")
s.sendall(b"{\"event\": \"shortcut\"}\n")
' 2>/dev/null || { echo "Gideon isn't running. Start it with scripts/start_all.sh." >&2; exit 1; }

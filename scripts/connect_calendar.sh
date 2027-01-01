#!/usr/bin/env bash
# Signs in to Google so Gideon can read your calendar. See the README first.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "${PROJECT_DIR}/.venv/bin/python" "${PROJECT_DIR}/daemon/google_calendar.py"

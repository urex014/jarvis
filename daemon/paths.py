"""Where Gideon keeps his files. The same on Linux, Mac and Windows, and `notch` in `src-tauri` looks here too."""

import os
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gideon"
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "gideon"
CACHE = Path.home() / ".cache"
RUN = DATA / "run"  # logs, and how the running parts find each other
AGENT_LOG = RUN / "agent.log"
APP_LOG = RUN / "app.log"
SETTINGS = CONFIG / "env"

SPEECH_MODEL = CACHE / "vosk" / "vosk-model-small-en-us-0.15"
VOICE = CACHE / "piper" / "en_GB-alan-medium.onnx"


def command(arguments: str) -> str:
    """What to type in a terminal in Gideon's folder."""
    return f"{'py' if sys.platform == 'win32' else 'python3'} gideon.py {arguments}"


def load_settings():
    """Reads `NAME=value` lines. What's already set wins."""
    try:
        lines = SETTINGS.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        name, equals, value = line.strip().removeprefix("export ").partition("=")
        if equals and not name.startswith("#"):
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            os.environ.setdefault(name.strip(), value)

#!/usr/bin/env python3
"""Sets up, starts and stops Gideon on Linux, Mac and Windows. Run it without arguments to see what it can do."""

import argparse
import ctypes.util
import getpass
import json
import os
import plistlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Gideon needs Python 3.10 or newer. Get it from https://www.python.org/downloads")

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT / "daemon"))

import ipc  # noqa: E402
from paths import AGENT_LOG, APP_LOG, CONFIG, RUN, SETTINGS, SPEECH_MODEL, VOICE, command, load_settings  # noqa: E402

WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
PYTHON = PROJECT / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
NOTCH = PROJECT / "src-tauri" / "target" / "release" / ("gideon-ui.exe" if WINDOWS else "gideon-ui")

SPEECH_URL = f"https://alphacephei.com/vosk/models/{SPEECH_MODEL.name}.zip"
VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/"

LINUX_PACKAGES = {
    "apt": "sudo apt install build-essential pkg-config libwebkit2gtk-4.1-dev libgtk-layer-shell-dev librsvg2-dev "
           "libportaudio2 pipewire-alsa python3-venv",
    "pacman": "sudo pacman -S --needed base-devel webkit2gtk-4.1 gtk-layer-shell librsvg portaudio pipewire-alsa",
    "dnf": "sudo dnf install gcc gcc-c++ make webkit2gtk4.1-devel gtk-layer-shell-devel librsvg2-devel portaudio pipewire-alsa",
}


def setup():
    """Gets everything Gideon needs. Safe to run again."""
    if missing := missing_tools():
        sys.exit("Install these first, open a new terminal and run this again:\n\n" + "\n".join(f"- {m}" for m in missing))

    step("Installing Python packages")
    if not PYTHON.exists():
        run(sys.executable, "-m", "venv", PROJECT / ".venv")
    run(PYTHON, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", PROJECT / "requirements.txt")

    if not SPEECH_MODEL.exists():
        step("Downloading what he needs to understand you (40 MB)")
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "model.zip"
            download(SPEECH_URL, archive)
            SPEECH_MODEL.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(archive) as z:
                z.extractall(SPEECH_MODEL.parent)
    for name in (VOICE.name, f"{VOICE.name}.json"):
        if not (VOICE.parent / name).exists():
            step("Downloading his voice (60 MB)" if name == VOICE.name else "Downloading his voice settings")
            VOICE.parent.mkdir(parents=True, exist_ok=True)
            download(VOICE_URL + name, VOICE.parent / name)

    step("Building the notch. The first time takes a few minutes")
    npm = shutil.which("npm")  # a .cmd file on Windows, which needs its full name
    run(npm, "install", "--no-audit", "--no-fund")
    run(npm, "run", "tauri", "build", "--", "--no-bundle")

    load_settings()
    if not os.environ.get("ANTHROPIC_API_KEY") and sys.stdin.isatty():
        key()
    print(f"\nAll set. Start him with: {command('start')}")


def missing_tools() -> list[str]:
    missing = []
    node = shutil.which("node") and subprocess.run(["node", "--version"], capture_output=True, text=True).stdout
    if not node or not shutil.which("npm") or int(node.strip("v\n").split(".")[0]) < 22:
        missing.append("Node.js 22 or newer: https://nodejs.org")
    if not shutil.which("cargo"):
        missing.append("Rust: https://rustup.rs")
    if MAC and subprocess.run(["xcode-select", "-p"], capture_output=True).returncode:
        missing.append("Apple's developer tools: xcode-select --install")
    if sys.platform == "linux":
        libraries = ("webkit2gtk-4.1", "gtk-layer-shell-0", "librsvg-2.0")
        has_libraries = shutil.which("pkg-config") and not subprocess.run(["pkg-config", "--exists", *libraries]).returncode
        if not has_libraries or not ctypes.util.find_library("portaudio"):
            installer = next((i for i in LINUX_PACKAGES if shutil.which(i)), "apt")
            missing.append(f"Some Linux packages: {LINUX_PACKAGES[installer]}")
    return missing


def start():
    if not PYTHON.exists() or not NOTCH.exists():
        sys.exit(f"Gideon isn't set up yet. Run: {command('setup')}")
    load_settings()
    parts = (
        ("notch", ipc.APP, [NOTCH], APP_LOG),
        ("agent", ipc.AGENT, [PYTHON, PROJECT / "daemon" / "agent.py"], AGENT_LOG),
    )
    for name, address, program, log in parts:
        if ipc.is_running(address):
            print(f"The {name} is already running.")
            continue
        process = launch(program, log)
        if not wait_until(lambda: ipc.is_running(address) or process.poll() is not None, 90) or process.poll() is not None:
            end = "\n".join(log.read_text(errors="replace").splitlines()[-8:])
            sys.exit(f"The {name} didn't start. The end of {log}:\n\n{end}")
    bind_on_hyprland()
    print('Gideon\'s up. Say "Gideon" or click the notch.')


def launch(program: list, log: Path) -> subprocess.Popen:
    """Starts something that keeps running after this terminal closes."""
    RUN.mkdir(parents=True, exist_ok=True, mode=0o700)
    how = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
    with open(log, "w") as output:
        return subprocess.Popen(
            [str(part) for part in program], cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
            env={**os.environ, "GIDEON_RUN": str(RUN), "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}, **how,
        )


def stop():
    ipc.send(ipc.APP, {"event": "quit"})
    ipc.send(ipc.AGENT, {"action": "quit"})
    if not wait_until(lambda: not ipc.is_running(ipc.APP) and not ipc.is_running(ipc.AGENT), 15):
        sys.exit("Gideon is still closing. Try again in a moment.")
    print("Gideon's off.")


def restart():
    stop()
    start()


def status():
    """What works and what's missing."""
    load_settings()

    def show(name: str, good, fix: str):
        print(f"{'ok ' if good else '-- '} {name}{'' if good else f': {fix}'}")

    show("Notch", ipc.is_running(ipc.APP), command("start"))
    show("Agent", ipc.is_running(ipc.AGENT), command("start"))
    show("Understands speech", SPEECH_MODEL.exists(), command("setup"))
    show("Can talk", VOICE.exists(), command("setup"))
    show("Claude key", os.environ.get("ANTHROPIC_API_KEY"), command("key"))
    show("Offline model (optional)", offline_model_ready(), command("offline"))
    show("Google Calendar (optional)", (CONFIG / "google_token.json").exists(), command("connect calendar"))
    show("GTBank alerts (optional)", (CONFIG / "gmail_token.json").exists(), command("connect gmail"))
    print(f"\nIf something's wrong, the details are in {AGENT_LOG}")


def key():
    """Saves the Claude API key."""
    print("\nGideon thinks with Claude. Create a key at https://platform.claude.com and paste it here.")
    print("It won't show as you paste. Press Enter to skip.")
    value = getpass.getpass("Key: ").strip()
    if not value:
        print(f"Skipped. Add it later with: {command('key')}")
        return
    SETTINGS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    old = SETTINGS.read_text(encoding="utf-8-sig").splitlines() if SETTINGS.exists() else []
    lines = [line for line in old if not line.strip().removeprefix("export ").startswith("ANTHROPIC_API_KEY=")]
    new = SETTINGS.with_suffix(".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        file.write("\n".join([*lines, f"ANTHROPIC_API_KEY={value}"]) + "\n")
    new.replace(SETTINGS)
    print(f"Saved in {SETTINGS}, where only you can read it. If Gideon is running, restart him.")


def offline_model() -> str:
    return os.environ.get("GIDEON_OFFLINE_MODEL", "qwen3.5:4b")


def offline_model_ready() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as reply:
            return any(m["name"] == offline_model() for m in json.load(reply)["models"])
    except (OSError, ValueError, KeyError):
        return False


def offline():
    """Downloads the model he uses when he can't reach Claude."""
    load_settings()
    if not shutil.which("ollama"):
        sys.exit("Install Ollama first: https://ollama.com/download")
    print("This is a few GB, and only happens once.")
    if subprocess.run(["ollama", "pull", offline_model()]).returncode:
        sys.exit("That didn't work. Is Ollama running? Open its app, or run: ollama serve")


def connect(account: str):
    load_settings()
    script = {"calendar": "google_calendar.py", "gmail": "alerts.py"}[account]
    sys.exit(subprocess.run([PYTHON, PROJECT / "daemon" / script]).returncode)


def shortcut():
    """Wakes him, or sends him away while he's listening. For a keyboard shortcut."""
    if not ipc.send(ipc.APP, {"event": "shortcut"}):
        sys.exit(f"Gideon isn't running. Start him with: {command('start')}")


def say(text: str):
    load_settings()
    sys.exit(subprocess.run([PYTHON, PROJECT / "daemon" / "tts_service.py", "--", text]).returncode)


def login(choice: str):
    """Starts Gideon when they log in, or stops doing that."""
    program = [str(PYTHON), str(PROJECT / "gideon.py"), "start"]
    if MAC:
        file = Path.home() / "Library/LaunchAgents/com.gideon.start.plist"
        # Without the last setting, macOS closes him as soon as `start` is done.
        content = plistlib.dumps({
            "Label": "com.gideon.start", "ProgramArguments": program, "RunAtLoad": True, "AbandonProcessGroup": True,
            "EnvironmentVariables": {"PATH": os.environ["PATH"]},
        }).decode()
    elif WINDOWS:
        file = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/gideon.cmd"
        content = "@echo off\n" + subprocess.list2cmdline(program).replace("%", "%%") + "\n"
    else:
        file = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "gideon.desktop"
        quoted = " ".join('"' + part.replace("\\", r"\\").replace('"', r"\"").replace("%", "%%") + '"' for part in program)
        content = f"[Desktop Entry]\nType=Application\nName=Gideon\nExec={quoted}\n"
    if choice == "off":
        file.unlink(missing_ok=True)
        print("Gideon won't start by himself anymore.")
        return
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)
    print("Gideon will start when you log in.")
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        print(f"Hyprland doesn't do this by itself. Add this to hyprland.conf: exec-once = {subprocess.list2cmdline(program)}")


def bind_on_hyprland():
    """Super+G, until Hyprland's settings are reloaded. Elsewhere on Linux, people add the shortcut themselves."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or not shutil.which("hyprctl"):
        return
    try:
        binds = json.loads(subprocess.run(["hyprctl", "binds", "-j"], capture_output=True, text=True).stdout)
        # Super is 64 in Hyprland's list of shortcuts.
        used = next((b["arg"] or b["dispatcher"] for b in binds if b["modmask"] == 64 and b["key"].lower() == "g"), "")
    except (ValueError, KeyError) as e:
        print(f"Couldn't read Hyprland's shortcuts: {e!r}")
        return
    if "gideon.py" in used:
        return
    if used:
        print(f"Super+G is already used for: {used}. The README explains how to pick another key.")
        return
    bind = f"SUPER, G, exec, '{PYTHON}' '{PROJECT / 'gideon.py'}' shortcut"
    reply = subprocess.run(["hyprctl", "keyword", "bind", bind], capture_output=True, text=True).stdout.strip()
    if reply != "ok":
        print("Couldn't set up Super+G. The README explains how to add it yourself.")


def step(text: str):
    print(f"\n{text}...", flush=True)


def run(*program):
    if subprocess.run([str(part) for part in program], cwd=PROJECT).returncode:
        sys.exit("\nThat step didn't work. The reason is above. Once it's fixed, run this again.")


def download(url: str, to: Path):
    """Leaves no half-downloaded file behind."""
    part = to.with_name(f"{to.name}.part")
    try:
        # Python from python.org has no certificates on a Mac, so use the ones its packages brought.
        secure = ssl.create_default_context()
        for certificates in (PROJECT / ".venv").glob("[Ll]ib/**/certifi/cacert.pem"):
            secure.load_verify_locations(certificates)
        with urllib.request.urlopen(url, timeout=30, context=secure) as reply, open(part, "wb") as file:
            shutil.copyfileobj(reply, file)
    except OSError as e:
        part.unlink(missing_ok=True)
        sys.exit(f"Couldn't download {url}\n{e}")
    part.replace(to)


def wait_until(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not (met := condition()) and time.monotonic() < end:
        time.sleep(0.1)
    return bool(met)


def main():
    parser = argparse.ArgumentParser(prog="gideon.py", description="Sets up and runs Gideon.")
    commands = parser.add_subparsers(title="commands", metavar="")
    for function, text in (
        (setup, "install everything he needs"),
        (start, "start him"),
        (stop, "stop him"),
        (restart, "stop and start him"),
        (status, "see what works and what's missing"),
        (key, "save your Claude API key"),
        (offline, "download the model he uses without internet"),
        (shortcut, "wake him, for a keyboard shortcut"),
    ):
        commands.add_parser(function.__name__, help=text).set_defaults(function=function)
    for function, name, options, text in (
        (connect, "account", ("calendar", "gmail"), "connect Google Calendar or GTBank's alert emails"),
        (login, "choice", ("on", "off"), "start him when you log in"),
        (say, "text", None, "say something aloud, to test his voice"),
    ):
        sub = commands.add_parser(function.__name__, help=text)
        sub.add_argument(name, choices=options)
        sub.set_defaults(function=function)
    arguments = vars(parser.parse_args())
    if not arguments:
        return parser.print_help()
    arguments.pop("function")(**arguments)


if __name__ == "__main__":
    main()

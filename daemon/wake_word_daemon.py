#!/usr/bin/env python3
"""
Gideon Wake Word Detection Daemon
Continuously listens for "Gideon" / "Hey Gideon" offline using Vosk.
Emits IPC events to Tauri via Unix domain socket and triggers /voice routing.
"""

import os
import time
import queue
import signal
import logging
import argparse
import subprocess
from pathlib import Path

from ipc import APP_SOCKET, AppConnection
from wake_word import SAMPLE_RATE, WakeWord

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [GIDEON WAKE] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("GideonWakeDaemon")

DEFAULT_MODEL_DIR = os.path.expanduser("~/.cache/vosk/vosk-model-small-en-us-0.15")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VOICE_SCRIPT = str(PROJECT_ROOT / "scripts" / "voice_route.sh")

COOLDOWN_SECONDS = 2.0

audio_queue = queue.Queue()
running = True

def signal_handler(signum, frame):
    global running
    logger.info("Termination signal received. Shutting down gracefully...")
    running = False

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

def play_wake_ack():
    """Plays subtle high-tech acoustic chime asynchronously upon wake word detection."""
    ack_path = PROJECT_ROOT / "wake_chime.wav"
    if ack_path.exists():
        try:
            subprocess.Popen(["paplay", str(ack_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            logger.info("Acoustic wake acknowledgement chime dispatched.")
        except Exception as e:
            logger.debug("Acoustic chime playback failed: %s", e)

def trigger_voice_routing(voice_script_path: str):
    """Executes the voice route script to pipe microphone input to transcription."""
    if os.path.exists(voice_script_path):
        try:
            subprocess.Popen(["bash", voice_script_path, "start"])
            logger.info("Voice routing script triggered: %s start", voice_script_path)
        except Exception as e:
            logger.error("Error executing voice route script: %s", e)
    else:
        logger.warning("Voice routing script not found at %s", voice_script_path)

def audio_callback(indata, frames, time_info, status):
    """Sounddevice input stream callback."""
    if status:
        logger.debug("Audio callback status: %s", status)
    audio_queue.put(bytes(indata))

def run_daemon(model_path: str, socket_path: str, voice_script: str, device=None):
    from vosk import Model, SetLogLevel
    import sounddevice as sd

    SetLogLevel(-1) # Quiet Vosk internal logging

    logger.info("Starting the wake word engine...")
    if not os.path.exists(model_path):
        logger.info("Model path %s not found. Attempting automatic download (en-us)...", model_path)
        model = Model(lang="en-us")
    else:
        model = Model(model_path)

    wake_word = WakeWord(model)
    app = AppConnection(socket_path)
    last_trigger_time = 0.0

    try:
        with sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=SAMPLE_RATE // 4,
            device=device,
            dtype="int16",
            channels=1,
            callback=audio_callback
        ):
            logger.info('Listening for "Gideon".')
            while running:
                try:
                    data = audio_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                event = wake_word.feed(data, speaking=os.path.exists("/tmp/gideon_is_speaking"))
                if event == "stop":
                    logger.info("Heard a stop word.")
                    subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "emergency_stop.sh")])
                elif event == "wake" and time.time() - last_trigger_time > COOLDOWN_SECONDS:
                    last_trigger_time = time.time()
                    logger.info("Heard the wake word.")
                    trigger_voice_routing(voice_script)
                    play_wake_ack()
                    app.send_event("wake_word")

    except Exception as e:
        logger.error("Audio stream failure: %s", e)
        raise

def main():
    parser = argparse.ArgumentParser(description="Gideon Background Wake Word Daemon")
    parser.add_argument("--model-path", default=DEFAULT_MODEL_DIR, help="Path to Vosk model")
    parser.add_argument("--socket-path", default=APP_SOCKET, help="Unix domain socket path")
    parser.add_argument("--voice-script", default=DEFAULT_VOICE_SCRIPT, help="Path to voice route script")
    parser.add_argument("--device", type=int, default=None, help="Audio input device index")

    args = parser.parse_args()

    run_daemon(args.model_path, args.socket_path, args.voice_script, args.device)

if __name__ == "__main__":
    main()

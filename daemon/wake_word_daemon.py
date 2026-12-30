#!/usr/bin/env python3
"""
Gideon Wake Word Detection Daemon
Continuously listens for "Gideon" / "Hey Gideon" offline using Vosk.
Emits IPC events to Tauri via Unix domain socket and triggers /voice routing.
"""

import os
import json
import time
import queue
import signal
import logging
import argparse
import subprocess
from pathlib import Path

from ipc import APP_SOCKET, AppConnection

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
    from vosk import Model, KaldiRecognizer, SetLogLevel
    import sounddevice as sd

    SetLogLevel(-1) # Quiet Vosk internal logging

    logger.info("Initializing Vosk wake word engine...")
    if not os.path.exists(model_path):
        logger.info("Model path %s not found. Attempting automatic download (en-us)...", model_path)
        model = Model(lang="en-us")
    else:
        model = Model(model_path)

    # Constrain grammar to wake words + stop directives + unk (avoiding single-phoneme ambiguities like halt)
    grammar = '["gideon", "hey gideon", "stop", "cancel", "quiet", "shut up", "gideon stop", "[unk]"]'
    samplerate = 16000
    recognizer = KaldiRecognizer(model, samplerate, grammar)
    recognizer.SetWords(False)

    logger.info("Wake & stop grammar loaded: 'gideon', 'hey gideon', 'stop', 'cancel', 'quiet', 'shut up', 'gideon stop'.")
    logger.info("Opening audio input stream at %d Hz...", samplerate)

    app = AppConnection(socket_path)
    cooldown_seconds = 2.0
    last_trigger_time = 0.0

    try:
        with sd.RawInputStream(
            samplerate=samplerate,
            blocksize=4000,
            device=device,
            dtype="int16",
            channels=1,
            callback=audio_callback
        ):
            logger.info("Gideon is listening. Standing by for wake directives, Sir.")
            while running:
                try:
                    data = audio_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                if recognizer.AcceptWaveform(data):
                    res = json.loads(recognizer.Result())
                    text = res.get("text", "").strip().lower()
                    if text in ("stop", "cancel", "quiet", "shut up", "gideon stop"):
                        logger.info(">>> STOP DIRECTIVE DETECTED (FULL UTTERANCE): '%s' <<<", text)
                        subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "emergency_stop.sh")])
                        recognizer.Reset()
                    elif text in ("gideon", "hey gideon"):
                        now = time.time()
                        if now - last_trigger_time > cooldown_seconds:
                            last_trigger_time = now
                            logger.info(">>> WAKE PHRASE DETECTED: '%s' <<<", text)
                            trigger_voice_routing(voice_script)
                            play_wake_ack()
                            app.send_event("wake_word", {"phrase": text})
                        else:
                            logger.debug("Wake phrase '%s' ignored due to cooldown.", text)
                else:
                    # Check partial result only for clear, multi-word or unambiguous phrases
                    # NEVER trigger on 1-syllable partial tokens (like 'stop' which triggers on 's' in 'Sir' or 'systems')
                    if not os.path.exists("/tmp/gideon_is_speaking"):
                        partial = json.loads(recognizer.PartialResult())
                        partial_text = partial.get("partial", "").strip().lower()
                        if partial_text in ("shut up", "gideon stop"):
                            logger.info(">>> STOP DIRECTIVE DETECTED (PARTIAL): '%s' <<<", partial_text)
                            recognizer.Reset()
                            subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "emergency_stop.sh")])
                        elif partial_text in ("gideon", "hey gideon"):
                            now = time.time()
                            if now - last_trigger_time > cooldown_seconds:
                                last_trigger_time = now
                                logger.info(">>> WAKE PHRASE DETECTED (PARTIAL): '%s' <<<", partial_text)
                                recognizer.Reset()
                                trigger_voice_routing(voice_script)
                                play_wake_ack()
                                app.send_event("wake_word", {"phrase": partial_text})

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

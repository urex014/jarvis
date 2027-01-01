#!/usr/bin/env python3
"""
Gideon Real-Time Speech-to-Text (STT) Transcription Service
Pipes raw microphone audio (PipeWire FIFO or direct capture) into a local
low-latency model (Vosk) or cloud API (Deepgram), streaming tokens to Tauri.
"""

import os
import json
import time
import socket
import signal
import logging
import argparse
import re
import subprocess
from pathlib import Path

from ipc import AGENT_SOCKET, APP_SOCKET, AppConnection
from wake_word import STOPS

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [GIDEON STT] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("GideonSTT")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL_DIR = os.path.expanduser("~/.cache/vosk/vosk-model-small-en-us-0.15")
RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
DEFAULT_AUDIO_FIFO = os.path.join(RUNTIME_DIR, "gideon_audio_stream.raw")

running = True

def signal_handler(signum, frame):
    global running
    logger.info("Termination signal received. Shutting down STT service...")
    running = False

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

def run_vosk_fifo_stream(model_path: str, fifo_path: str, ipc: AppConnection):
    """Reads raw 16kHz PCM from FIFO and streams transcribed tokens to Tauri."""
    global running
    from vosk import Model, KaldiRecognizer, SetLogLevel
    SetLogLevel(-1)

    logger.info("Loading Vosk STT acoustic model from %s...", model_path)
    if not os.path.exists(model_path):
        model = Model(lang="en-us")
    else:
        model = Model(model_path)

    recognizer = KaldiRecognizer(model, 16000)
    recognizer.SetWords(True)
    recognizer.SetPartialWords(True)

    logger.info("Awaiting audio feed on FIFO: %s", fifo_path)
    ipc.send_event("stt_state", {"state": "listening"})

    chunk_size = 4000 # 250ms at 16kHz S16_LE (2 bytes per sample)

    session_start_time = time.time()
    MAX_TURN_SECONDS = 7.0
    last_partial = ""
    last_partial_time = 0.0

    def commit_prompt(final_text: str, result_meta: list = None) -> bool:
        global running
        if not final_text:
            return False

        # Only when it's all they said, so "cancel the dentist reminder" still reaches the agent.
        if re.sub(r"^(hey )?gideon ", "", final_text.lower()) in STOPS:
            logger.info(">>> STOP DIRECTIVE DETECTED VIA STT: '%s' <<<", final_text)
            subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "emergency_stop.sh")])
            subprocess.Popen(["bash", str(PROJECT_ROOT / "scripts" / "voice_route.sh"), "stop"])
            running = False
            return True

        if os.path.exists("/tmp/gideon_is_speaking"):
            logger.debug("TTS active; discarding speaker acoustic feedback: '%s'", final_text)
            return False

        ipc.send_event("stt_final", {
            "text": final_text,
            "result": result_meta or []
        })

        clean_prompt = re.sub(r'^(hey\s+)?gideon\s*,?\s*', '', final_text, flags=re.IGNORECASE).strip()
        words = clean_prompt.split()
        is_noise = len(words) == 0 or (len(words) == 1 and (
            len(clean_prompt) <= 2 or clean_prompt.lower() in (
                "ha", "huh", "um", "ah", "the", "a", "oh", "er", "m", "mm", "hmm", "is", "but", "one", "uni", "cool", "yeah", "hey", "hi", "so", "like"
            )
        ) and clean_prompt.lower() not in ("stop", "time", "date", "status", "help", "clear"))

        if clean_prompt and not is_noise:
            logger.info("Directive accepted: '%s'. Dispatching prompt and stopping microphone capture.", clean_prompt)
            ipc.send_event("command_handoff", {
                "prompt": clean_prompt,
                "source": "speech_silence_threshold"
            })
            ipc.send_event("stt_state", {"state": "idle"})
            if os.path.exists(AGENT_SOCKET):
                try:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as agent_sock:
                        agent_sock.settimeout(1.0)
                        agent_sock.connect(AGENT_SOCKET)
                        agent_sock.sendall((json.dumps({"action": "prompt", "prompt": clean_prompt}) + "\n").encode("utf-8"))
                        logger.info("Dispatched prompt to agent socket: '%s'", clean_prompt)
                except Exception as err:
                    logger.debug("Could not handoff to agent socket: %s", err)

            subprocess.Popen(["bash", str(PROJECT_ROOT / "scripts" / "voice_route.sh"), "stop"])
            running = False
            return True
        return False

    while running:
        if not os.path.exists(fifo_path):
            time.sleep(0.1)
            if time.time() - session_start_time > MAX_TURN_SECONDS:
                break
            continue

        try:
            with open(fifo_path, "rb") as fifo:
                logger.info("Connected to audio stream buffer.")
                while running:
                    # Overall turn timeout
                    if time.time() - session_start_time > MAX_TURN_SECONDS:
                        logger.info("Turn duration exceeded (%.1fs). Shutting down microphone capture.", MAX_TURN_SECONDS)
                        subprocess.Popen(["bash", str(PROJECT_ROOT / "scripts" / "voice_route.sh"), "stop"])
                        running = False
                        break

                    # Fast silence auto-commit: only if user spoke a meaningful phrase (>=2 words or known command)
                    if last_partial and (time.time() - last_partial_time >= 0.9):
                        clean_partial = re.sub(r'^(hey\s+)?gideon\s*,?\s*', '', last_partial, flags=re.IGNORECASE).strip()
                        partial_words = clean_partial.split()
                        if len(partial_words) >= 2 or clean_partial.lower() in ("time", "status", "help", "date", "stop"):
                            logger.info("Fast silence threshold reached (0.9s). Finalizing prompt '%s'...", last_partial)
                            res = json.loads(recognizer.FinalResult())
                            final_candidate = res.get("text", "").strip() or last_partial
                            if commit_prompt(final_candidate, res.get("result", [])):
                                break
                            last_partial = ""

                    data = fifo.read(chunk_size)
                    if not data:
                        time.sleep(0.04)
                        continue

                    if recognizer.AcceptWaveform(data):
                        res = json.loads(recognizer.Result())
                        final_text = res.get("text", "").strip()
                        if final_text:
                            logger.info("[STT FINAL] %s", final_text)
                            if commit_prompt(final_text, res.get("result", [])):
                                break
                            last_partial = ""
                    else:
                        partial_res = json.loads(recognizer.PartialResult())
                        partial_text = partial_res.get("partial", "").strip()
                        if partial_text:
                            # Immediate stop check on unambiguous multi-word partial phrases
                            if re.search(r'\b(shut up|gideon stop)\b', partial_text, re.IGNORECASE):
                                logger.info(">>> STOP DIRECTIVE DETECTED (PARTIAL): '%s' <<<", partial_text)
                                subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "emergency_stop.sh")])
                                subprocess.Popen(["bash", str(PROJECT_ROOT / "scripts" / "voice_route.sh"), "stop"])
                                running = False
                                break

                            # Discard partial tokens while TTS is playing
                            if os.path.exists("/tmp/gideon_is_speaking"):
                                continue

                            if partial_text != last_partial:
                                last_partial = partial_text
                                last_partial_time = time.time()
                                logger.debug("[STT PARTIAL] %s", partial_text)
                                ipc.send_event("stt_partial", {
                                    "text": partial_text,
                                    "partial_result": partial_res.get("partial_result", [])
                                })

        except Exception as e:
            if running:
                logger.warning("Audio stream disconnected (%s). Reconnecting...", e)
                time.sleep(0.5)

    ipc.send_event("stt_state", {"state": "idle"})
    ipc.close()

def main():
    parser = argparse.ArgumentParser(description="Gideon Real-Time Speech-to-Text Transcription Service")
    parser.add_argument("--model-path", default=DEFAULT_MODEL_DIR, help="Path to Vosk model")
    parser.add_argument("--fifo-path", default=DEFAULT_AUDIO_FIFO, help="Path to audio FIFO stream")
    parser.add_argument("--socket-path", default=APP_SOCKET, help="Unix domain socket path for Tauri")

    args = parser.parse_args()

    ipc = AppConnection(args.socket_path)

    run_vosk_fifo_stream(args.model_path, args.fifo_path, ipc)

if __name__ == "__main__":
    main()

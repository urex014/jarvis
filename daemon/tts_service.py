#!/usr/bin/env python3
"""
Gideon Voice Synthesis (TTS) & Playback Service
Synthesizes speech using local Piper (British model) or ElevenLabs API,
emits real-time state telemetry to Tauri, and plays audio through system speakers.
"""

import os
import json
import time
import logging
import argparse
import subprocess
from pathlib import Path

from ipc import APP_SOCKET, AppConnection

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [GIDEON TTS] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("GideonTTS")

DEFAULT_PIPER_MODEL = os.path.expanduser("~/.cache/piper/en_GB-alan-medium.onnx")
OUTPUT_WAV = "/tmp/gideon_tts_output.wav"
PROJECT_DIR = Path(__file__).resolve().parent.parent
PIPER_BIN = PROJECT_DIR / ".venv" / "bin" / "piper"

def clean_text_for_speech(raw_text: str, max_sentences: int = 2, max_words: int = 30) -> str:
    """Strips markdown and limits output to at most 1-2 concise sentences for speech."""
    import re
    # Remove code blocks
    text = re.sub(r"```[\s\S]*?```", "", raw_text)
    # Remove inline code
    text = re.sub(r"`([^`]+)`", r"\1", text)
    # Remove markdown links, keep label
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)
    # Say "500 naira" for "₦500", because voices don't know every sign
    for sign, name in (("₦", "naira"), ("£", "pounds"), ("€", "euros"), (r"\$", "dollars"), ("₹", "rupees"), ("₵", "cedis")):
        text = re.sub(
            rf"{sign} ?(\d[\d,]*(?:\.\d+)?)( ?(?:k|m|thousand|million|billion)\b)?",
            lambda m, name=name: f"{m[1]}{(m[2] or '').replace('k', ' thousand')} {name}", text
        )
    # Remove special characters / markdown headers
    text = re.sub(r"[#*_~>|]", " ", text)
    # Collapse multiple whitespaces
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""

    # Split into sentences using punctuation boundaries (. ! ?)
    sentence_matches = re.split(r'(?<=[.!?])\s+', text)
    selected_sentences = []
    word_count = 0

    for s in sentence_matches:
        s = s.strip()
        if not s:
            continue
        words = s.split()
        if not selected_sentences or (len(selected_sentences) < max_sentences and word_count + len(words) <= max_words):
            selected_sentences.append(s)
            word_count += len(words)
        else:
            break

    result = " ".join(selected_sentences).strip()
    if result and result[-1] not in ".!?":
        result += "."
    return result

def synthesize_with_elevenlabs(text: str, output_path: str, api_key: str) -> bool:
    """Synthesizes speech using ElevenLabs API with British voice."""
    import urllib.request
    logger.info("Attempting ElevenLabs synthesis with British voice...")
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb") # George / British
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    
    headers = {
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
        "xi-api-key": api_key
    }
    payload = {
        "text": text,
        "model_id": "eleven_monolingual_v1",
        "voice_settings": {
            "stability": 0.55,
            "similarity_boost": 0.8
        }
    }

    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=10) as response:
            with open(output_path, "wb") as f:
                f.write(response.read())
        logger.info("ElevenLabs audio saved to %s", output_path)
        return True
    except Exception as e:
        logger.warning("ElevenLabs request failed (%s). Falling back to local Piper...", e)
        return False

def play_audio(audio_path: str):
    """Plays audio through system speakers via paplay (primary PipeWire/Pulse player)."""
    player = "paplay"
    if subprocess.run(["which", player], capture_output=True).returncode != 0:
        player = "pw-play"

    logger.info("Playing audio via %s...", player)
    try:
        proc = subprocess.run([player, audio_path], capture_output=True)
        if proc.returncode != 0:
            logger.info("%s terminated (exit code %d).", player, proc.returncode)
            return False
        return True
    except Exception as e:
        logger.warning("Audio playback error: %s", e)
        return False

def stream_piper_speech(text: str, model_path: str) -> bool:
    """Streams raw PCM from Piper directly into audio player for sub-second vocal onset."""
    piper_bin = str(PIPER_BIN) if PIPER_BIN.exists() else "piper"
    if not os.path.exists(model_path):
        logger.error("Piper model not found: %s", model_path)
        return False

    player_cmd = ["aplay", "-r", "22050", "-f", "S16_LE", "-t", "raw", "-q"]
    if subprocess.run(["which", "aplay"], capture_output=True).returncode != 0:
        player_cmd = ["paplay", "--raw", "--rate=22050", "--channels=1", "--format=s16le"]

    logger.info("Engaging direct Piper audio stream via %s...", player_cmd[0])
    try:
        piper_proc = subprocess.Popen(
            [piper_bin, "--model", model_path, "--output-raw"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL
        )
        player_proc = subprocess.Popen(
            player_cmd,
            stdin=piper_proc.stdout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        piper_proc.stdin.write((text + "\n").encode("utf-8"))
        piper_proc.stdin.close()
        piper_proc.stdout.close()

        piper_proc.wait(timeout=15)
        player_proc.wait(timeout=25)
        return player_proc.returncode == 0
    except Exception as e:
        logger.warning("Direct streaming playback error: %s", e)
        return False

def speak_text(text: str, socket_path: str = APP_SOCKET, model_path: str = DEFAULT_PIPER_MODEL, local: bool = False):
    """Coordinates the full TTS synthesis, status dispatch, and playback cycle."""
    clean_text = clean_text_for_speech(text)
    if not clean_text:
        logger.info("No pronounceable text to speak.")
        return

    logger.info("Speaking %d characters.", len(clean_text))

    app = AppConnection(socket_path)
    speaking_flag = "/tmp/gideon_is_speaking"
    try:
        with open(speaking_flag, "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

    try:
        # Notify UI of active speech state: [Speaking...]
        app.send_event("tts_state", {
            "state": "speaking",
            "text": clean_text
        })

        api_key = None if local else os.environ.get("ELEVENLABS_API_KEY")
        if api_key and synthesize_with_elevenlabs(clean_text, OUTPUT_WAV, api_key):
            play_audio(OUTPUT_WAV)
        else:
            # High-speed direct PCM streaming via Piper
            stream_piper_speech(clean_text, model_path)

    finally:
        # Echo dampening cooldown: allows room reverberation to decay
        time.sleep(0.4)
        if os.path.exists(speaking_flag):
            try:
                os.remove(speaking_flag)
            except Exception:
                pass

    # Notify UI that audio playback has finished -> triggers auto-hide logic
    logger.info("Audio playback complete. Emitting finished event to initiate auto-hide timer.")
    app.send_event("tts_state", {
        "state": "finished",
        "text": clean_text
    })

def main():
    parser = argparse.ArgumentParser(description="Gideon Text-to-Speech Engine & Playback")
    parser.add_argument("text", nargs="?", default="Testing, testing. Yes, I can talk. Try to contain yourself.", help="Text to speak")
    parser.add_argument("--socket-path", default=APP_SOCKET, help="Tauri Unix domain socket path")
    parser.add_argument("--model-path", default=DEFAULT_PIPER_MODEL, help="Path to Piper ONNX model")

    parser.add_argument("--local", action="store_true", help="Never send the text to an online voice")
    args = parser.parse_args()

    speak_text(args.text, args.socket_path, args.model_path, args.local)

if __name__ == "__main__":
    main()

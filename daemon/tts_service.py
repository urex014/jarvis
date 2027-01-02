"""Says something aloud, with a voice on this computer or ElevenLabs. The agent runs this, and stops it to be quiet.

It prints "playing" when the sound starts.
"""

import argparse
import json
import logging
import os
import re
import urllib.request

from paths import VOICE, command

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [VOICE] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("GideonVoice")

ELEVENLABS_RATE = 22050


def _spoken_time(time: re.Match) -> str:
    hour, minutes = int(time[1]), time[2]
    return f"{hour % 12 or 12}{'' if minutes == '00' else f':{minutes}'} {'AM' if hour < 12 else 'PM'}"


def clean_text_for_speech(raw_text: str, max_sentences: int = 2, max_words: int = 30) -> str:
    """Strips markdown and limits output to at most 1-2 concise sentences for speech."""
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
    # Say "9 AM" for "09:00"
    text = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b(?!:| ?[ap]\.?m)", _spoken_time, text, flags=re.IGNORECASE)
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


def from_elevenlabs(text: str, api_key: str) -> bytes | None:
    voice = os.environ.get("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")  # George, British
    request = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=pcm_{ELEVENLABS_RATE}",
        data=json.dumps({"text": text, "model_id": "eleven_multilingual_v2"}).encode(),
        headers={"Content-Type": "application/json", "xi-api-key": api_key},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.read()
    except OSError as e:
        logger.warning("ElevenLabs didn't answer (%s). Using the voice on this computer.", e)
        return None


def from_this_computer(text: str):
    """Yields the sample rate and audio, a sentence at a time."""
    from piper_tts import PiperVoice

    for chunk in PiperVoice.load(VOICE).synthesize(text):
        yield chunk.sample_rate, chunk.audio_int16_bytes


def play(sounds):
    import sounddevice

    speaker = None
    for rate, audio in sounds:
        if not speaker:
            speaker = sounddevice.RawOutputStream(samplerate=rate, channels=1, dtype="int16")
            speaker.start()
            print("playing", flush=True)
        speaker.write(audio)
    if speaker:
        speaker.stop()  # waits for the end


def speak(text: str, local: bool = False):
    text = clean_text_for_speech(text)
    if not text:
        return
    key = None if local else os.environ.get("ELEVENLABS_API_KEY")
    if key and (audio := from_elevenlabs(text, key)):
        play([(ELEVENLABS_RATE, audio)])
    elif VOICE.exists():
        play(from_this_computer(text))
    else:
        raise SystemExit(f"The voice is missing. Run {command('setup')}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Says something aloud")
    parser.add_argument("text", nargs="?", default="Testing, testing. Yes, I can talk. Try to contain yourself.")
    parser.add_argument("--local", action="store_true", help="Never send the text to an online voice")
    args = parser.parse_args()
    speak(args.text, args.local)

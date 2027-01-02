"""Gideon's ears: the microphone and everything that needs it. `hearing.py` runs this.

Nothing it hears is saved, and only finished requests are passed on. It takes one command per line: listen, cancel,
speaking or quiet. It sends one event per line, and ends when nobody is left to take them.
"""

import json
import logging
import queue
import sys
import threading
import wave

from listening import Listener
from paths import PROJECT, SPEECH_MODEL, command
from wake_word import SAMPLE_RATE

ECHO = 2  # blocks after Gideon stops talking that are still his voice
SILENT_FOR = 5.0  # seconds without any audio mean the microphone is gone

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [EARS] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("GideonEars")


class Broken(Exception):
    """Why he can't hear, in words for the user."""


def send(event: dict):
    print(json.dumps(event), flush=True)


def listen():
    try:
        import sounddevice
    except OSError as e:
        raise Broken("I can't hear you, because PortAudio is missing. On Ubuntu, run: sudo apt install libportaudio2") from e
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    if not SPEECH_MODEL.exists():
        raise Broken(f"I can't hear you yet. Run {command('setup')} to download what I need for that.")
    listener = Listener(Model(str(SPEECH_MODEL)))

    # Commands and audio share one queue, so they're handled in order.
    inbox: queue.Queue = queue.Queue()

    def read_commands():
        for line in sys.stdin:
            inbox.put(line.strip())
        inbox.put(None)

    try:
        microphone = sounddevice.RawInputStream(
            samplerate=SAMPLE_RATE, blocksize=SAMPLE_RATE // 4, dtype="int16", channels=1,
            callback=lambda data, *_: inbox.put(bytes(data)),
        )
        microphone.start()
    except sounddevice.PortAudioError as e:
        logger.error("%s", e)
        raise Broken("I can't hear you. Check that a microphone is connected and that I'm allowed to use it.") from e

    threading.Thread(target=read_commands, daemon=True).start()
    send({"event": "ready"})
    logger.info('Listening for "Gideon".')
    speaking, echo = False, 0
    while True:
        try:
            item = inbox.get(timeout=SILENT_FOR)
        except queue.Empty:
            raise Broken("My microphone stopped working. Is it still connected?") from None
        if item is None:
            return
        if isinstance(item, str):
            if item == "listen":
                events = listener.start()
            else:
                events = []
                if item == "cancel":
                    listener.cancel()
                elif item in ("speaking", "quiet"):
                    speaking, echo = item == "speaking", ECHO
        else:
            events = listener.feed(item, speaking or echo > 0)
            echo = max(0, echo - 1)
        for event in events:
            if event["event"] == "wake":
                logger.info("Heard the wake word.")
                chime(sounddevice)
            send(event)


def chime(sounddevice):
    try:
        import numpy

        with wave.open(str(PROJECT / "wake_chime.wav")) as sound:
            samples = numpy.frombuffer(sound.readframes(-1), dtype=f"int{sound.getsampwidth() * 8}")
            sounddevice.play(samples.reshape(-1, sound.getnchannels()), sound.getframerate())
    except Exception as e:
        logger.warning("Couldn't play the chime: %s", e)


if __name__ == "__main__":
    try:
        listen()
    except Broken as e:
        send({"event": "broken", "reason": str(e)})
        sys.exit(1)
    except (KeyboardInterrupt, BrokenPipeError):
        pass

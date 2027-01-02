"""Turns microphone audio into requests: waits for "Gideon", then writes down what's said until they're done."""

import json
import re

from wake_word import SAMPLE_RATE, STOPS, WakeWord

NOTHING_SAID = 7.0  # seconds to wait for someone to start
LONGEST = 45.0
# How long a silence means they're done. People stop to think in the middle of a sentence, so wait longer there.
PAUSE = 1.25
LONG_PAUSE = 2.5
UNFINISHED = re.compile(
    r"\b(a|an|the|to|and|or|but|so|because|if|when|that|of|for|from|with|at|on|in|by|about|my|your|his|her|our|their|"
    r"is|are|was|i|i'm|um|uh|er|remind me|set|open|search|buy|get|call|tell|ask|send|pay|add|find|like|than|until|every)$"
)
FILLERS = {"", "ha", "huh", "um", "ah", "the", "a", "oh", "er", "m", "mm", "hmm", "is", "but", "uni", "hey", "so", "like"}


class Listener:
    """Feed it audio in blocks of about a quarter of a second. Each call returns what happened, as events."""

    def __init__(self, model):
        from vosk import KaldiRecognizer

        self.wake_word = WakeWord(model)
        self.recognizer = KaldiRecognizer(model, SAMPLE_RATE)
        self.active = False

    def start(self, audio: bytes = b"") -> list[dict]:
        """Starts writing down. `audio` is what they said since "Gideon", in case they didn't wait."""
        self.recognizer.Reset()
        self.active = True
        self.finished: list[str] = []
        self.shown = ""
        self.time = self.changed = 0.0
        return [{"event": "listening"}, *(self._write(audio) if audio else [])]

    def cancel(self):
        self.active = False

    def feed(self, audio: bytes, speaking: bool = False) -> list[dict]:
        if self.active:
            return self._write(audio)
        heard = self.wake_word.feed(audio, speaking)
        if heard == "wake":
            return [{"event": "wake"}, *self.start(self.wake_word.after)]
        return [{"event": "stop"}] if heard == "stop" else []

    def _write(self, audio: bytes) -> list[dict]:
        self.time += len(audio) / 2 / SAMPLE_RATE
        if self.recognizer.AcceptWaveform(audio):
            # Vosk ends a piece at any short silence, so this isn't the end of the request.
            self.finished.append(json.loads(self.recognizer.Result())["text"])
            partial = ""
        else:
            partial = json.loads(self.recognizer.PartialResult())["partial"]
        text = _clean(" ".join([*self.finished, partial]))
        events = []
        if text != self.shown:
            self.shown, self.changed = text, self.time
            events = [{"event": "partial", "text": text}]
        if text in FILLERS:
            if self.time >= NOTHING_SAID:
                self.active = False
                events.append({"event": "nothing"})
            return events
        silence = self.time - self.changed
        if silence < (LONG_PAUSE if UNFINISHED.search(text) else PAUSE) and self.time < LONGEST:
            return events
        self.active = False
        text = _clean(" ".join([*self.finished, json.loads(self.recognizer.FinalResult())["text"]])) or text
        # Only when it's all they said, so "cancel the dentist reminder" is still a request.
        return [*events, {"event": "stop"} if text in STOPS else {"event": "request", "text": text}]


def _clean(text: str) -> str:
    return re.sub(r"^(hey )?gideon\b ?", "", " ".join(text.split()))

"""Spots "Gideon" and stop words in microphone audio, offline with Vosk."""

import json
from collections import deque

SAMPLE_RATE = 16000
NAMES = ("gideon", "hey gideon")
STOPS = ("stop", "cancel", "quiet", "shut up", "gideon stop")
# Safe to act on before the person pauses. "Stop" isn't, because it could start a sentence.
CLEAR_STOPS = ("shut up", "gideon stop")

# The recogniser picks the closest of the words it knows. If those are only the ones above, almost any talking
# turns into "Gideon", so it also gets ordinary words to choose from. Some are left out
# because "Gideon" gets mistaken for them, such as "did", "even", "then" and "the".
ORDINARY_WORDS = """
of and to a in is you that it he was for on are as with his i at be this have from or one had by word but not what all
were we when your can said use each which she do how their if will up other about out many them these so some her
would make like him into time has look two more go see no way could people my first been call who its now find long
down get come made may part good new take only little work know place year live me back give most very after thing our
just name sentence man think say great where help through much before line right too mean old same tell boy follow
came want show also around three small set put end does another well large must big such because turn here why ask
went men read need land different home us move try kind hand again change off play air away animal house point page
letter mother answer found
""".split()


class WakeWord:
    """Feed it audio in blocks of about a quarter of a second."""

    def __init__(self, model):
        from vosk import KaldiRecognizer

        words = [*ORDINARY_WORDS, *NAMES, *STOPS, "[unk]"]
        self._recognizer = KaldiRecognizer(model, SAMPLE_RATE, json.dumps(words))
        self._checker = KaldiRecognizer(model, SAMPLE_RATE, json.dumps(words))
        self._checker.SetWords(True)
        self._recent = deque(maxlen=9)
        self.after = b""  # what came after the name, when it was heard
        self._heard_name = False

    def feed(self, audio: bytes, speaking: bool = False) -> str | None:
        """Returns "wake" or "stop" when it hears one. While Gideon is `speaking`, only whole phrases count."""
        self._recent.append(audio)
        if self._recognizer.AcceptWaveform(audio):
            text = json.loads(self._recognizer.Result())["text"]
            heard_name, self._heard_name = self._heard_name, False
            if text in STOPS:
                return "stop"
            return "wake" if (text in NAMES or (_starts_with_name(text) and heard_name)) and self._is_sure() else None

        text = json.loads(self._recognizer.PartialResult())["partial"]
        if speaking:
            self._heard_name = False
            return None
        if text in CLEAR_STOPS:
            return self._reset("stop")
        # The first guess is often wrong, so it must still think so a block later.
        heard_name, self._heard_name = self._heard_name, _starts_with_name(text)
        return self._reset("wake") if heard_name and self._heard_name and self._is_sure() else None

    def _is_sure(self) -> bool:
        """Listens to the last two seconds again. Hearing them in one go corrects most mistakes."""
        audio = b"".join(self._recent)
        self._checker.Reset()
        self._checker.AcceptWaveform(audio)
        words = json.loads(self._checker.FinalResult()).get("result", [])
        name = next((w for w in reversed(words) if w["word"] == "gideon"), None)
        if name:
            # Words run together, so keep a tenth of a second of the name. Otherwise the next word loses its start.
            self.after = audio[max(0, int((name["end"] - 0.1) * SAMPLE_RATE)) * 2:]
        return name is not None

    def _reset(self, event: str) -> str:
        self._recognizer.Reset()
        self._heard_name = False
        self._recent.clear()
        return event


def _starts_with_name(text: str) -> bool:
    return any(f"{text} ".startswith(f"{name} ") for name in NAMES)

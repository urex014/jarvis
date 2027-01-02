import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "daemon"))

from wake_word import WakeWord


class Recognizer:
    """Stands in for Vosk. Each block of "audio" is the text it hears so far, with a full stop at a pause."""

    second_opinion = "gideon"

    def __init__(self, *_):
        self.text = ""

    def AcceptWaveform(self, audio):
        self.text = audio.decode()
        return self.text.endswith(".")

    def Result(self):
        return json.dumps({"text": self.text[:-1]})

    def FinalResult(self):
        words = Recognizer.second_opinion.split()
        return json.dumps({"result": [{"word": word, "end": 0.5 * (n + 1)} for n, word in enumerate(words)]})

    def SetWords(self, on):
        pass

    def PartialResult(self):
        return json.dumps({"partial": self.text})

    def Reset(self):
        self.text = ""


class WakeWordTest(unittest.TestCase):
    def hear(self, *blocks, speaking=False):
        with mock.patch.dict(sys.modules, vosk=types.SimpleNamespace(KaldiRecognizer=Recognizer)):
            wake_word = WakeWord(None)
        return [event for block in blocks if (event := wake_word.feed(block.encode(), speaking))]

    def test_wakes_once_it_is_sure(self):
        self.assertEqual(self.hear("hey", "hey gideon", "hey gideon"), ["wake"])
        self.assertEqual(self.hear("gideon", "gideon what", "gideon what time"), ["wake"])
        self.assertEqual(self.hear("gideon."), ["wake"])

    def test_a_first_guess_is_not_enough(self):
        self.assertEqual(self.hear("gideon", "get in", "get in the car."), [])
        self.assertEqual(self.hear("gideon", "get in", "gideon", "get in."), [])

    def test_listens_again_before_waking(self):
        with mock.patch.object(Recognizer, "second_opinion", "get in"):
            self.assertEqual(self.hear("gideon", "gideon", "gideon."), [])

    def test_name_inside_a_sentence(self):
        self.assertEqual(self.hear("my friend gideon", "my friend gideon came", "my friend gideon came."), [])

    def test_stops(self):
        self.assertEqual(self.hear("stop", "stop."), ["stop"])
        self.assertEqual(self.hear("shut up"), ["stop"])
        self.assertEqual(self.hear("stop", "stop the", "stop the car."), [])

    def test_while_speaking(self):
        self.assertEqual(self.hear("gideon", "gideon said", "gideon said no.", speaking=True), [])
        self.assertEqual(self.hear("shut up", "stop.", speaking=True), ["stop"])


if __name__ == "__main__":
    unittest.main()

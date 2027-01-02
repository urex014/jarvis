"""Writing down requests, and the connection to the notch. Run with: python -m unittest discover tests"""

import asyncio
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))

import ipc
from listening import Listener

BLOCK = b"\0" * 8000  # a quarter of a second


class FakeRecognizer:
    """Plays back a script: a string is what Vosk thinks so far, and a tuple is a piece it has finished."""

    script: list = []

    def __init__(self, *args):
        self.now = ""

    def SetWords(self, on):
        pass

    def Reset(self):
        self.now = ""

    def AcceptWaveform(self, audio):
        step = self.script.pop(0) if self.script else self.now
        finished = isinstance(step, tuple)
        self.now = step[0] if finished else step
        return finished

    def Result(self):
        text, self.now = self.now, ""
        return json.dumps({"text": text})

    def PartialResult(self):
        return json.dumps({"partial": self.now})

    def FinalResult(self):
        return self.Result()


class ListenerTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(sys.modules, vosk=types.SimpleNamespace(KaldiRecognizer=FakeRecognizer))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.listener = Listener(None)

    def hear(self, *script, blocks=40):
        """What comes of it, apart from partial text, and how many seconds it took."""
        FakeRecognizer.script = list(script)
        self.listener.start()
        for n in range(1, blocks + 1):
            for event in self.listener.feed(BLOCK):
                if event["event"] != "partial":
                    return event, n / 4
        return None, blocks / 4

    def test_waits_for_the_whole_request(self):
        # Vosk finishes a piece at the breath, and they carry on.
        event, _ = self.hear("i need", ("i need rice",), "", "", "remind me at six", ("remind me at six to leave",))
        self.assertEqual(event, {"event": "request", "text": "i need rice remind me at six to leave"})

    def test_waits_longer_in_the_middle_of_a_sentence(self):
        event, _ = self.hear(("remind me to",), *[""] * 8, "buy rice")
        self.assertEqual(event["text"], "remind me to buy rice")
        self.assertLess(self.hear("what time is it")[1], 1.8)

    def test_removes_his_name_and_ignores_noise(self):
        self.assertEqual(self.hear("hey gideon what time is it")[0]["text"], "what time is it")
        self.assertEqual(self.hear("huh"), ({"event": "nothing"}, 7.0))
        self.assertEqual(self.hear("gideon", ("gideon",)), ({"event": "nothing"}, 7.0))

    def test_stop_only_when_it_is_all_they_said(self):
        self.assertEqual(self.hear("cancel")[0], {"event": "stop"})
        self.assertEqual(self.hear("cancel the dentist")[0]["event"], "request")

    def test_keeps_what_was_said_when_it_goes_on_too_long(self):
        event, seconds = self.hear(*[("word",)] * 400, blocks=400)
        self.assertEqual((event["event"], seconds), ("request", 45.0))


class ConnectionTest(unittest.TestCase):
    def test_only_takes_requests_that_know_the_secret(self):
        async def run(address):
            got = []
            server = await ipc.serve(address, got.append)
            self.assertEqual(address.stat().st_mode & 0o77 if sys.platform != "win32" else 0, 0)
            port = json.loads(address.read_text())["port"]
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b'POST / HTTP/1.1\r\n\r\n{"action": "prompt"}\n')
            self.assertTrue(await asyncio.to_thread(ipc.is_running, address))
            self.assertTrue(await asyncio.to_thread(ipc.send, address, {"action": "stop"}))
            await asyncio.sleep(0.1)
            writer.close()
            server.close()
            return got

        with tempfile.TemporaryDirectory() as folder:
            address = Path(folder) / "run" / "agent.json"
            self.assertFalse(ipc.is_running(address))
            self.assertEqual(asyncio.run(run(address)), [{"action": "stop"}])
            self.assertFalse(ipc.send(address, {}))


if __name__ == "__main__":
    unittest.main()

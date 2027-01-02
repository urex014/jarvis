"""Keeps Gideon's ears (`ears.py`) running, and passes on what they hear."""

import asyncio
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path

RESTART_AFTER = 5  # seconds

logger = logging.getLogger("GideonHearing")


class Hearing:
    def __init__(self, on_event: Callable[[dict], None]):
        self.on_event = on_event
        self.listening = False
        self.problem = ""
        self.ears: asyncio.subprocess.Process | None = None

    async def run(self):
        while True:
            try:
                self.ears = await asyncio.create_subprocess_exec(
                    sys.executable, str(Path(__file__).with_name("ears.py")),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                )
                while line := await self.ears.stdout.readline():
                    self._heard(json.loads(line))
                await self.ears.wait()
                if self.listening:
                    self._heard({"event": "nothing"})
            except asyncio.CancelledError:
                if self.ears and self.ears.returncode is None:
                    self.ears.kill()
                raise
            except Exception:
                logger.exception("Lost the ears")
            await asyncio.sleep(RESTART_AFTER)

    def _heard(self, event: dict):
        kind = event["event"]
        if kind == "broken":
            # Say it once, not on every attempt.
            if event["reason"] == self.problem:
                return
            self.problem = event["reason"]
        elif kind == "ready":
            self.problem = ""
        elif kind != "partial":
            self.listening = kind in ("wake", "listening")
        self.on_event(event)

    def tell(self, command: str):
        """listen, cancel, speaking or quiet."""
        if command == "cancel":
            self.listening = False
        if self.ears and self.ears.returncode is None:
            try:
                self.ears.stdin.write(f"{command}\n".encode())
            except OSError as e:
                logger.warning("The ears didn't take a command: %s", e)

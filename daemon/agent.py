#!/usr/bin/env python3
"""
Gideon agent
Takes prompts from the notch and transcription, asks the online model or the
offline one if that can't be reached, and streams the reply back and to speech.
"""

import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from ipc import AGENT_SOCKET, APP_SOCKET, AppConnection
from models import ModelError, Unreachable, ask_offline, ask_online

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [GIDEON AGENT] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("GideonAgent")

SPEAKING_FLAG = Path("/tmp/gideon_is_speaking")

# Follow-up questions work within one conversation, which ends after a quiet spell.
MAX_TURNS = 10
FORGET_AFTER_SECONDS = 10 * 60


class Agent:
    def __init__(self, app: AppConnection):
        self.app = app
        self.history: list[dict] = []
        self.last_used = 0.0
        self.task: asyncio.Task | None = None
        self.speech: asyncio.subprocess.Process | None = None

    def ask(self, prompt: str):
        """Answers a prompt, replacing whatever was in progress."""
        self._interrupt()
        self.task = asyncio.create_task(self._answer(prompt))

    def stop(self):
        logger.info("Stopped by the user.")
        self._interrupt()
        self.app.send_event("stop")

    def _interrupt(self):
        if self.task:
            self.task.cancel()
            self.task = None
        if self.speech and self.speech.returncode is None:
            self.speech.kill()
            # Killing the speech process leaves its audio player running.
            for player in ("paplay", "pw-play", "aplay"):
                subprocess.run(["pkill", "-9", player], capture_output=True)
        SPEAKING_FLAG.unlink(missing_ok=True)

    async def _answer(self, prompt: str):
        logger.info("Answering a prompt (%d characters).", len(prompt))
        self._status("Thinking", prompt=prompt)
        if time.monotonic() - self.last_used > FORGET_AFTER_SECONDS:
            self.history = []
        messages = [*self.history, {"role": "user", "content": prompt}]

        try:
            reply, offline = await self._ask_models(messages)
        except ModelError as e:
            logger.error("%s", e)
            self._fail(str(e))
            return
        except Exception:
            logger.exception("Couldn't answer")
            self._fail("Something went wrong. See /tmp/gideon_agent.log.")
            return

        self.history = [*messages, {"role": "assistant", "content": reply}][-2 * MAX_TURNS:]
        self.last_used = time.monotonic()
        self.app.send_event("agent_response", {"response": reply, "offline": offline})
        await self._speak(reply)

    async def _ask_models(self, messages: list[dict]) -> tuple[str, bool]:
        try:
            return await self._stream(ask_online(messages)), False
        except Unreachable as e:
            online_problem = str(e)
            logger.warning("Online model unavailable: %s. Trying the offline model.", e)

        self._status("Thinking offline")
        try:
            return await self._stream(ask_offline(messages)), True
        except Unreachable as e:
            logger.error("Offline model unavailable: %s", e)
            if "API key" in online_problem:
                raise ModelError("Add an Anthropic API key to ~/.config/gideon/env to use Gideon.") from e
            raise ModelError(f"Couldn't reach Claude, and {e}. Run scripts/setup_offline.sh.") from e

    async def _stream(self, chunks) -> str:
        text = ""
        async for chunk in chunks:
            text += chunk
            self.app.send_event("agent_delta", {"accumulated": text})
        if not text.strip():
            raise Unreachable("the model sent an empty reply")
        return text.strip()

    async def _speak(self, text: str):
        self.speech = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).with_name("tts_service.py")), text
        )
        await self.speech.wait()

    def _status(self, status: str, **extra):
        self.app.send_event("agent_status", {"status": status, "is_busy": True, **extra})

    def _fail(self, message: str):
        self.app.send_event("agent_status", {"status": message, "is_busy": False, "error": True})


async def serve(agent: Agent):
    """Takes one JSON request per connection on the agent socket."""

    async def handle(reader, writer):
        try:
            request = json.loads(await reader.readline())
            if request.get("action") == "stop":
                agent.stop()
            elif prompt := request.get("prompt", "").strip():
                agent.ask(prompt)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Ignored a bad request: %s", e)
        finally:
            writer.close()

    Path(AGENT_SOCKET).unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, path=AGENT_SOCKET)
    # Only this user may send prompts.
    os.chmod(AGENT_SOCKET, 0o600)
    return server


async def main():
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, done.set)

    server = await serve(Agent(AppConnection(APP_SOCKET)))
    logger.info("Ready.")
    await done.wait()
    server.close()
    Path(AGENT_SOCKET).unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())

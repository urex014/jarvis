#!/usr/bin/env python3
"""
Gideon agent
Takes prompts from the notch and transcription, asks the online model or the
offline one if that can't be reached, and streams the reply back and to speech.
"""

import asyncio
import logging
import signal
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import alerts
import ipc
from browser import Browser
from hearing import Hearing
from ipc import AppConnection
from money import Money
from models import ModelError, Unreachable, ask_offline, ask_online
from paths import AGENT_LOG, command
from reminders import Reminders, describe
from tools import FIGURE, Toolbox

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [GIDEON AGENT] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("GideonAgent")

# Follow-up questions work within one conversation, which ends after a quiet spell.
MAX_TURNS = 10
FORGET_AFTER_SECONDS = 10 * 60

SNOOZE_MINUTES = 10
# Later than this, a reminder is announced as missed.
MISSED_AFTER = timedelta(minutes=2)
PERMISSION_TIMEOUT = 120  # seconds
CHECK_STATEMENTS_EVERY = 5  # seconds
CHECK_ALERTS_EVERY = 120  # seconds


class Agent:
    def __init__(self, app: AppConnection, reminders: Reminders, browser: Browser | None = None):
        self.browser = browser
        self.hearing = Hearing(self._heard)
        self.money = Money()
        self.question: dict | None = None
        self.next_question = 1
        self.answer: asyncio.Future | None = None
        self.app = app
        self.reminders = reminders
        self.shown: list[dict] | None = None
        self.unannounced: list[dict] = []
        self.news: list[str] = []
        self.statements_told = 0
        self.history: list[dict] = []
        self.last_used = 0.0
        self.task: asyncio.Task | None = None
        self.speech: asyncio.subprocess.Process | None = None

    def ask(self, prompt: str):
        """Answers a prompt, replacing whatever was in progress."""
        self._interrupt()
        self.task = asyncio.create_task(self._answer(prompt))

    def listen(self):
        """Takes a spoken request, as if they'd said his name."""
        self._interrupt()
        self.hearing.tell("listen")

    def _heard(self, event: dict):
        match event["event"]:
            case "wake":
                self.app.send_event("wake_word")
            case "listening":
                self.app.send_event("stt_state", {"state": "listening"})
            case "partial":
                self.app.send_event("stt_partial", {"text": event["text"]})
            case "nothing":
                self.app.send_event("stt_state", {"state": "idle"})
            case "request":
                self.app.send_event("command_handoff", {"prompt": event["text"]})
                self.ask(event["text"])
            case "stop":
                self.stop()
            case "broken":
                logger.error("%s", event["reason"])
                self.app.send_event("failed", {"message": event["reason"]})

    def stop(self):
        logger.info("Stopped by the user.")
        self.hearing.tell("cancel")
        self._interrupt()
        self.app.send_event("stop")

    def _interrupt(self):
        if self.task:
            self.task.cancel()
            self.task = None
        self._hush()

    def _hush(self):
        if self.speech and self.speech.returncode is None:
            self.speech.kill()
            self.hearing.tell("quiet")

    async def _answer(self, prompt: str):
        logger.info("Answering a prompt (%d characters).", len(prompt))
        self._status("Thinking", prompt=prompt)
        if time.monotonic() - self.last_used > FORGET_AFTER_SECONDS:
            self.history = []
        messages = [*self.history, {"role": "user", "content": prompt}]

        try:
            reply, offline, done, private = await self._ask_models(messages)
        except ModelError as e:
            logger.error("%s", e)
            self._fail(str(e))
            return
        except Exception:
            logger.exception("Couldn't answer")
            self._fail(f"Well, that broke. The details are in {AGENT_LOG}.")
            return

        self.history = [*messages, {"role": "assistant", "content": reply}][-2 * MAX_TURNS:]
        self.last_used = time.monotonic()
        self.app.send_event("agent_response", {"response": reply, "offline": offline, "done": done})
        await self._speak(reply, private=private or bool(FIGURE.search(reply)))

    async def _ask_models(self, messages: list[dict]) -> tuple[str, bool, bool, bool]:
        """The reply, whether the offline model wrote it, whether anything was done, and whether it's about their bank."""
        request = messages[-1]["content"]
        visit = self.browser.visit(request, self._ask_permission) if self.browser else None
        tools = Toolbox(self.reminders, request, visit, self._status, self.money)
        try:
            return await self._stream(ask_online(messages, tools)), False, bool(tools.changes), tools.read_money
        except (Unreachable, ModelError) as e:
            if tools.changes:
                # It failed after doing the job. Asking the other model would do it twice.
                return tools.summary(), False, True, tools.read_money
            if isinstance(e, ModelError):
                raise
            online_problem = str(e)
            logger.warning("Online model unavailable: %s. Trying the offline model.", e)

        self._status("Thinking offline")
        try:
            return await self._stream(ask_offline(messages, tools)), True, bool(tools.changes), tools.read_money
        except Unreachable as e:
            if tools.changes:
                return tools.summary(), True, True, tools.read_money
            logger.error("Offline model unavailable: %s", e)
            if "API key" in online_problem:
                raise ModelError(f"I need a brain first. Add an Anthropic API key with: {command('key')}") from e
            raise ModelError(f"Couldn't reach Claude, and {e}. Run {command('offline')}") from e

    async def _stream(self, replies) -> str:
        text = ""
        async for text in replies:
            self.app.send_event("agent_delta", {"accumulated": text})
        if not text.strip():
            raise Unreachable("the model sent an empty reply")
        return text.strip()

    async def _ask_permission(self, question: str) -> bool:
        """Asks in the notch. Only a click there counts as yes, because speech can be misheard."""
        self.question = {"id": self.next_question, "question": question}
        self.next_question += 1
        self.answer = asyncio.get_running_loop().create_future()
        speaking = None
        try:
            if not self.app.send_event("permission", self.question):
                return False
            speaking = asyncio.create_task(self._speak(f"Quick one, can I do this? {question}"))
            return await asyncio.wait_for(self.answer, PERMISSION_TIMEOUT)
        except TimeoutError:
            return False
        finally:
            self.question = self.answer = None
            if speaking and not speaking.done():
                self._hush()
            self.app.send_event("permission", {"id": 0, "question": ""})

    def answer_permission(self, question_id: int, allowed: bool):
        if self.question and self.question["id"] == question_id and not self.answer.done():
            self.answer.set_result(allowed)

    async def watch_reminders(self):
        while True:
            try:
                self.unannounced += self.reminders.collect_due()
                self._show_due()
                if (self.unannounced or self.news) and not self._busy():
                    text = self._announcement() if self.unannounced else self.news.pop(0)
                    self.task = asyncio.create_task(self._speak(text, private=bool(FIGURE.search(text))))
            except Exception:
                logger.exception("Couldn't check reminders")
            await asyncio.sleep(1)

    async def watch_statements(self):
        """Reads statements as they arrive. What needs attention stays in the notch like a reminder."""
        seen = before = None
        while True:
            try:
                files = await asyncio.to_thread(self.money.files)
                # Wait until a file stops changing, because it may still be downloading.
                if files != seen and files == before:
                    await self._read_statements()
                    seen = files
                before = files
            except Exception:
                logger.exception("Couldn't check the statements")
            await asyncio.sleep(CHECK_STATEMENTS_EVERY)

    async def _read_statements(self):
        await asyncio.to_thread(self.money.update)
        added, self.statements_told = self.money.added - self.statements_told, self.money.added
        if not self._tell(self.money.new_problems()) and added:
            newest = self.money.coverage()[0][-1][1]
            self.news.append(f"Got your bank statement. I'm up to date until {newest.day} {newest:%B}.")

    async def watch_alerts(self):
        """Reads the bank's alert emails, if Gmail is connected."""
        while True:
            try:
                if alerts.is_connected():
                    self._tell(await asyncio.to_thread(self.money.read_alerts, date.today()))
            except alerts.GmailExpired as e:
                # Each sign-in can only expire once.
                if self.money.first_time(f"gmail|{alerts.TOKEN_FILE.stat().st_mtime_ns}"):
                    self._tell([f"I can't see your bank alerts anymore. {e}"])
            except alerts.AlertError as e:
                logger.warning("%s", e)
            except Exception:
                logger.exception("Couldn't check the bank's alerts")
            await asyncio.sleep(CHECK_ALERTS_EVERY)

    def _tell(self, problems: list[str]) -> bool:
        """Says what went wrong and which budgets need attention, and keeps it in the notch. Returns whether it did."""
        warnings = self.money.warnings(date.today())
        for text in problems + warnings:
            self.reminders.add(text, datetime.now(), state="due")
        self.news += problems + [f"Heads up from your bank. {text}" for text in warnings]
        return bool(problems + warnings)

    def _show_due(self):
        """Keeps the notch's list of due reminders up to date."""
        due = [
            {"id": r["id"], "text": r["text"], "when": describe(r["at"])} for r in self.reminders.all("due")
        ]
        if due != self.shown and self.app.send_event("reminders", {"due": due}):
            self.shown = due

    def _announcement(self) -> str:
        due, self.unannounced = self.unannounced, []
        if len(due) > 1:
            return f"You've got {len(due)} reminders piling up. First one: {due[0]['text']}."
        [reminder] = due
        if datetime.now() - reminder["at"] > MISSED_AFTER:
            return f"Bit late, but you missed this one from {describe(reminder['at'])}: {reminder['text']}."
        return f"Hey. You told me to nag you: {reminder['text']}."

    def _busy(self) -> bool:
        """Whether speaking now would talk over a conversation."""
        if self.task and not self.task.done():
            return True
        return self.hearing.listening

    def finish_reminder(self, reminder_id: int):
        self.reminders.remove(reminder_id)

    def snooze_reminder(self, reminder_id: int):
        self.reminders.move(reminder_id, datetime.now() + timedelta(minutes=SNOOZE_MINUTES))

    def app_started(self):
        """The notch starts empty, so send it everything again."""
        self.shown = None
        if self.hearing.problem:
            self.app.send_event("failed", {"message": self.hearing.problem})
        if self.question:
            self.app.send_event("permission", self.question)

    async def _speak(self, text: str, private: bool = False):
        """`private` keeps the words on this computer, so bank details never go to an online voice."""
        speech = self.speech = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).with_name("tts_service.py")), *(["--local"] if private else []), "--", text,
            stdout=asyncio.subprocess.PIPE,
        )
        if not await speech.stdout.readline():
            await speech.wait()
            return  # nothing to say, or no way to say it
        self.hearing.tell("speaking")
        self.app.send_event("tts_state", {"state": "speaking"})
        # If this is cancelled, `_hush` stops the sound and the notch already knows.
        await speech.wait()
        self.hearing.tell("quiet")
        self.app.send_event("tts_state", {"state": "finished"})

    def _status(self, status: str, **extra):
        self.app.send_event("agent_status", {"status": status, "is_busy": True, **extra})

    def _fail(self, message: str):
        self.app.send_event("agent_status", {"status": message, "is_busy": False, "error": True})


def take_request(agent: Agent, done: asyncio.Event, request: dict):
    """What the notch and `gideon.py` can ask for."""
    match request.get("action"):
        case "prompt" if prompt := request["prompt"].strip():
            agent.ask(prompt)
        case "listen":
            agent.listen()
        case "stop_listening":
            agent.hearing.tell("cancel")
        case "stop":
            agent.stop()
        case "app_started":
            agent.app_started()
        case "finish_reminder":
            agent.finish_reminder(int(request["id"]))
        case "snooze_reminder":
            agent.snooze_reminder(int(request["id"]))
        case "answer_permission":
            agent.answer_permission(int(request["id"]), request["allowed"] is True)
        case "quit":
            done.set()


async def main():
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(done.set))

    browser = Browser()
    agent = Agent(AppConnection(), Reminders(), browser)
    agent.money.make_folder()
    server = await ipc.serve(ipc.AGENT, lambda request: take_request(agent, done, request))
    watchers = [asyncio.create_task(agent.hearing.run()), asyncio.create_task(agent.watch_reminders()), asyncio.create_task(agent.watch_statements()),
                asyncio.create_task(agent.watch_alerts())]
    logger.info("Ready.")
    await done.wait()
    for watcher in watchers:
        watcher.cancel()
    agent.stop()
    await asyncio.gather(*watchers, return_exceptions=True)
    await browser.close()
    server.close()
    ipc.AGENT.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())

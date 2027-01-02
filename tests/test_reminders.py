"""Run with: python -m unittest discover tests"""

import asyncio
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))

import agent as agent_module
from agent import Agent
from models import ModelError, Unreachable
from reminders import Reminders, describe, next_time
from tools import Toolbox


class FakeApp:
    def __init__(self, running=True):
        self.running = running
        self.events = []

    def send_event(self, event, data=None):
        if self.running:
            self.events.append((event, data))
        return self.running


class RemindersTest(unittest.TestCase):
    def setUp(self):
        self.reminders = Reminders(":memory:")
        self.now = datetime(2027, 1, 1, 17, 0)  # a Friday

    def test_becomes_due_once_and_stays_until_dealt_with(self):
        self.reminders.add("call mum", self.now)
        self.assertEqual(self.reminders.collect_due(self.now - timedelta(seconds=1)), [])
        [due] = self.reminders.collect_due(self.now)
        self.assertEqual(self.reminders.collect_due(self.now), [])
        self.assertEqual([r["text"] for r in self.reminders.all("due")], ["call mum"])
        self.reminders.remove(due["id"])
        self.assertEqual(self.reminders.all(), [])

    def test_repeat_missed_for_days_comes_up_once(self):
        self.reminders.add("take pills", self.now - timedelta(days=5), "daily")
        self.assertEqual(len(self.reminders.collect_due(self.now)), 1)
        [waiting] = self.reminders.all("waiting")
        self.assertEqual(waiting["at"], self.now + timedelta(days=1))

    def test_finishing_a_repeat_keeps_the_next_one(self):
        self.reminders.add("take pills", self.now, "daily")
        [due] = self.reminders.collect_due(self.now)
        self.reminders.remove(due["id"])
        self.assertEqual(len(self.reminders.all("waiting")), 1)

    def test_weekdays_skip_the_weekend(self):
        self.assertEqual(next_time(self.now, "weekdays", self.now), datetime(2027, 1, 4, 17, 0))

    def test_snooze(self):
        self.reminders.add("call mum", self.now)
        [due] = self.reminders.collect_due(self.now)
        self.reminders.move(due["id"], datetime.now() + timedelta(minutes=10))
        self.assertEqual(self.reminders.all("due"), [])
        self.assertGreater(self.reminders.all("waiting")[0]["at"], datetime.now() + timedelta(minutes=9))

    def test_describe(self):
        self.assertEqual(describe(self.now, self.now), "today at 17:00")
        self.assertEqual(describe(self.now + timedelta(days=1), self.now), "tomorrow at 17:00")
        self.assertEqual(describe(self.now + timedelta(days=3), self.now), "on Monday 4 January at 17:00")


class ToolboxTest(unittest.TestCase):
    def setUp(self):
        self.reminders = Reminders(":memory:")
        self.tools = Toolbox(self.reminders, "what reminders do I have")

    def test_rejects_bad_input(self):
        past = (datetime.now() - timedelta(hours=1)).isoformat()
        for arguments in (
            {},
            {"text": "x"},
            {"text": " ", "in_minutes": 5},
            {"text": "x", "at": "five"},
            {"text": "x", "at": past},
            {"text": "x", "in_minutes": -5},
            {"text": "x", "in_minutes": 10**12},
            {"text": "x", "in_minutes": 5, "repeat": "hourly"},
            {"text": "x", "in_minutes": 5, "colour": "red"},
        ):
            with self.subTest(arguments):
                self.assertTrue(self.tools.run("set_reminder", arguments)[1])
        self.assertTrue(self.tools.run("cancel_reminder", {"id": 99})[1])
        self.assertTrue(self.tools.run("run_command", {})[1])
        self.assertEqual((self.tools.changes, self.reminders.all()), ([], []))

    def test_same_reminder_is_not_set_twice(self):
        arguments = {"text": "call mum", "at": (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")}
        self.tools.run("set_reminder", arguments)
        self.tools.run("set_reminder", arguments)
        self.assertEqual(len(self.reminders.all()), 1)


    def test_saying_it_was_already_set_is_true(self):
        tools = Toolbox(self.reminders, "remind me to call mum tomorrow")
        at = (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")
        self.reminders.add("call mum", datetime.fromisoformat(at))
        text, failed = tools.run("set_reminder", {"text": "call mum", "at": at})
        self.assertFalse(failed)
        self.assertFalse(tools.is_unbacked(text))
        self.assertFalse(tools.is_unbacked("That reminder is already set."))
        self.assertEqual(len(self.reminders.all()), 1)

    def test_spots_claims_with_nothing_behind_them(self):
        for reply in ("I will remind you on Monday.", "I've cancelled it.", "You have no reminders."):
            self.assertTrue(self.tools.is_unbacked(reply), reply)
        for reply in ("What time should I remind you?", "I can't remind you of that.", "The capital is Accra."):
            self.assertFalse(self.tools.is_unbacked(reply), reply)
        self.tools.run("list_reminders", {})
        self.assertFalse(self.tools.is_unbacked("You have no reminders."))
        self.assertFalse(self.tools.is_unbacked("You have a reminder for the gym, set for tomorrow at 18:00."))
        self.assertTrue(self.tools.is_unbacked("I'll move your gym reminder. The old reminder has been cancelled."))
        self.assertTrue(self.tools.is_unbacked("I have cancelled the dentist reminder. Anything else?"))
        self.tools.request = "move my gym reminder to seven"
        self.assertTrue(self.tools.is_unbacked("Fine, I am moving your gym reminder to 19:00."))

    def test_spots_a_casual_claim(self):
        self.tools.request = "move the gym one to seven"
        for reply in ("Fine, moved.", "Done. Try not to skip it.", "Ugh. Fine. It's done."):
            self.assertTrue(self.tools.is_unbacked(reply), reply)
        id = self.reminders.add("gym", datetime.now() + timedelta(hours=1))
        self.tools.run("move_reminder", {"id": id, "in_minutes": 5})
        self.assertFalse(self.tools.is_unbacked("Fine, moved."))
        self.assertIn("Reminder moved to", self.tools.summary())

    def test_daily_starts_at_the_first_chance(self):
        in_three_days = datetime.now() + timedelta(days=3, minutes=5)
        self.tools.run("set_reminder", {"text": "pills", "at": in_three_days.isoformat(), "repeat": "daily"})
        self.assertLess(self.reminders.all()[0]["at"], datetime.now() + timedelta(days=1))

    def test_move_and_cancel(self):
        id = self.reminders.add("gym", datetime.now() + timedelta(hours=1))
        self.assertTrue(self.tools.run("move_reminder", {"id": id, "at": "2020-01-01T10:00"})[1])
        self.assertFalse(self.tools.run("move_reminder", {"id": str(id), "in_minutes": 5})[1])
        self.assertLess(self.reminders.all()[0]["at"], datetime.now() + timedelta(minutes=6))
        self.tools.run("cancel_reminder", {"id": id})
        self.assertEqual((self.reminders.all(), len(self.tools.changes)), ([], 2))


class AgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = FakeApp()
        self.reminders = Reminders(":memory:")
        self.agent = Agent(self.app, self.reminders)
        self.spoken = []

        async def speak(text, private=False):
            self.spoken.append(text)

        self.agent._speak = speak
        self.offline_asked = False

    async def test_failure_after_setting_a_reminder_does_not_repeat_it(self):
        for error in (Unreachable("dropped"), ModelError("broken")):
            with self.subTest(error):

                async def online(messages, tools):
                    tools.run("set_reminder", {"text": str(error), "in_minutes": 5})
                    yield ""
                    raise error

                async def offline(messages, tools):
                    self.offline_asked = True
                    yield "no"

                with patch.object(agent_module, "ask_online", online), patch.object(
                    agent_module, "ask_offline", offline
                ):
                    self.agent.ask("remind me")
                    await self.agent.task
                self.assertFalse(self.offline_asked)
                self.assertIn("Reminder set for", self.spoken[-1])
        self.assertEqual(len(self.reminders.all()), 2)

    async def test_waits_for_the_app_and_the_conversation(self):
        self.reminders.add("call mum", datetime.now())
        self.app.running = False
        self.agent.task = asyncio.create_task(asyncio.sleep(1.5))  # a conversation
        watcher = asyncio.create_task(self.agent.watch_reminders())
        await asyncio.sleep(0.5)
        self.assertEqual((self.spoken, self.app.events), ([], []))
        self.app.running = True
        await asyncio.sleep(2)
        self.assertEqual(self.spoken, ["Hey. You told me to nag you: call mum."])
        self.assertEqual([event for event, _ in self.app.events], ["reminders"])
        self.agent.app_started()
        await asyncio.sleep(1.1)
        self.assertEqual(len(self.app.events), 2)
        watcher.cancel()

    def test_announces_missed_reminders(self):
        self.agent.unannounced = [{"text": "call mum", "at": datetime.now() - timedelta(days=1)}]
        self.assertIn("you missed this one from yesterday", self.agent._announcement())


if __name__ == "__main__":
    unittest.main()

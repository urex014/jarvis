"""What the models can do besides talk. Each tool checks its own input, because models make mistakes."""

import re
from datetime import datetime, timedelta

from reminders import REPEATS, Reminders, describe, next_time

MAX_TEXT = 300

DEFINITIONS = [
    {
        "name": "set_reminder",
        "description": (
            "Sets a reminder. Give the time with either `at` or `in_minutes`. If the user gave no time, ask for one "
            "instead of calling this. If they gave an hour without morning or evening, use the next time it comes round "
            "that makes sense."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to remind them of, such as: call mum"},
                "at": {"type": "string", "description": "Local date and time, as YYYY-MM-DDTHH:MM in 24-hour time"},
                "in_minutes": {"type": "integer", "description": "Minutes from now, for requests like: in an hour"},
                "repeat": {"type": "string", "enum": list(REPEATS), "description": "Only if they asked for a repeat"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "list_reminders",
        "description": "Lists every reminder with its id. Use it to answer questions about reminders, and to find an id.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "move_reminder",
        "description": "Moves a reminder to a new time, given with `at` or `in_minutes`. It needs the reminder's id.",
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "at": {"type": "string", "description": "Local date and time, as YYYY-MM-DDTHH:MM in 24-hour time"},
                "in_minutes": {"type": "integer"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "cancel_reminder",
        "description": "Deletes one reminder. It needs the reminder's id.",
        "input_schema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
]


ABOUT_REMINDERS = re.compile(r"\b(remind|cancel|delet|remov)", re.IGNORECASE)
ASKS_FOR_A_CHANGE = re.compile(r"\b(remind me|cancel|delete|remove|move|reschedule|change|snooze|set)\b", re.IGNORECASE)
CLAIMS_A_CHANGE = re.compile(
    r"\b(i[’']ll|i will|i[’']ve|i have|has been|have been|(is|are) now)\b|\b(cancelled|canceled|deleted|moved|removed)\b",
    re.IGNORECASE,
)
ADMITS_IT_CANNOT = re.compile(r"\b(can't|can’t|cannot|couldn't|couldn’t|unable)\b", re.IGNORECASE)


class ToolError(Exception):
    """Goes back to the model so it can correct itself."""


class Toolbox:
    """The tools for one request. `changes` says what was actually done, in words for the user."""

    def __init__(self, reminders: Reminders, request: str):
        self.reminders = reminders
        self.request = request
        self.changes: list[str] = []
        self.used = False

    def run(self, name: str, arguments: dict) -> tuple[str, bool]:
        """Returns the result for the model, and whether it's an error."""
        self.used = True
        tools = {
            "set_reminder": self._set_reminder,
            "list_reminders": self._list_reminders,
            "move_reminder": self._move_reminder,
            "cancel_reminder": self._cancel_reminder,
        }
        try:
            if name not in tools:
                raise ToolError(f"There is no tool called {name}.")
            return tools[name](**arguments), False
        except ToolError as e:
            return str(e), True
        except TypeError:
            return f"Wrong arguments for {name}.", True

    def is_unbacked(self, reply: str) -> bool:
        """Whether a reply claims something about reminders that the tools don't back up.

        Small models sometimes say "I'll remind you" and do nothing, or look a reminder up and say they moved it.
        """
        # Asking "What time should I remind you?" is fine. "I've cancelled it. Anything else?" isn't.
        sentences = re.split(r"(?<=[.!?])\s+", reply.strip())
        claims = " ".join(s for s in sentences if not s.endswith("?"))
        if self.changes or ADMITS_IT_CANNOT.search(claims) or not ABOUT_REMINDERS.search(claims):
            return False
        return not self.used or bool(ASKS_FOR_A_CHANGE.search(self.request) or CLAIMS_A_CHANGE.search(claims))

    def _changed(self, message: str) -> str:
        self.changes.append(message)
        return message

    def _set_reminder(self, text, at=None, in_minutes=None, repeat=None) -> str:
        now = datetime.now()
        text = str(text).strip()[:MAX_TEXT]
        if not text:
            raise ToolError("The reminder needs some text.")
        if repeat in ("", "none"):
            repeat = None
        if repeat is not None and repeat not in REPEATS:
            raise ToolError(f"repeat must be one of {', '.join(REPEATS)}.")

        when = self._time(at, in_minutes, now)
        if repeat in ("daily", "weekdays") and when - now < timedelta(days=7):
            # Models often skip ahead, so work out the first day here.
            when = datetime.combine(now.date(), when.time())
        if repeat:
            when = next_time(when, repeat, now)
        self._check_future(when, now)
        if any(r["text"] == text and r["at"] == when for r in self.reminders.all("waiting")):
            return "That reminder is already set."

        self.reminders.add(text, when, repeat)
        every = {None: "", "daily": ", then every day", "weekdays": ", then every weekday", "weekly": ", then every week"}
        return self._changed(f"Reminder set for {describe(when, now).removeprefix('on ')}{every[repeat]}: {text}.")

    @staticmethod
    def _check_future(when: datetime, now: datetime):
        if when <= now:
            raise ToolError(f"That time has passed. It is now {now:%Y-%m-%dT%H:%M}. Use a later time.")

    @staticmethod
    def _time(at, in_minutes, now: datetime) -> datetime:
        try:
            if in_minutes is not None:
                minutes = int(in_minutes)
                if minutes < 1:
                    raise ToolError("in_minutes must be at least 1.")
                return (now + timedelta(minutes=minutes)).replace(microsecond=0)
            if at:
                when = datetime.fromisoformat(str(at))
                return when.astimezone().replace(tzinfo=None) if when.tzinfo else when
        except (ValueError, OverflowError) as e:
            raise ToolError("Write the time as YYYY-MM-DDTHH:MM.") from e
        raise ToolError("Give a time with `at` or `in_minutes`, or ask the user for one.")

    def _list_reminders(self) -> str:
        found = self.reminders.all()
        if not found:
            return "There are no reminders."
        return "\n".join(
            f"id {r['id']}: {r['text']}, {describe(r['at'])}"
            + (f", repeats {r['repeat']}" if r["repeat"] else "")
            + (" (due now, not dealt with)" if r["state"] == "due" else "")
            for r in found
        )

    def _find(self, id) -> dict:
        found = next((r for r in self.reminders.all() if str(r["id"]) == str(id)), None)
        if not found:
            raise ToolError(f"There is no reminder with id {id}. Use an id from the list of reminders.")
        return found

    def _move_reminder(self, id, at=None, in_minutes=None) -> str:
        now = datetime.now()
        reminder = self._find(id)
        when = self._time(at, in_minutes, now)
        self._check_future(when, now)
        self.reminders.move(reminder["id"], when)
        return self._changed(f"Reminder moved to {describe(when, now).removeprefix('on ')}: {reminder['text']}.")

    def _cancel_reminder(self, id) -> str:
        reminder = self._find(id)
        self.reminders.remove(reminder["id"])
        return self._changed(f"Reminder cancelled: {reminder['text']}.")

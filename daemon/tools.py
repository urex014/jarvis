"""What the models can do besides talk. Each tool checks its own input, because models make mistakes."""

import asyncio
import re
from datetime import date, datetime, timedelta

import google_calendar
from reminders import REPEATS, Reminders, describe, next_time

MAX_TEXT = 300
MAX_DAYS = 31
MAX_EVENTS = 40
NOTE_DAYS = 14
NOTE_TIMEOUT = 12  # seconds

DEFINITIONS = [
    {
        "name": "list_events",
        "description": (
            "Reads the user's Google Calendar. Use it for any question about their events, meetings, appointments or "
            "free time. It can't add or change events."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "first_day": {"type": "string", "description": "YYYY-MM-DD"},
                "days": {
                    "type": "integer",
                    "description": f"How many days to read: 1 for one day, 7 for a week, {MAX_DAYS} to look for the next "
                    "time something happens",
                },
            },
            "required": ["first_day", "days"],
        },
    },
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
ABOUT_CALENDAR = re.compile(r"\b(calendar|schedule|agenda|meetings?|appointments?|events?)\b", re.IGNORECASE)
# Broad on purpose: looking for nothing costs a second, and not looking means a wrong answer.
MAY_NEED_CALENDAR = re.compile(
    r"\b(calendar|schedule|agenda|plans?|meetings?|appointments?|events?|calls?|free|busy|available|when|before|after|next|"
    r"today|tonight|tomorrow|days?|week|weekend|month|morning|afternoon|evening|"
    r"(mon|tues|wednes|thurs|fri|satur|sun)days?)\b",
    re.IGNORECASE,
)
SAYS_WHAT_IS_ON = re.compile(
    r"\b(you have|you[’']ve got|you[’']re (free|busy)|you are (free|busy)|your (calendar|schedule|day)|nothing|"
    r"no (meetings|appointments|events))\b",
    re.IGNORECASE,
)
CLAIMS_A_CALENDAR_CHANGE = re.compile(
    r"\bI(?:[’'](?:ve|ll)| have| will)\s+(?:\w+\s+)?(?:add|book|schedul|creat|put|mov|cancel|delet|chang|reschedul)",
    re.IGNORECASE,
)
ADMITS_IT_CANNOT = re.compile(r"\b(can't|can’t|cannot|couldn't|couldn’t|unable)\b", re.IGNORECASE)


class ToolError(Exception):
    """Goes back to the model so it can correct itself."""


def _week(day: date) -> str:
    """Models get this wrong, so spell it out."""
    today = date.today()
    if (day - today).days in (0, 1):
        return " (today)" if day == today else " (tomorrow)"
    weeks = (day - timedelta(days=day.weekday()) - today + timedelta(days=today.weekday())).days // 7
    return {0: " (this week)", 1: " (next week)"}.get(weeks, "")


def _event_line(event: dict) -> str:
    start, end = event["start"], event["end"]
    day = f"{start:%A %Y-%m-%d}{_week(start.date())}"
    same_day = start.date() == end.date()
    if event["all_day"]:
        when = day + ("" if same_day else f" to {end:%A %Y-%m-%d}") + ", all day"
    else:
        when = f"{day}, {start:%H:%M} to " + (f"{end:%H:%M}" if same_day else f"{end:%A %Y-%m-%d, %H:%M}")
    place = f", at {event['location'][:MAX_TEXT]}" if event["location"] else ""
    return f"{when}: {event['title'][:MAX_TEXT]}{place}"


class Toolbox:
    """The tools for one request. `changes` says what was actually done, in words for the user."""

    def __init__(self, reminders: Reminders, request: str):
        self.reminders = reminders
        self.request = request
        self.changes: list[str] = []
        self.used = False
        self.read_calendar = False

    def run(self, name: str, arguments: dict) -> tuple[str, bool]:
        """Returns the result for the model, and whether it's an error."""
        self.used = True
        tools = {
            "list_events": self._list_events,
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

    async def run_async(self, name: str, arguments: dict) -> tuple[str, bool]:
        """Like `run`, but doesn't hold up stopping or reminders while waiting for Google."""
        if name == "list_events":
            return await asyncio.to_thread(self.run, name, arguments)
        return self.run(name, arguments)

    async def calendar_note(self) -> str | None:
        """What's coming up, for a model that can't be trusted to look, or None if the request isn't about time."""
        if not MAY_NEED_CALENDAR.search(self.request):
            return None
        try:
            look = self.run_async("list_events", {"first_day": date.today().isoformat(), "days": NOTE_DAYS})
            note, _ = await asyncio.wait_for(look, NOTE_TIMEOUT)
            return note
        except TimeoutError:
            return "Google Calendar can't be reached right now. Tell the user this if they ask about it."

    def is_unbacked(self, reply: str) -> bool:
        """Whether a reply claims something about reminders or the calendar that the tools don't back up.

        Small models sometimes say "I'll remind you" and do nothing, or look a reminder up and say they moved it.
        """
        # Asking "What time should I remind you?" is fine. "I've cancelled it. Anything else?" isn't.
        sentences = re.split(r"(?<=[.!?])\s+", reply.strip())
        claims = " ".join(s for s in sentences if not s.endswith("?"))
        if self.changes or ADMITS_IT_CANNOT.search(claims):
            return False
        about_reminders = ABOUT_REMINDERS.search(claims)
        if ABOUT_CALENDAR.search(self.request) or "calendar" in claims.lower():
            if CLAIMS_A_CALENDAR_CHANGE.search(claims):
                return True
            if not self.read_calendar and not about_reminders and SAYS_WHAT_IS_ON.search(claims):
                return True
        if not about_reminders:
            return False
        return not self.used or bool(ASKS_FOR_A_CHANGE.search(self.request) or CLAIMS_A_CHANGE.search(claims))

    def _changed(self, message: str) -> str:
        self.changes.append(message)
        return message

    def _list_events(self, first_day, days=1) -> str:
        try:
            first = date.fromisoformat(str(first_day)[:10])
            last = first + timedelta(days=min(max(int(days), 1), MAX_DAYS) - 1)
        except (ValueError, TypeError, OverflowError) as e:
            raise ToolError("Write first_day as YYYY-MM-DD and days as a number.") from e
        # Counts even if it fails, because then the reply is about the problem.
        self.read_calendar = True
        try:
            found = google_calendar.events(first, last)
        except google_calendar.CalendarError as e:
            raise ToolError(f"{e} Tell the user this if they ask about it.") from e

        period = f"{first:%A %Y-%m-%d}" + (f" to {last:%A %Y-%m-%d}" if last != first else "")
        if not found:
            return f"Nothing is on the calendar for {period}."
        lines = [f"On the calendar for {period}:", *(_event_line(e) for e in found[:MAX_EVENTS])]
        if len(found) > MAX_EVENTS:
            lines.append(f"{len(found) - MAX_EVENTS} later events aren't shown. Ask for fewer days to see them.")
        return "\n".join(lines)

    def _set_reminder(self, text, at=None, in_minutes=None, repeat=None) -> str:
        now = datetime.now()
        text = str(text).strip()[:MAX_TEXT]
        if not text:
            raise ToolError("The reminder needs some text.")
        if repeat in ("", "none"):
            repeat = None
        if repeat is not None and repeat not in REPEATS:
            raise ToolError(f"repeat must be one of {', '.join(REPEATS)}.")

        if in_minutes is not None and re.search(r"\bbefore\b", self.request, re.IGNORECASE):
            raise ToolError("in_minutes counts from now. Work out the time before the event and give it with `at`.")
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

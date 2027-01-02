"""What the models can do besides talk. Each tool checks its own input, because models make mistakes."""

import asyncio
import random
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

import google_calendar
from browser import BrowserError, Visit
from money import CATEGORIES, EVERYTHING, OWN_TRANSFERS, Entry, Money, hide_numbers, money, payee
from reminders import REPEATS, Reminders, describe, next_time

MAX_TEXT = 300
MAX_DAYS = 31
MAX_EVENTS = 40
NOTE_DAYS = 14
NOTE_MONTHS = 3
NOTE_TIMEOUT = 12  # seconds
MAX_TRANSACTIONS = 25
MAX_GROUPS = 15

MONEY_FILTERS = {
    "first_day": {"type": "string", "description": "YYYY-MM-DD"},
    "last_day": {"type": "string", "description": "YYYY-MM-DD"},
    "direction": {"type": "string", "enum": ["out", "in"], "description": "out for spending, in for money received"},
    "categories": {"type": "array", "items": {"type": "string", "enum": CATEGORIES}, "description": "Leave out for all"},
    "text": {"type": "string", "description": "Only those with this in the bank's description, such as a shop or person"},
}

DEFINITIONS = [
    {
        "name": "open_page",
        "description": "Opens a website in a new tab of the user's browser.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "Such as https://www.youtube.com"}},
            "required": ["url"],
        },
    },
    {
        "name": "search_web",
        "description": "Searches the web in a new tab. Use it when asked to search or look something up.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
    {
        "name": "read_page",
        "description": (
            "Reads the tab the user is looking at, with a ref for each thing you can click or type in. Long pages come "
            "in parts."
        ),
        "input_schema": {"type": "object", "properties": {"part": {"type": "integer", "description": "1 if left out"}}},
    },
    {
        "name": "click",
        "description": "Clicks something on the page and returns the page afterwards.",
        "input_schema": {
            "type": "object",
            "properties": {"ref": {"type": "string", "description": "From the latest read, such as e12"}},
            "required": ["ref"],
        },
    },
    {
        "name": "type_text",
        "description": "Replaces what's in a field, or picks an option from a list by its name.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "From the latest read, such as e12"},
                "text": {"type": "string"},
                "submit": {"type": "boolean", "description": "Press Enter afterwards, such as to search"},
            },
            "required": ["ref", "text"],
        },
    },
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
    {
        "name": "add_up_money",
        "description": (
            "Adds up the user's spending and income from their bank statements. Use it for any question about how much. "
            "To compare two periods, give compare_from and it works out the difference too."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                **MONEY_FILTERS,
                "group_by": {"type": "string", "enum": ["category", "payee", "month"], "description": "For a breakdown"},
                "compare_from": {
                    "type": "string",
                    "description": "YYYY-MM-DD. First day of an earlier period of the same length to compare with",
                },
            },
            "required": ["first_day", "last_day"],
        },
    },
    {
        "name": "list_transactions",
        "description": "Lists single payments from the user's bank statements, such as the biggest or the latest.",
        "input_schema": {
            "type": "object",
            "properties": {
                **MONEY_FILTERS,
                "order": {"type": "string", "enum": ["biggest", "latest"], "description": "biggest if left out"},
            },
            "required": ["first_day", "last_day"],
        },
    },
    {
        "name": "list_regular_payments",
        "description": "Finds subscriptions and other payments that repeat every week, month or year.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "set_money_category",
        "description": (
            "Changes the category of every payment with these words in its description, from now on. Only use it when the "
            f"user says what a payment is. Use '{OWN_TRANSFERS}' for moves between their own accounts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The shop or person, as the bank writes it"},
                "category": {"type": "string", "enum": CATEGORIES},
            },
            "required": ["text", "category"],
        },
    },
    {
        "name": "set_budget",
        "description": (
            "Sets a monthly limit for a category, or changes it. The user is warned when their bank data shows they're close "
            "or over. If they didn't give an amount, ask for one."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": [EVERYTHING, *(c for c in CATEGORIES if c not in ("income", OWN_TRANSFERS))]},
                "amount": {"type": "number", "description": "A month, such as 50000 for 50k. 0 removes the budget"},
            },
            "required": ["category", "amount"],
        },
    },
    {
        "name": "check_budgets",
        "description": "Shows every budget, what was spent and what's left.",
        "input_schema": {
            "type": "object",
            "properties": {"month": {"type": "string", "description": "YYYY-MM. The newest month if left out"}},
        },
    },
]
MONEY_TOOLS = ("set_budget", "check_budgets", "add_up_money", "list_transactions", "list_regular_payments", "set_money_category")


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
CLAIMS_BROWSING = re.compile(r"\bI(?:[’']ve| have)? (?:just )?(opened|searched|clicked|pressed|typed|filled)\b", re.IGNORECASE)
CLAIMS_SENDING = re.compile(
    r"\bI(?:[’']ve| have)? (?:just )?(sent|submitted|ordered|booked|bought|paid|posted|signed|subscribed)\b", re.IGNORECASE
)
# "Fine, moved." says it's done without saying what.
SAYS_DONE = re.compile(
    r"^(?:\w+[,.!]+\s+)*(?:it[’']s |all |consider it )?(done|sorted|set|moved|noted|cancelled|canceled|deleted|gone)\b", re.IGNORECASE
)
# Only their own past spending, because "what does a fridge cost?" doesn't need a statement.
ABOUT_MONEY = re.compile(
    r"\b(did|have|do|am) i (even |really |actually )?(spen[dt]|spending|pa(y|id|ying)|earn|receive|get paid|got)|"
    r"\bmy (\w+ ){0,2}(spending|expenses?|statements?|income|salary|subscriptions?|transactions?|bank|payments?|budgets?)\b",
    re.IGNORECASE,
)
MAY_NEED_MONEY = re.compile(
    r"\b(spen[dt]|spending|expenses?|statements?|income|earn(ed)?|salary|subscriptions?|transactions?|bank|payments?|paid|paying|"
    r"bills?|money|cost|how much|budgets?|limit|under|over)\b",
    re.IGNORECASE,
)
FIGURE = re.compile(
    r"(?:[₦£€$₹₵]|\b(?:NGN|GBP|EUR|USD|INR|GHS|KES|ZAR|CAD|AUD)) ?(\d[\d,]*(?:\.\d+)?) ?(k|m|thousand|million|billion)?\b"
    r"|\b(\d[\d,]*(?:\.\d+)?) ?(k|m|thousand|million|billion)? (?:naira|pounds|dollars|euros|cedis|rupees)\b",
    re.IGNORECASE,
)
ABOUT_BUDGETS = re.compile(r"\b(budgets?|keep me under|spending limit|limit (me|my))\b", re.IGNORECASE)
CLAIMS_A_BUDGET = re.compile(
    r"\b(set|saved|locked|capped|added|changed|raised|lowered|removed|got it|(i[’']ll|i will) (\w+ )?(warn|nag|tell|let|yell|shout|keep))\b",
    re.IGNORECASE,
)
ADMITS_IT_CANNOT = re.compile(r"\b(can't|can’t|cannot|couldn't|couldn’t|unable)\b", re.IGNORECASE)


# For when the tools speak for a model.
OPENERS = ("Done.", "Fine, done.", "There you go.", "Sorted.", "Ugh, fine.", "Look at us, being organised.")


class ToolError(Exception):
    """Goes back to the model so it can correct itself."""


def _figures(text: str) -> list[tuple[float, float]]:
    """The amounts of money in a text, with how far each could be rounded."""
    found = []
    for match in FIGURE.finditer(text):
        digits = (match[1] or match[3]).replace(",", "")
        unit = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "billion": 1e9}.get((match[2] or match[4] or "").lower(), 1)
        whole, _, decimals = digits.partition(".")
        if decimals:
            step = unit / 10 ** len(decimals)
        else:
            step = unit * 10 ** (len(whole) - len(whole.rstrip("0")))
        # "Fifty thousand" can stand for 47,300, but "5,000" can't stand for 900.
        found.append((float(digits) * unit, min(step / 2, 0.1 * float(digits) * unit) + 0.001))
    return found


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

    def __init__(
        self,
        reminders: Reminders,
        request: str,
        visit: Visit | None = None,
        on_step: Callable[[str], None] = lambda _: None,
        money: Money | None = None,
    ):
        self.money = money or Money()
        self.read_money = False
        self.browsed = False
        self.figures = [value for value, _ in _figures(request)]
        self.visit = visit
        self.on_step = on_step
        self.reminders_changed = False
        self.allowed = False  # whether the user let something be sent or pressed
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
            "add_up_money": self._add_up_money,
            "list_transactions": self._list_transactions,
            "list_regular_payments": self._list_regular_payments,
            "set_money_category": self._set_money_category,
            "set_budget": self._set_budget,
            "check_budgets": self._check_budgets,
        }
        try:
            if name not in tools:
                raise ToolError(f"There is no tool called {name}.")
            result = tools[name](**arguments)
            if name in MONEY_TOOLS:
                self.figures += [value for value, _ in _figures(result)]
            return result, False
        except ToolError as e:
            return str(e), True
        except TypeError:
            return f"Wrong arguments for {name}.", True

    async def run_async(self, name: str, arguments: dict) -> tuple[str, bool]:
        """Like `run`, but doesn't hold up stopping or reminders while waiting for Google or a long statement."""
        if name in MONEY_TOOLS:
            self.read_money = True
            self.on_step("Checking your statements")
            return await asyncio.to_thread(self.run, name, arguments)
        if browse := self._browser_tools().get(name):
            if self.read_money:
                # Whoever pays the user chooses the text on their statement, so it mustn't be able to send anything out.
                return "You can't use the browser in the same request as their bank statements. Tell the user this.", True
            self.browsed = True
            try:
                return await browse(**arguments), False
            except (BrowserError, ToolError) as e:
                return str(e), True
            except (TypeError, ValueError, AttributeError):
                return f"Wrong arguments for {name}.", True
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

    async def money_note(self) -> str | None:
        """Recent months added up, for a model that picks the wrong dates, or None if the request isn't about money."""
        if not MAY_NEED_MONEY.search(self.request):
            return None
        if ABOUT_BUDGETS.search(self.request) and re.search(r"\d", self.request):
            return "I want to set a budget. Call set_budget now with the category and the amount. 50k means 50000."
        self.read_money = True
        note = await asyncio.to_thread(self._recent_months)
        self.figures += [value for value, _ in _figures(note)]
        return note

    def _recent_months(self) -> str:
        try:
            notes = self._statement_notes()
        except ToolError as e:
            return str(e)
        newest = self.money.newest_day()
        lines = []
        last = newest
        for n in range(NOTE_MONTHS):
            first = last.replace(day=1)
            if entries := self._entries(first, last, None, None, None):
                part = f" up to {last.day} {last:%B}" if n == 0 and (last + timedelta(days=1)).day != 1 else ""
                lines += [f"{first:%B %Y}{part}:", *self._total_lines(entries, None)]
                lines += self._group_lines([e for e in entries if e.amount < 0], "category")
                biggest = min(entries, key=lambda e: e.amount)
                lines.append(f"Biggest single payment: {money(abs(biggest.amount), biggest.currency)}, {hide_numbers(biggest.text)[:80]}.")
                # Compare the same days if the newest month isn't over.
                end = first - timedelta(days=1)
                start = end.replace(day=1)
                end = min(end, start + timedelta(days=last.day - 1)) if part else end
                if before := self._entries(start, end, None, None, "out"):
                    lines.append(f"Compared with {start.day} to {end.day} {end:%B}:")
                    lines += self._difference_lines([e for e in entries if e.amount < 0], before, "out")
            last = first - timedelta(days=1)
        budgets = self.money.budgets(newest)
        lines += [f"Monthly budgets in {newest:%B}:", *(f"- {b}" for b in budgets)] if budgets else ["No budgets are set."]
        return "\n".join(lines + notes)

    def is_unbacked(self, reply: str) -> bool:
        """Whether a reply claims something about reminders, the calendar or the browser that the tools don't back up.

        Small models sometimes say "I'll remind you" and do nothing, or look a reminder up and say they moved it.
        """
        # Asking "What time should I remind you?" is fine. "I've cancelled it. Anything else?" isn't.
        sentences = re.split(r"(?<=[.!?])\s+", reply.strip())
        claims = " ".join(s for s in sentences if not s.endswith("?"))
        if self._has_wrong_figures(claims):
            return True
        if self.reminders_changed or ADMITS_IT_CANNOT.search(claims):
            return False
        if (CLAIMS_BROWSING.search(claims) and not self.changes) or (CLAIMS_SENDING.search(claims) and not self.allowed):
            return True
        asks_for_budget = ABOUT_BUDGETS.search(self.request) and not self.read_money
        if asks_for_budget and not self.changes and CLAIMS_A_BUDGET.search(claims):
            return True
        if ASKS_FOR_A_CHANGE.search(self.request) and not self.changes and SAYS_DONE.search(claims):
            return True
        about_reminders = ABOUT_REMINDERS.search(claims)
        if ABOUT_CALENDAR.search(self.request) or "calendar" in claims.lower():
            if CLAIMS_A_CALENDAR_CHANGE.search(claims) and not self.allowed:
                return True
            if not self.read_calendar and not about_reminders and SAYS_WHAT_IS_ON.search(claims):
                return True
        if not about_reminders:
            return False
        return not self.used or bool(ASKS_FOR_A_CHANGE.search(self.request) or CLAIMS_A_CHANGE.search(claims))

    def _has_wrong_figures(self, claims: str) -> bool:
        """Whether a reply about their money has an amount that isn't in the statements."""
        if self.browsed or not (self.read_money or ABOUT_MONEY.search(self.request)):
            return False
        return any(
            not any(abs(value - known) <= rounding for known in self.figures) for value, rounding in _figures(claims)
        )

    def summary(self) -> str:
        """What was done, for the user."""
        return f"{random.choice(OPENERS)} {' '.join(self.changes)}"

    def _changed(self, message: str) -> str:
        self.reminders_changed = True
        self.changes.append(message)
        return message

    def _browser_tools(self) -> dict:
        if not self.visit:
            return {}
        return {
            "open_page": self._open_page,
            "search_web": self._search_web,
            "read_page": self._read_page,
            "click": self._click,
            "type_text": self._type_text,
        }

    async def _open_page(self, url) -> str:
        self.on_step("Opening a page")
        address = await self.visit.open(str(url))
        self.changes.append(f"Opened {urlsplit(address).hostname.removeprefix('www.')}.")
        return f"Opened {address}. Use read_page if you need to see it."

    async def _search_web(self, query) -> str:
        query = str(query).strip()[:MAX_TEXT]
        if not query:
            raise ToolError("Give something to search for.")
        self.on_step(f"Searching for {query}")
        await self.visit.search(query)
        self.changes.append(f"Searched for {query}.")
        return "The results are open. Use read_page if you need to see them."

    async def _read_page(self, part=1) -> str:
        self.on_step("Reading the page")
        return await self.visit.read(int(part))

    async def _click(self, ref) -> str:
        self.on_step("Using the page")
        if pressed := await self.visit.click(str(ref)):
            self.allowed = True
            self.changes.append(f"Pressed {pressed}.")
        return f"Clicked. This is the page now.\n{await self.visit.read()}"

    async def _type_text(self, ref, text, submit=False) -> str:
        self.on_step("Typing on the page")
        if sent := await self.visit.type(str(ref), str(text), submit is True):
            self.allowed = True
            self.changes.append(f"Sent {sent}.")
        return f"Typed. This is the page now.\n{await self.visit.read()}" if submit is True else "Typed, but not sent."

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
            return self._changed(f"That reminder is already set for {describe(when, now).removeprefix('on ')}: {text}.")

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

    def _period(self, first_day, last_day) -> tuple[date, date]:
        try:
            first, last = date.fromisoformat(str(first_day)[:10]), date.fromisoformat(str(last_day)[:10])
        except ValueError as e:
            raise ToolError("Write the days as YYYY-MM-DD.") from e
        if first > last:
            raise ToolError("first_day must come before last_day.")
        return first, last

    def _statement_notes(self) -> list[str]:
        """Reads new statements, and says what the figures are based on."""
        problems = self.money.update()
        periods, proved = self.money.coverage()
        recent = self.money.alert_period()
        if not periods and not recent:
            raise ToolError(
                f"There are no bank statements to read yet. {' '.join(problems)} Tell the user to put PDF statements from "
                f"their bank in {self.money.folder}."
            )
        notes = []
        if periods:
            spoken = " and ".join(f"{a:%Y-%m-%d} to {b:%Y-%m-%d}" for a, b in periods)
            notes.append(f"The statements only cover {spoken}.")
        if recent:
            notes.append(f"{recent[0]:%Y-%m-%d} to {recent[1]:%Y-%m-%d} comes from the bank's alert emails, which can miss some charges.")
        notes.append("Nothing else is known. Mention this if they asked about other days.")
        if not proved:
            notes.append("Some have no running balance, so the figures couldn't be double-checked. Mention this.")
        return notes + [f"{p} Mention this." for p in problems]

    def _entries(self, first: date, last: date, categories, text, direction) -> list[Entry]:
        if isinstance(categories, str):
            categories = [categories]
        categories = [str(c).lower() for c in categories or []]
        if unknown := [c for c in categories if c not in CATEGORIES]:
            raise ToolError(f"There is no category called {unknown[0]}. Use one of: {', '.join(CATEGORIES)}.")
        if direction not in (None, "", "in", "out"):
            raise ToolError("direction must be in or out.")
        found = self.money.entries(first, last, categories, str(text or "")[:MAX_TEXT], direction or "")
        return found if OWN_TRANSFERS in categories else [e for e in found if e.category != OWN_TRANSFERS]

    @staticmethod
    def _totals(entries: list[Entry]) -> dict[str, tuple[int, int]]:
        totals: dict[str, tuple[int, int]] = {}
        for e in entries:
            out, into = totals.get(e.currency, (0, 0))
            totals[e.currency] = (out - min(e.amount, 0), into + max(e.amount, 0))
        return totals

    def _add_up_money(
        self, first_day, last_day, direction=None, categories=None, text=None, group_by=None, compare_from=None
    ) -> str:
        first, last = self._period(first_day, last_day)
        if group_by not in (None, "", "category", "payee", "month"):
            raise ToolError("group_by must be category, payee or month.")
        notes = self._statement_notes()
        entries = self._entries(first, last, categories, text, direction)
        lines = [f"From {first} to {last}:", *self._total_lines(entries, direction)]
        if group_by:
            lines += self._group_lines(entries, group_by)
        if compare_from:
            start, _ = self._period(compare_from, compare_from)
            end = start + (last - first)
            if (first.day, start.day) == (1, 1) and (last + timedelta(days=1)).day == 1:
                # Whole months aren't all the same length.
                months = (last.year - first.year) * 12 + last.month - first.month + 1
                year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
                end = date(year, month + 1, 1) - timedelta(days=1)
            before = self._entries(start, end, categories, text, direction)
            lines += [f"Compared with {start} to {end}:", *self._total_lines(before, direction)]
            lines += self._difference_lines(entries, before, direction)
        return "\n".join(lines + notes)

    def _difference_lines(self, entries: list[Entry], before: list[Entry], direction) -> list[str]:
        now, then = self._totals(entries), self._totals(before)
        lines = []
        for currency in {**now, **then}:
            for i, (way, word) in enumerate((("out", "spent"), ("in", "received"))):
                if direction and direction != way:
                    continue
                a, b = now.get(currency, (0, 0))[i], then.get(currency, (0, 0))[i]
                percent = f" ({abs(a - b) * 100 // b}%)" if b else ""
                change = f"{money(abs(a - b), currency)}{percent} {'more' if a > b else 'less'} than" if a != b else "the same as"
                lines.append(f"They {word} {change} in the earlier period.")
        return lines

    def _total_lines(self, entries: list[Entry], direction) -> list[str]:
        if not entries:
            return ["No matching transactions."]
        lines = []
        for currency, (out, into) in self._totals(entries).items():
            parts = []
            if direction != "in":
                parts.append(f"{money(out, currency)} spent")
            if direction != "out":
                parts.append(f"{money(into, currency)} received")
            if not direction:
                parts.append(f"{money(into - out, currency)} difference")
            lines.append(f"{', '.join(parts)}, in {sum(e.currency == currency for e in entries)} transactions.")
        return lines

    def _group_lines(self, entries: list[Entry], group_by: str) -> list[str]:
        groups: dict[tuple[str, str], list[Entry]] = {}
        for e in entries:
            name = {"category": e.category, "payee": payee(e.text), "month": f"{e.day:%Y-%m}"}[group_by]
            groups.setdefault((name, e.currency), []).append(e)
        totals = [(name, currency, *self._totals(found)[currency]) for (name, currency), found in groups.items()]
        totals.sort(key=(lambda t: t[0]) if group_by == "month" else (lambda t: -max(t[2], t[3])))
        lines = [
            f"- {name}: " + ", ".join(
                f"{money(amount, currency)} {word}" for amount, word in ((out, "spent"), (into, "received")) if amount
            )
            for name, currency, out, into in totals[:MAX_GROUPS]
        ]
        if len(totals) > MAX_GROUPS:
            lines.append(f"{len(totals) - MAX_GROUPS} smaller groups aren't shown.")
        return lines

    def _list_transactions(self, first_day, last_day, direction=None, categories=None, text=None, order="biggest") -> str:
        first, last = self._period(first_day, last_day)
        notes = self._statement_notes()
        entries = self._entries(first, last, categories, text, direction)
        entries.sort(key=(lambda e: -e.day.toordinal()) if order == "latest" else (lambda e: -abs(e.amount)))
        lines = [f"From {first} to {last}:", *self._total_lines(entries, direction)]
        lines += [
            f"- {e.day:%A %Y-%m-%d}: {money(abs(e.amount), e.currency)} {'out' if e.amount < 0 else 'in'}, "
            f"{hide_numbers(e.text)[:120]} ({e.category})"
            for e in entries[:MAX_TRANSACTIONS]
        ]
        if len(entries) > MAX_TRANSACTIONS:
            lines.append(f"{len(entries) - MAX_TRANSACTIONS} more aren't shown, but they are in the total.")
        return "\n".join(lines + notes)

    def _list_regular_payments(self) -> str:
        notes = self._statement_notes()
        found = self.money.regular_payments()
        if not found:
            return "\n".join(["No regular payments were found. It takes at least two months of statements.", *notes])
        lines = [
            f"- {hide_numbers(p['text'])[:80]}: {money(round(p['amount']), p['currency'])} every {p['every']}, {p['times']} times, "
            f"last on {p['last']:%Y-%m-%d} ({p['category']})"
            for p in found[:MAX_TRANSACTIONS]
        ]
        for currency in {p["currency"] for p in found}:
            monthly = sum(p["amount"] for p in found if p["currency"] == currency and p["every"] == "month")
            if monthly:
                lines.append(f"The monthly ones come to {money(monthly, currency)} a month.")
        return "\n".join(["Payments that repeat:", *lines, *notes])

    def _set_money_category(self, text, category) -> str:
        words, category = str(text).strip()[:80], str(category).strip().lower()
        if len(words) < 3:
            raise ToolError("Give the shop or person's name.")
        if category not in CATEGORIES:
            raise ToolError(f"There is no category called {category}. Use one of: {', '.join(CATEGORIES)}.")
        self._statement_notes()
        count = self.money.set_category(words, category)
        self.changes.append(f"{words} counts as {category} now.")
        return f"{words} counts as {category} now. That covers {count} transactions so far."

    def _set_budget(self, category, amount) -> str:
        category = str(category).strip().lower()
        if category not in (EVERYTHING, *CATEGORIES) or category in ("income", OWN_TRANSFERS):
            raise ToolError(f"There can't be a budget for {category}. Use {EVERYTHING} or one of: {', '.join(CATEGORIES)}.")
        try:
            limit = round(float(str(amount).replace(",", "")) * 100)
        except (ValueError, OverflowError) as e:
            raise ToolError("Write amount as a number, such as 50000.") from e
        if limit < 0:
            raise ToolError("amount can't be below 0.")
        self.money.update()
        before = {b.category: b.limit for b in self.money.budgets(date.today())}
        if not limit:
            if category not in before:
                raise ToolError(f"There is no budget for {category}.")
            self.money.set_budget(category, 0)
            self.changes.append(f"The {category} budget is gone.")
            return self.changes[-1]
        self.money.set_budget(category, limit)
        newest = self.money.newest_day()
        month = newest or date.today()
        # They hear how they're doing now, so don't warn them about the same thing a moment later.
        self.money.warnings(date.today(), category)
        budget = next(b for b in self.money.budgets(month) if b.category == category)
        self.changes.append(f"The {category} budget is {money(limit, budget.currency)} a month.")
        if not newest:
            return f"{self.changes[-1]} There are no bank statements yet, so tell them to put one in {self.money.folder}."
        return (
            f"{self.changes[-1]}\nIn {month:%B %Y}, up to {month:%Y-%m-%d}: {budget}.\n"
            "They're warned when a new statement or alert email shows they're close or over."
        )

    def _check_budgets(self, month=None) -> str:
        notes = self._statement_notes()
        day = self.money.newest_day()
        if month:
            day, _ = self._period(f"{str(month)[:7]}-01", f"{str(month)[:7]}-01")
        found = self.money.budgets(day)
        if not found:
            return "There are no budgets yet. They can set one, such as 50,000 a month for eating out."
        return "\n".join([f"Monthly budgets in {day:%B %Y}:", *(f"- {b}" for b in found), *notes])

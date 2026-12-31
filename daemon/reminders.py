"""Reminders, kept in a small database on this computer."""

import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

DATABASE = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "gideon" / "gideon.db"
REPEATS = ("daily", "weekdays", "weekly")


def describe(when: datetime, now: datetime | None = None) -> str:
    """A time the way a person would say it: "tomorrow at 09:00"."""
    now = now or datetime.now()
    days = (when.date() - now.date()).days
    day = {-1: "yesterday", 0: "today", 1: "tomorrow"}.get(days)
    if day is None:
        day = f"on {when:%A} {when.day} {when:%B}" + (f" {when.year}" if when.year != now.year and days > 31 else "")
    return f"{day} at {when:%H:%M}"


def next_time(when: datetime, repeat: str, now: datetime) -> datetime:
    """The first repeat after `now`, at the same time of day."""
    step = timedelta(days=7 if repeat == "weekly" else 1)
    while when <= now or (repeat == "weekdays" and when.weekday() >= 5):
        when += step
    return when


class Reminders:
    """Times are local, so "every day at 8" stays at 8 when the clocks change.

    A reminder is `waiting` until its time, then `due` until the user deals with it.
    """

    def __init__(self, path: Path | str = DATABASE):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                at TEXT NOT NULL,
                repeat TEXT,
                state TEXT NOT NULL DEFAULT 'waiting'
            )"""
        )
        if path != ":memory:":
            os.chmod(path, 0o600)

    def add(self, text: str, at: datetime, repeat: str | None = None, state: str = "waiting") -> int:
        with self.db:
            return self.db.execute(
                "INSERT INTO reminders (text, at, repeat, state) VALUES (?, ?, ?, ?)",
                (text, at.isoformat(timespec="seconds"), repeat, state),
            ).lastrowid

    def all(self, state: str | None = None) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM reminders WHERE state = ? OR ? IS NULL ORDER BY at, id", (state, state)
        )
        return [{**row, "at": datetime.fromisoformat(row["at"])} for row in map(dict, rows)]

    def remove(self, reminder_id: int):
        with self.db:
            self.db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))

    def move(self, reminder_id: int, at: datetime):
        with self.db:
            self.db.execute(
                "UPDATE reminders SET at = ?, state = 'waiting' WHERE id = ?",
                (at.isoformat(timespec="seconds"), reminder_id),
            )

    def collect_due(self, now: datetime | None = None) -> list[dict]:
        """Marks reminders whose time has come as due, and returns them."""
        now = now or datetime.now()
        ready = [r for r in self.all("waiting") if r["at"] <= now]
        with self.db:
            for r in ready:
                if r["repeat"]:
                    # The repeating one moves on, and leaves a one-off behind to deal with.
                    self.db.execute(
                        "UPDATE reminders SET at = ? WHERE id = ?",
                        (next_time(r["at"], r["repeat"], now).isoformat(timespec="seconds"), r["id"]),
                    )
                    r["id"] = self.db.execute(
                        "INSERT INTO reminders (text, at, state) VALUES (?, ?, 'due')",
                        (r["text"], r["at"].isoformat(timespec="seconds")),
                    ).lastrowid
                else:
                    self.db.execute("UPDATE reminders SET state = 'due' WHERE id = ?", (r["id"],))
        return ready

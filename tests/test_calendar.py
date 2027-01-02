"""Google Calendar, against a stand-in for Google. Run with: python -m unittest discover tests"""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))

import google_calendar
from google_calendar import CalendarError
from reminders import Reminders
from tools import Toolbox, _week


def timed(title, start, end, **extra):
    return {"summary": title, "start": {"dateTime": start}, "end": {"dateTime": end}, **extra}


class FakeGoogle(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        google = self.server
        path, query = unquote(urlparse(self.path).path), parse_qs(urlparse(self.path).query)
        google.requests.append((path, query, self.headers["Authorization"]))
        if google.problem:
            self.reply(google.problem[1], google.problem[0])
        elif path == "/users/me/calendarList":
            self.reply(
                {"items": [{"id": "me@x.com", "primary": True}, {"id": "team#1", "selected": True}, {"id": "hidden"}]}
            )
        else:
            pages = google.events.get(path.split("/")[2], [[]])
            page = int(query.get("pageToken", ["0"])[0])
            more = {"nextPageToken": str(page + 1)} if page + 1 < len(pages) else {}
            self.reply({"items": pages[page], **more})

    def do_POST(self):
        google = self.server
        form = parse_qs(self.rfile.read(int(self.headers["content-length"])).decode())
        google.requests.append(("/token", form, None))
        if google.expired:
            self.reply({"error": "invalid_grant"}, 400)
        else:
            self.reply(
                {"access_token": "new", "expires_in": 3600, "refresh_token": "lasting", "token_type": "Bearer"}
                | {"scope": google.scope}
            )


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.google = ThreadingHTTPServer(("127.0.0.1", 0), FakeGoogle)
        self.google.requests, self.google.events = [], {}
        self.google.problem, self.google.expired = None, False
        self.google.scope = " ".join(google_calendar.SCOPES)
        threading.Thread(target=self.google.serve_forever, args=(0.01,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.google.server_port}"
        folder = tempfile.TemporaryDirectory()
        self.config = Path(folder.name) / "gideon"
        self.config.mkdir()
        self.token_file = self.config / "google_token.json"
        for change in (
            patch.multiple(
                google_calendar,
                API=self.url,
                CONFIG=self.config,
                CLIENT_FILE=self.config / "google_client.json",
                TOKEN_FILE=self.token_file,
            ),
            # Google's library ignores the address in the file when renewing access.
            patch("google.oauth2.credentials._GOOGLE_OAUTH2_TOKEN_ENDPOINT", f"{self.url}/token"),
            patch.dict(
                os.environ, {"TZ": "Africa/Lagos", "NO_PROXY": "127.0.0.1", "OAUTHLIB_INSECURE_TRANSPORT": "1"}
            ),
        ):
            change.start()
            self.addCleanup(change.stop)
        if not hasattr(time, "tzset"):
            self.skipTest("Windows can't change the time zone for one program")
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(folder.cleanup)
        self.addCleanup(self.google.server_close)
        self.addCleanup(self.google.shutdown)
        self.save_token()

    def save_token(self, expiry="2099-01-01T00:00:00Z"):
        self.token_file.write_text(
            json.dumps(
                {"token": "old", "refresh_token": "lasting", "token_uri": f"{self.url}/token", "client_id": "id"}
                | {"client_secret": "secret", "expiry": expiry}
            )
        )

    def read(self, first="2027-01-04", last="2027-01-04"):
        return google_calendar.events(date.fromisoformat(first), date.fromisoformat(last))

    def test_reads_every_shown_calendar_in_order_and_local_time(self):
        standup = timed("Standup", "2027-01-04T09:00:00Z", "2027-01-04T09:30:00Z")
        self.google.events = {
            "me@x.com": [
                [standup, {"summary": "Trip", "start": {"date": "2027-01-04"}, "end": {"date": "2027-01-07"}}],
                [timed("Dinner", "2027-01-04T20:00:00+01:00", "2027-01-04T22:00:00+01:00", location="Nok,\nLagos")],
            ],
            "team#1": [[standup, {"start": {"dateTime": "2027-01-04T07:00:00Z"}, "end": {"dateTime": "2027-01-04T08:00:00Z"}}]],
        }
        found = self.read()
        self.assertEqual([e["title"] for e in found], ["Trip", "Busy", "Standup", "Dinner"])
        self.assertEqual(found[0]["end"], datetime(2027, 1, 6))
        self.assertEqual(found[2]["start"], datetime(2027, 1, 4, 10, 0))  # Lagos is an hour ahead
        self.assertEqual(found[3]["location"], "Nok, Lagos")
        self.assertFalse([path for path, _, _ in self.google.requests if "hidden" in path])
        query = next(q for path, q, _ in self.google.requests if "me@x.com" in path)
        self.assertEqual(query["timeMin"], ["2027-01-04T00:00:00+01:00"])

    def test_leaves_out_declined_cancelled_and_working_location(self):
        at = ("2027-01-04T09:00:00Z", "2027-01-04T10:00:00Z")
        self.google.events["me@x.com"] = [
            [
                timed("Declined", *at, attendees=[{"self": True, "responseStatus": "declined"}]),
                timed("Cancelled", *at, status="cancelled"),
                timed("Home", *at, eventType="workingLocation"),
                timed("Someone else declined", *at, attendees=[{"responseStatus": "declined"}]),
            ]
        ]
        self.assertEqual([e["title"] for e in self.read()], ["Someone else declined"])

    def test_renews_access_and_keeps_it_private(self):
        self.save_token(expiry="2020-01-01T00:00:00Z")
        self.read()
        self.read()
        self.assertEqual([path for path, _, _ in self.google.requests].count("/token"), 1)
        self.assertEqual(self.google.requests[-1][2], "Bearer new")
        self.assertEqual(self.token_file.stat().st_mode & 0o777, 0o600)

    def test_explains_problems(self):
        def check(words):
            with self.assertRaises(CalendarError) as caught:
                self.read()
            self.assertIn(words, str(caught.exception))

        self.google.problem = (401, {})
        check("connecting again")
        self.google.problem = (403, {"error": {"errors": [{"reason": "accessNotConfigured"}]}})
        check("isn't turned on")
        self.google.problem = (500, {})
        check("returned an error (500)")
        self.google.problem, self.google.expired = None, True
        self.save_token(expiry="2020-01-01T00:00:00Z")
        check("connecting again")
        self.save_token()
        with patch.object(google_calendar, "API", "http://127.0.0.1:9"):
            check("can't be reached")
        self.token_file.write_text("broken")
        check("connecting again")
        self.token_file.unlink()
        check("isn't connected yet")

    def connect(self, kind="installed"):
        (self.config / "google_client.json").write_text(
            json.dumps(
                {
                    kind: {"client_id": "id", "client_secret": "secret", "redirect_uris": ["http://localhost"]}
                    | {"auth_uri": f"{self.url}/auth", "token_uri": f"{self.url}/token"}
                }
            )
        )

        class Browser:
            def open(browser, url, **_):
                browser.asked = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
                back = {"code": "code", "state": browser.asked["state"], "scope": self.google.scope}
                threading.Thread(target=requests.get, args=(browser.asked["redirect_uri"], back)).start()

        browser = Browser()
        with patch("webbrowser.get", return_value=browser), patch("builtins.print"):
            google_calendar.connect()
        return browser.asked

    def test_connects(self):
        self.token_file.unlink()
        asked = self.connect()
        self.assertEqual(set(asked["scope"].split()), set(google_calendar.SCOPES))
        self.assertTrue(all(scope.endswith(".readonly") for scope in google_calendar.SCOPES))
        self.assertEqual((asked["access_type"], asked["code_challenge_method"]), ("offline", "S256"))
        self.assertTrue(asked["redirect_uri"].startswith("http://127.0.0.1:"))
        self.assertEqual(self.token_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.read(), [])

    def test_connecting_needs_both_permissions_and_a_desktop_client(self):
        self.token_file.unlink()
        self.google.scope = google_calendar.SCOPES[0]
        with self.assertRaisesRegex(CalendarError, "tick them all"):
            self.connect()
        with self.assertRaisesRegex(CalendarError, "Desktop app"):
            self.connect(kind="web")
        self.assertFalse(self.token_file.exists())


class CalendarToolTest(unittest.TestCase):
    def setUp(self):
        self.tools = Toolbox(Reminders(":memory:"), "what's on my calendar tomorrow")

    def run_with(self, found, **arguments):
        with patch.object(google_calendar, "events", side_effect=found if isinstance(found, Exception) else [found]):
            return self.tools.run("list_events", {"first_day": "2027-01-04", "days": 1, **arguments})

    def test_describes_events(self):
        event = {"title": "Standup", "location": "", "all_day": False}
        event |= {"start": datetime(2027, 1, 4, 9), "end": datetime(2027, 1, 4, 9, 30)}
        self.assertRegex(self.run_with([event])[0], r"Monday 2027-01-04( \(.*\))?, 09:00 to 09:30: Standup")
        self.assertIn("10 later events aren't shown", self.run_with([event] * 50)[0])
        self.assertIn("Nothing is on the calendar", self.run_with([])[0])
        self.assertEqual(self.run_with(CalendarError("Not connected.")), ("Not connected. Tell the user this if they ask about it.", True))
        self.assertTrue(self.run_with([], first_day="soon")[1])

    def test_spots_invented_answers(self):
        self.assertTrue(self.tools.is_unbacked("You have a meeting at nine."))
        self.assertTrue(self.tools.is_unbacked("Nothing is on tomorrow."))
        self.assertFalse(self.tools.is_unbacked("I can't add events yet."))
        self.run_with([])
        self.assertFalse(self.tools.is_unbacked("You have a meeting scheduled at nine."))
        self.assertTrue(self.tools.is_unbacked("I've added lunch to your calendar."))
        self.assertTrue(self.tools.is_unbacked("I'll remind you before the meeting."))
        self.tools.request = "what reminders do I have"
        self.tools.read_calendar = False
        self.assertFalse(self.tools.is_unbacked("You have a reminder for your dentist appointment on Sunday."))

    def test_names_the_week(self):
        with patch("tools.date", wraps=date) as today:
            today.today.return_value = date(2027, 1, 1)  # a Friday
            days = {1: " (today)", 2: " (tomorrow)", 3: " (this week)", 4: " (next week)", 10: " (next week)", 11: ""}
            for day, name in days.items():
                self.assertEqual(_week(date(2027, 1, day)), name)

    def test_looks_ahead_for_the_offline_model(self):
        with patch.object(google_calendar, "events", return_value=[]) as events:
            self.assertIn("Nothing is on", asyncio.run(self.tools.calendar_note()))
            self.tools.request = "help me name a bakery"
            self.assertIsNone(asyncio.run(self.tools.calendar_note()))
        self.assertEqual(events.call_count, 1)

    def test_before_an_event_is_not_from_now(self):
        self.tools.request = "remind me half an hour before the client call"
        self.assertTrue(self.tools.run("set_reminder", {"text": "call", "in_minutes": 30})[1])


if __name__ == "__main__":
    unittest.main()

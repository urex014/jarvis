"""Reads events from Google Calendar. It can't change anything: that's all the access it asks Google for.

Run this file to connect an account. See "Connect Google Calendar" in the README.
"""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
from pathlib import Path
from urllib.parse import quote

import requests
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gideon"
CLIENT_FILE = CONFIG / "google_client.json"
TOKEN_FILE = CONFIG / "google_token.json"
SCOPES = [
    "https://www.googleapis.com/auth/calendar.events.readonly",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
]
API = "https://www.googleapis.com/calendar/v3"
TIMEOUT = 10  # seconds
# Only what's needed to answer. Descriptions and guest lists never leave Google.
EVENT_FIELDS = "nextPageToken,items(summary,location,start,end,status,eventType,attendees(self,responseStatus))"


class CalendarError(Exception):
    """Why the calendar couldn't be read, in words for the user."""


def events(first: date, last: date) -> list[dict]:
    """Every event from `first` to `last`, both included, as `{title, location, start, end, all_day}`.

    Times are local. The end of an all-day event is its last day.
    """
    token = _access_token()
    window = {
        "timeMin": datetime.combine(first, time.min).astimezone().isoformat(),
        "timeMax": datetime.combine(last, time.max).astimezone().isoformat(),
    }
    calendars = [
        c["id"]
        for c in _get_all(token, "users/me/calendarList", {"fields": "nextPageToken,items(id,selected,primary)"})
        if c.get("selected") or c.get("primary")
    ]
    query = {**window, "singleEvents": "true", "orderBy": "startTime", "maxResults": 250, "fields": EVENT_FIELDS}
    with ThreadPoolExecutor(max_workers=4) as pool:
        per_calendar = pool.map(lambda id: _get_all(token, f"calendars/{quote(id, safe='')}/events", query), calendars)
        found = [_event(e) for items in per_calendar for e in items if _matters(e)]
    # An invitation can be in several calendars.
    unique = {(e["title"], e["start"], e["end"]): e for e in found}
    return sorted(unique.values(), key=lambda e: (e["start"], not e["all_day"]))


def _matters(event: dict) -> bool:
    declined = any(a.get("self") and a.get("responseStatus") == "declined" for a in event.get("attendees", []))
    return not declined and event.get("status") != "cancelled" and event.get("eventType") != "workingLocation"


def _event(event: dict) -> dict:
    all_day = "date" in event["start"]
    if all_day:
        start = datetime.fromisoformat(event["start"]["date"])
        # Google gives the day after the last one.
        end = datetime.fromordinal(max(start.toordinal(), date.fromisoformat(event["end"]["date"]).toordinal() - 1))
    else:
        start, end = (
            datetime.fromisoformat(event[side]["dateTime"]).astimezone().replace(tzinfo=None) for side in ("start", "end")
        )
    return {
        "title": " ".join(event.get("summary", "Busy").split()),
        "location": " ".join(event.get("location", "").split()),
        "start": start,
        "end": end,
        "all_day": all_day,
    }


def _get_all(token: str, path: str, query: dict) -> list[dict]:
    items, page = [], None
    try:
        while True:
            reply = requests.get(
                f"{API}/{path}",
                params={**query, **({"pageToken": page} if page else {})},
                headers={"Authorization": f"Bearer {token}"},
                timeout=TIMEOUT,
            )
            if reply.status_code == 401:
                raise CalendarError("Google Calendar needs connecting again. Run scripts/connect_calendar.sh.")
            if reply.status_code == 403 and "accessNotConfigured" in reply.text:
                raise CalendarError("The Google Calendar API isn't turned on in your Google Cloud project.")
            if not reply.ok:
                raise CalendarError(f"Google Calendar returned an error ({reply.status_code}).")
            body = reply.json()
            items += body.get("items", [])
            page = body.get("nextPageToken")
            if not page:
                return items
    except requests.RequestException as e:
        raise CalendarError("Google Calendar can't be reached right now.") from e


def _access_token() -> str:
    try:
        credentials = Credentials.from_authorized_user_file(TOKEN_FILE)
    except FileNotFoundError as e:
        raise CalendarError("Google Calendar isn't connected yet. Run scripts/connect_calendar.sh.") from e
    except ValueError as e:
        raise CalendarError("Google Calendar needs connecting again. Run scripts/connect_calendar.sh.") from e
    if not credentials.valid:
        try:
            credentials.refresh(Request())
        except RefreshError as e:
            if e.retryable:
                raise CalendarError("Google Calendar can't be reached right now.") from e
            raise CalendarError("Google Calendar needs connecting again. Run scripts/connect_calendar.sh.") from e
        except GoogleAuthError as e:
            raise CalendarError("Google Calendar can't be reached right now.") from e
        _save(credentials)
    return credentials.token


def _save(credentials: Credentials):
    CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = TOKEN_FILE.with_suffix(".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(credentials.to_json())
    new.replace(TOKEN_FILE)


def connect(**options):
    """Opens Google's sign-in page in the browser and keeps the access it gives."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    try:
        kind = next(iter(json.loads(CLIENT_FILE.read_text())), None)
    except FileNotFoundError:
        raise CalendarError(f"Save your Google client file as {CLIENT_FILE} first. The README explains how.") from None
    except (ValueError, TypeError):
        kind = None
    if kind != "installed":
        raise CalendarError(f"{CLIENT_FILE} isn't a client file for a desktop app. Create one of the type Desktop app.")

    # Google lets people untick permissions, which the library would otherwise report as a crash.
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    flow = InstalledAppFlow.from_client_secrets_file(CLIENT_FILE, SCOPES)
    credentials = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        authorization_prompt_message="Sign in with Google in your browser. If it didn't open, visit:\n{url}",
        success_message="Gideon is connected. You can close this tab.",
        timeout_seconds=300,
        prompt="consent",  # without this, Google leaves out the lasting token when connecting again
        **options,
    )
    missing = set(SCOPES) - set(credentials.granted_scopes or SCOPES)
    if missing:
        raise CalendarError("Gideon needs both permissions on Google's page. Run this again and tick both.")
    _save(credentials)


def main():
    try:
        connect()
        today = events(date.today(), date.today())
    except CalendarError as e:
        sys.exit(str(e))
    except Exception as e:
        sys.exit(f"Google sign-in didn't finish: {e}")
    print(f"Connected. You have {len(today)} event{'' if len(today) == 1 else 's'} today.")


if __name__ == "__main__":
    main()

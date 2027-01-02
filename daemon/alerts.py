"""Reads GTBank's alert emails from Gmail, so spending is known before the next statement.

It only looks for messages from the bank. Run this file to connect Gmail. See "Connect Gmail" in the README.
"""

import base64
import binascii
import html
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parseaddr

import requests

from google_account import CLIENT_FILE, CONFIG, GoogleAccount
from paths import command
from statements import find_day

TOKEN_FILE = CONFIG / "gmail_token.json"
# Google has no permission for one sender only, so this is the smallest that can read an alert.
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
API = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
TIMEOUT = 15  # seconds
BATCH = 100  # messages to read before saving
SENDER = "gens@gtbank.com"
BANK_DOMAIN = "gtbank.com"

LABELS = (
    "Account Number|Transaction Location|Description|Amount|Value Date|Remarks|Time of Transaction|Document Number|"
    "Current Balance|Available Balance"
)
FIELD = re.compile(rf"^\W*({LABELS})\s*:?\s*(.*)$", re.IGNORECASE)
DIRECTION = re.compile(r"\b(debit|credit)\s+transaction\b|\[\s*(debit|credit)\s*:", re.IGNORECASE)
AMOUNT = re.compile(r"^(?P<currency>[A-Z]{3}|₦)?\s*(?P<sign>-)?\s*(?P<whole>\d[\d,]*|(?=\.))(?:\.(?P<part>\d{1,2}))?\s*(?P<after>CR|DR)?$", re.I)


class AlertError(Exception):
    """Why alerts couldn't be read, in words for the user."""


class GmailExpired(AlertError):
    """Only connecting again helps."""


@dataclass(frozen=True)
class Alert:
    day: date
    text: str
    amount: int  # in cents or kobo, and negative for money out
    balance: int | None
    account: str  # the last four digits
    currency: str
    reference: str  # tells two equal payments apart


@dataclass
class Fetched:
    alerts: dict[str, Alert]  # by message id
    other: set[str]  # messages that aren't about a payment
    unverified: set[str]  # messages that only claim to be from the bank
    unreadable: set[str]  # alerts in a form this doesn't know
    more: bool  # whether some are left for the next call


def is_connected() -> bool:
    return TOKEN_FILE.exists()


def fetch(since: date, known: set[str]) -> Fetched:
    """The alerts that came on `since` or later, apart from the messages in `known`."""
    token = _account().access_token()
    ids, page = [], None
    while True:
        query = {"q": f"from:{SENDER} after:{since:%Y/%m/%d}", "maxResults": 500, "fields": "messages/id,nextPageToken"}
        body = _get(token, "", {**query, **({"pageToken": page} if page else {})})
        ids += [m["id"] for m in body.get("messages", [])]
        page = body.get("nextPageToken")
        if not page:
            break
    left = [id for id in reversed(ids) if id not in known]  # oldest first
    new = left[:BATCH]
    found = Fetched({}, set(), set(), set(), more=len(left) > BATCH)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for id, message in zip(new, pool.map(lambda id: _get(token, f"/{id}", {"format": "full"}), new)):
            headers = [(h["name"].lower(), h["value"]) for h in message["payload"].get("headers", [])]
            if not is_from_bank(headers):
                found.unverified.add(id)
                continue
            sent = datetime.fromtimestamp(int(message["internalDate"]) / 1000).date()
            subject = next((value for name, value in headers if name == "subject"), "")
            text = body_text(message["payload"])
            if alert := parse(subject, text, sent):
                found.alerts[id] = alert
            elif DIRECTION.search(f"{subject}\n{text}") and re.search(r"Account Number", text, re.I):
                found.unreadable.add(id)
            else:
                found.other.add(id)
    return found


def is_from_bank(headers: list[tuple[str, str]]) -> bool:
    """Anyone can write the bank's address as the sender, so go by what Google checked when the message arrived."""
    senders = [parseaddr(value)[1].lower() for name, value in headers if name == "from"]
    if senders != [SENDER]:
        return False
    # Google adds its own result above any the sender put in.
    checks = next((value for name, value in headers if name == "authentication-results"), "")
    if not re.match(r"\s*mx\.google\.com\s*;", checks):
        return False
    checks = re.sub(r"\([^()]*\)", " ", checks).lower()
    bank = rf"(?:[\w.-]+\.)?{re.escape(BANK_DOMAIN)}(?![\w.-])"
    return any(
        re.search(pattern, part.strip())
        for part in checks.split(";")
        for pattern in (
            rf"^dmarc=pass\b.*\bheader\.from={bank}",
            rf"^dkim=pass\b.*\bheader\.(?:i=\S*@|d=){bank}",
            rf"^spf=pass\b.*\bsmtp\.mailfrom=(?:\S*@)?{bank}",
        )
    )


def body_text(payload: dict) -> str:
    """The message as lines of text, with each cell of a table on its own line."""
    parts, texts = [payload], {}
    while parts:
        part = parts.pop(0)
        parts += part.get("parts", [])
        kind, data = part.get("mimeType", ""), part.get("body", {}).get("data")
        if kind in ("text/plain", "text/html") and data and not part.get("filename"):
            charset = next((m[1] for h in part.get("headers", []) if h["name"].lower() == "content-type"
                            and (m := re.search(r'charset="?([\w-]+)', h["value"], re.I))), "utf-8")
            try:
                raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
                texts.setdefault(kind, raw.decode(charset, "replace"))
            except (binascii.Error, LookupError):
                continue
    if page := texts.get("text/html"):
        page = re.sub(r"(?is)<(style|script)\b.*?</\1>|<!--.*?-->", " ", page)
        page = re.sub(r"\s+", " ", page)
        page = re.sub(r"(?i)</?(td|th|tr|table|p|div|br|li|h\d)\b[^>]*>", "\n", page)
        text = html.unescape(re.sub(r"<[^>]+>", "", page))
    else:
        text = texts.get("text/plain", "")
    lines = (" ".join(line.split()) for line in text.replace("\xa0", " ").split("\n"))
    return "\n".join(line for line in lines if line)


def parse(subject: str, text: str, sent: date) -> Alert | None:
    """The payment an alert is about, or None if it isn't completely clear."""
    fields: dict[str, str] = {}
    label = None
    for line in text.split("\n"):
        if found := FIELD.match(line):
            label = found[1].lower()
            if label in fields:
                return None  # two payments in one message, or someone's text made to look like a field
            fields[label] = found[2].strip()
        elif label and not fields[label] and line.strip(": "):
            fields[label] = line.strip(": ")
    ways = {(m[1] or m[2]).lower() for m in DIRECTION.finditer(f"{subject}\n{text.split('Account Number')[0]}")}
    amount = _money(fields.get("amount", ""))
    account = re.search(r"(\d{4})$", fields.get("account number", ""))
    if len(ways) != 1 or not amount or amount[0] <= 0 or not account:
        return None
    balance = _money(fields.get("current balance", ""))
    day = find_day(fields.get("value date", "")) or sent
    # A value date far from the email would put the payment in the wrong month.
    if abs((sent - day).days) > 31:
        day = sent
    description = " ".join(fields[name] for name in ("description", "remarks") if fields.get(name))
    return Alert(
        day,
        description[:300],
        -amount[0] if ways == {"debit"} else amount[0],
        balance[0] if balance else None,
        account[1],
        amount[1] or "NGN",
        "|".join(fields.get(name, "") for name in ("document number", "time of transaction")),
    )


def _money(text: str) -> tuple[int, str] | None:
    """Alerts leave out zeros, so "6000", "12.5" and ".14" are all amounts."""
    found = AMOUNT.match(text.strip())
    if not found or not (found["whole"] or found["part"]):
        return None
    amount = int((found["whole"] or "0").replace(",", "")) * 100 + int((found["part"] or "0").ljust(2, "0"))
    negative = found["sign"] or (found["after"] or "").upper() == "DR"
    return -amount if negative else amount, (found["currency"] or "").upper().replace("₦", "NGN")


def _get(token: str, path: str, query: dict) -> dict:
    try:
        reply = requests.get(API + path, params=query, headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise _account().unreachable() from e
    if reply.status_code == 401:
        raise _account().needs_connecting()
    if reply.status_code == 403 and "accessNotConfigured" in reply.text:
        raise AlertError("The Gmail API isn't turned on in your Google Cloud project.")
    if not reply.ok:
        raise AlertError(f"Gmail returned an error ({reply.status_code}).")
    return reply.json()


def _account() -> GoogleAccount:
    return GoogleAccount("Gmail", command("connect gmail"), SCOPES, CLIENT_FILE, TOKEN_FILE, AlertError, GmailExpired)


def connect(**options):
    _account().connect(**options)


def main():
    from money import Money

    try:
        connect()
        problems = Money().read_alerts(date.today())
    except AlertError as e:
        sys.exit(str(e))
    except Exception as e:
        sys.exit(f"Google sign-in didn't finish: {e}")
    print("Connected.", Money().alert_summary(), *problems)


if __name__ == "__main__":
    main()

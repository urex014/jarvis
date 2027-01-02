"""GTBank's alert emails, against a stand-in for Gmail. Run with: python -m unittest discover tests"""

import asyncio
import base64
import json
import logging
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

sys.path[:0] = [str(Path(__file__).resolve().parent.parent / "daemon"), str(Path(__file__).resolve().parent)]

import agent as agent_module
import alerts
from money import Money
from paths import command
from reminders import Reminders
from test_money import statement
from tools import Toolbox

logging.disable(logging.CRITICAL)
GOOD = "mx.google.com; dkim=pass header.i=@gtbank.com header.s=s1; spf=pass (google.com: ok) smtp.mailfrom=GeNS@gtbank.com"


def table(way="DEBIT", amount="NGN&nbsp;6000", day="2026-12-03", balance="NGN 94000.5", text="CHICKEN REPUBLIC IKEJA", document="1"):
    rows = {"Account Number": "******6789", "Transaction Location": "205", "Description": text, "Amount": amount,
            "Value Date": day, "Remarks": "", "Time of Transaction": "5:20:33 PM", "Document Number": document,
            "Current Balance": balance, "Available Balance": balance}
    cells = "".join(f"<tr><td>{k}</td><td>:</td><td>{v}</td></tr>" for k, v in rows.items())
    return ("<html><style>td {Amount: 1}</style><body><table><tr><td>Dear <b>ADA OBI</b></td></tr><tr><td>We wish to inform "
            f"you that a  {way}  transaction occurred on your account with us.</td></tr><tr><td><table>{cells}</table></td></tr>"
            "</table></body></html>")


def message(body, subject="Transaction Notification", sender="GTBank <GeNS@gtbank.com>", checks=GOOD, sent=date(2026, 12, 3), kind="html"):
    data = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    headers = {"Authentication-Results": checks, "From": sender, "Subject": subject}
    return {
        "internalDate": str(int(datetime(sent.year, sent.month, sent.day, 12).timestamp() * 1000)),
        "payload": {"mimeType": "multipart/mixed", "body": {}, "headers": [{"name": k, "value": v} for k, v in headers.items()],
                    "parts": [{"mimeType": f"text/{kind}", "body": {"data": data}, "headers": []}]},
    }


class FakeGmail(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        url, server = urlparse(self.path), self.server
        server.asked.append(self.path)
        status, body = server.status, {}
        if status == 200 and url.path == "/messages":
            # Newest first, a few to a page.
            ids, start = list(server.messages)[::-1], int(parse_qs(url.query).get("pageToken", ["0"])[0])
            body = {"messages": [{"id": id} for id in ids[start:start + 3]]}
            if start + 3 < len(ids):
                body["nextPageToken"] = str(start + 3)
        elif status == 200:
            body = server.messages[url.path.split("/")[-1]]
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


class AlertsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.gmail = ThreadingHTTPServer(("127.0.0.1", 0), FakeGmail)
        self.gmail.messages, self.gmail.asked, self.gmail.status = {}, [], 200
        threading.Thread(target=self.gmail.serve_forever, daemon=True).start()
        self.addCleanup(self.gmail.server_close)
        self.addCleanup(self.gmail.shutdown)
        token = self.folder / "token.json"
        expiry = datetime.fromtimestamp(time.time() + 3600 * 24).strftime("%Y-%m-%dT%H:%M:%SZ")
        token.write_text(json.dumps({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s", "expiry": expiry}))
        for name, value in (("API", f"http://127.0.0.1:{self.gmail.server_port}/messages"), ("TOKEN_FILE", token), ("BATCH", 2)):
            patcher = patch.object(alerts, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.money = Money(self.folder / "in", self.folder / "money.db")
        self.money.make_folder()

    def receive(self, *messages):
        for m in messages:
            self.gmail.messages[f"m{len(self.gmail.messages)}"] = m

    def read(self, today=date(2026, 12, 10)):
        return self.money.read_alerts(today)

    def all(self):
        return [(e.day, e.amount) for e in self.money.entries(date.min, date.max)]

    def test_reads_each_kind_of_alert(self):
        plain = """Guaranty Trust Bank electronic Notification Service(GeNS)
We wish to inform you that a CREDIT transaction occurred on your account with us.
  Account Number       : 1********6789
  Description          : TRANSFER FROM CHIDI EZE
  Amount               : NGN 1,250,000.75
  Value Date           : 07-Dec-2026
  Current Balance      : NGN 1,344,001.25"""
        paragraphs = """<p>A Debit transaction occurred on your account.</p><p>Account Number : ******6789</p>
<p>Description : INTEREST 01-11-2026 to 30-11-2026</p><p>Amount : .14</p><p>Current Balance : 48.5</p>"""
        sent = date(2026, 12, 8)
        self.receive(message(table()), message(plain, "GeNS Transaction Alert [Credit: NGN 1,250,000.75]", kind="plain"),
                     message(paragraphs, "GeNS Transaction Alert [Debit: .14]", sent=sent))
        self.assertEqual(self.read(), [])
        self.assertEqual(
            self.all(), [(date(2026, 12, 3), -600000), (date(2026, 12, 7), 125000075), (date(2026, 12, 8), -14)]
        )
        entry = self.money.entries(date.min, date.max)[0]
        self.assertEqual((entry.text, entry.currency, entry.category), ("CHICKEN REPUBLIC IKEJA", "NGN", "eating out"))

    def test_only_asks_for_the_banks_emails_and_reads_each_once(self):
        self.receive(*(message(table(document=str(n))) for n in range(7)))
        self.read()
        self.assertEqual(len(self.all()), 7)
        self.assertTrue(all("from:gens@gtbank.com" in parse_qs(urlparse(p).query)["q"][0] for p in self.gmail.asked if "?q=" in p))
        self.gmail.asked.clear()
        self.read()
        self.assertFalse([p for p in self.gmail.asked if "/messages/" in p])

    def test_ignores_emails_google_did_not_verify(self):
        forged = "mx.google.com; spf=pass smtp.mailfrom=a@evil.example; dmarc=fail header.from=gtbank.com"
        for checks in (forged, "", GOOD.replace("mx.google.com", "evil.example"), GOOD.replace("gtbank.com", "gtbank.com.evil.example"),
                       GOOD.replace("gtbank.com", "notgtbank.com"), "mx.google.com; spf=fail (x; dkim=pass header.i=@gtbank.com) smtp.mailfrom=b"):
            self.receive(message(table(), checks=checks))
        self.receive(message(table(), sender='"gens@gtbank.com" <a@evil.example>'))
        [problem] = self.read()
        self.assertIn("7 of your GTBank emails", problem)
        self.assertEqual((self.all(), self.read()), ([], []))

    def test_says_when_an_alert_cannot_be_read(self):
        two = table(text="x</td></tr><tr><td>Amount</td><td>:</td><td>NGN 5")
        self.receive(message(two), message(table(amount="NGN 5k")), message("<p>New branch opening hours</p>", "News"))
        self.assertIn("couldn't read 2 of", self.read()[0])
        self.assertEqual(self.all(), [])

    def test_same_alert_twice_counts_once_but_equal_payments_count(self):
        self.receive(message(table()), message(table()), message(table(document="2", balance="NGN 88000.5")))
        self.read()
        self.assertEqual(len(self.all()), 2)

    def test_a_statement_replaces_its_alerts(self):
        day = date(2026, 12, 3)
        self.receive(
            message(table(balance="NGN 94000")),
            # Dated a day later by the alert than by the statement.
            message(table(amount="NGN 1000", day="2026-12-05", balance="NGN 93000", document="2"), sent=day + timedelta(2)),
            message(table(amount="NGN 500", day="2026-12-06", balance="NGN 92500", document="3"), sent=day + timedelta(3)),
            # After the statement was downloaded, the same amount again on its last day.
            message(table(amount="NGN 500", day="2026-12-06", balance="NGN 92000", document="4"), sent=day + timedelta(3)),
            message(table(amount="NGN 250", day="2026-12-08", balance="NGN 91750", document="5"), sent=day + timedelta(5)),
        )
        self.read()
        self.assertEqual(sum(a for _, a in self.all()), -825000)
        statement(self.folder / "in" / "a.pdf", [
            (day, "KFC", -600000), (date(2026, 12, 4), "MTN", -100000), (date(2026, 12, 4), "SMS CHARGE", -5000),
            (date(2026, 12, 4), "REVERSAL", 5000), (date(2026, 12, 6), "KFC", -50000)], 10000000)
        self.assertEqual(self.money.update(), [])
        self.assertEqual(sum(a for _, a in self.all()), -825000)
        self.assertEqual(len(self.all()), 7)
        self.assertEqual(self.money.alert_period(), (date(2026, 12, 6), date(2026, 12, 10)))

    def test_works_without_statements_and_says_where_figures_come_from(self):
        self.receive(message(table()))
        self.read()
        tools = Toolbox(Reminders(":memory:"), "what did I spend?", money=self.money)
        result, failed = asyncio.run(tools.run_async("add_up_money", {"first_day": "2026-12-01", "last_day": "2026-12-31"}))
        self.assertFalse(failed)
        self.assertIn("6,000.00 spent", result)
        self.assertIn("alert emails, which can miss", result)

    def test_warns_about_a_budget_and_an_expired_sign_in_once(self):
        today = date.today()
        self.money.set_budget("eating out", 700000)
        self.receive(message(table(day=f"{today}"), sent=today))

        class App:
            def send_event(self, *args):
                return True

        async def run():
            agent = agent_module.Agent(App(), Reminders(":memory:"))
            agent.money = self.money
            with patch.object(agent_module, "CHECK_ALERTS_EVERY", 0.02):
                watcher = asyncio.create_task(agent.watch_alerts())
                await asyncio.sleep(0.5)
                self.gmail.status = 401
                await asyncio.sleep(0.5)
                watcher.cancel()
            return [r["text"] for r in agent.reminders.all("due")]

        budget, expired = asyncio.run(run())
        self.assertIn("used ₦6,000.00 of your ₦7,000.00 eating out budget", budget)
        self.assertEqual(expired, f"I can't see your bank alerts anymore. Gmail needs connecting again. Run {command('connect gmail')}.")

    def test_only_asks_to_read(self):
        self.assertEqual(alerts.SCOPES, ["https://www.googleapis.com/auth/gmail.readonly"])


if __name__ == "__main__":
    unittest.main()

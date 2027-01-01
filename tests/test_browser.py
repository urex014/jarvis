"""The browser, with real pages from a local server. Skipped if no browser is installed.

Run with: python -m unittest discover tests
"""

import asyncio
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))

import agent as agent_module
import browser as browser_module
from agent import Agent
from browser import BROWSERS, Browser, BrowserError
from reminders import Reminders
from tools import Toolbox

PAGES = {
    "/": """<title>Shop</title><h1>Shop</h1>
        <a href="/about">About us</a> <a href="/logout">Log out</a> <a href="/new" target="_blank">New tab</a>
        <a href="javascript:fetch('/hit-js')">Script link</a>
        <button aria-expanded="false" onclick="menu.hidden=false">Menu</button><p id="menu" hidden>Menu is open</p>
        <form action="/find" role="search"><input type="search" name="q" aria-label="Search the shop"></form>
        <form action="/send" method="post"><label>Message <textarea name="message"></textarea></label>
          <label>Email <input name="email"></label>
          <label>Password <input type="password" name="password"></label>
          <label>CVV <input name="x1"></label>
          <label>Card <input autocomplete="cc-number" name="card"></label>
          <label>Size <select name="size"><option>Small</option><option>Large</option></select></label>
          <button>Send</button></form>
        <button onclick="if (confirm('Really?')) fetch('/hit-confirm')">Delete all</button>""",
    "/about": "<title>About</title><p>We sell bread.</p>",
    "/new": "<title>New</title><p>Opened by a link.</p>",
    "/swap": """<title>Swap</title><button id="b">Show prices</button>
        <script>setTimeout(() => { b.textContent = 'Pay now'; b.onclick = () => fetch('/hit-pay') }, 700)</script>""",
    "/long": "<title>Long</title>" + "".join(f"<p>Line {n} of a long page</p>" for n in range(1500)),
}


class Site(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.hits.append(self.path)
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write(PAGES.get(self.path, f"<title>Other</title><p>{self.path[:20]}</p>").encode())

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"])).decode()
        self.server.hits.append(f"{self.path} {body}")
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>Sent</title><p>Thank you</p>")


@unittest.skipUnless(any(map(shutil.which, BROWSERS)), "no browser is installed")
class BrowserTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.site.hits = []
        threading.Thread(target=self.site.serve_forever, args=(0.01,), daemon=True).start()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        rules = f"--host-resolver-rules=MAP *.example 127.0.0.1:{self.site.server_port}"
        options = {"headless": True, "chromium_sandbox": os.geteuid() != 0, "args": [rules, "--no-proxy-server"]}
        for change in (
            patch.object(browser_module, "PROFILE", Path(folder.name) / "browser"),
            patch.object(browser_module, "LAUNCH_OPTIONS", options),
            patch.object(browser_module, "SEARCH_URL", "http://search.example/?q="),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.addCleanup(folder.cleanup)
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        self.browser = Browser()
        self.addAsyncCleanup(self.browser.close)
        self.questions, self.allow = [], False
        self.start("open the shop")

    def start(self, request):
        async def ask(question):
            self.questions.append(question)
            return self.allow

        self.visit = self.browser.visit(request, ask)

    async def ref(self, name):
        """The ref of the thing with this name, as the model would find it."""
        outline = await self.visit.read()
        return re.search(rf'"{name}".*?\[ref=(\w+)\]', outline).group(1)

    async def test_opens_tabs_and_searches_without_asking(self):
        await self.visit.open("http://shop.example/")
        await self.visit.search("bread & butter")
        self.assertEqual(len(self.browser.context.pages), 2)
        self.assertIn("/?q=bread+%26+butter", self.site.hits)
        self.assertEqual(self.questions, [])

    async def test_follows_links_and_menus_without_asking(self):
        await self.visit.open("http://shop.example/")
        await self.visit.click(await self.ref("Menu"))
        self.assertIn("Menu is open", await self.visit.read())
        await self.visit.click(await self.ref("New tab"))
        self.assertIn("Opened by a link", await self.visit.read())
        await self.visit.open("http://shop.example/")
        await self.visit.click(await self.ref("About us"))
        self.assertIn("We sell bread", await self.visit.read())
        self.assertEqual(self.questions, [])

    async def test_nothing_is_sent_unless_allowed(self):
        self.start("tell the shop hello")
        await self.visit.open("http://shop.example/")
        await self.visit.type(await self.ref("Message"), "hello")
        self.assertEqual(self.questions, [])
        send = await self.ref("Send")
        with self.assertRaisesRegex(BrowserError, "didn't allow"):
            await self.visit.click(send)
        self.assertEqual(self.questions, ["Press “Send” on shop.example?"])
        self.assertFalse([hit for hit in self.site.hits if "/send" in hit])
        self.allow = True
        self.assertEqual(await self.visit.click(send), "“Send” on shop.example")
        self.assertIn("/send message=hello&email=&password=&x1=&card=&size=Small", self.site.hits)

    async def test_asks_before_typing_or_sending_words_the_user_did_not_say(self):
        self.start("search the shop for rye bread")
        await self.visit.open("http://shop.example/")
        await self.visit.type(await self.ref("Search the shop"), "rye bread", submit=True)
        self.assertIn("/find?q=rye+bread", self.site.hits)
        self.assertEqual(self.questions, [])
        await self.visit.open("http://shop.example/")
        self.questions.clear()
        for name, submit in (("Search the shop", True), ("Email", False)):
            with self.assertRaises(BrowserError):
                await self.visit.type(await self.ref(name), "dentist at nine", submit)
        self.assertEqual(
            self.questions,
            ["Send “dentist at nine” on shop.example?", "Type “dentist at nine” on shop.example?"],
        )

    async def test_never_types_secrets(self):
        self.allow = True
        await self.visit.open("http://shop.example/")
        for name in ("Password", "Card", "CVV"):
            with self.assertRaisesRegex(BrowserError, "can't type passwords"):
                await self.visit.type(await self.ref(name), "1234")

    async def test_risky_and_script_links(self):
        await self.visit.open("http://shop.example/")
        with self.assertRaisesRegex(BrowserError, "didn't allow"):
            await self.visit.click(await self.ref("Log out"))
        with self.assertRaisesRegex(BrowserError, "isn't a web address"):
            await self.visit.click(await self.ref("Script link"))
        self.assertEqual(self.questions, ["Press “Log out” on shop.example?"])
        self.assertEqual(self.site.hits.count("/logout") + self.site.hits.count("/hit-js"), 0)

    async def test_addresses_it_may_open(self):
        for url in ("file:///etc/passwd", "javascript:alert(1)", "chrome://settings", "https://"):
            with self.assertRaisesRegex(BrowserError, "Only web addresses"):
                await self.visit.open(url)
        for url in ("192.168.1.1", "http://localhost:8080", "http://[::1]/", "router.local", "http://2130706433/"):
            with self.subTest(url), self.assertRaisesRegex(BrowserError, "didn't allow"):
                await self.visit.open(url)
        self.questions.clear()
        await self.visit.open("http://shop.example/")
        await self.visit.read()
        await self.visit.open("http://shop.example/about")  # a link on the page
        with self.assertRaisesRegex(BrowserError, "didn't allow"):
            await self.visit.open("http://evil.example/?secret=dentist")
        self.assertEqual(self.questions, ["Open http://evil.example/?secret=dentist?"])
        self.assertFalse([hit for hit in self.site.hits if "secret" in hit])

    async def test_page_that_changes_while_asking(self):
        await self.visit.open("http://shop.example/swap")
        ref = await self.ref("Show prices")

        async def slow_yes(question):
            await asyncio.sleep(1.2)
            return True

        self.visit.ask = slow_yes
        with self.assertRaisesRegex(BrowserError, "page changed"):
            await self.visit.click(ref)
        self.assertNotIn("/hit-pay", self.site.hits)

    async def test_pop_ups_are_declined_and_reported(self):
        self.allow = True
        await self.visit.open("http://shop.example/")
        await self.visit.click(await self.ref("Delete all"))
        self.assertIn("The page asked 'Really?' and was told no.", await self.visit.read())
        self.assertNotIn("/hit-confirm", self.site.hits)

    async def test_long_pages_come_in_parts(self):
        await self.visit.open("http://shop.example/long")
        self.assertRegex(await self.visit.read(), r"Part 1 of \d")
        self.assertIn("Line 1499 ", await self.visit.read(99))

    async def test_starts_again_after_the_window_is_closed(self):
        await self.visit.open("http://shop.example/")
        await self.browser.context.close()
        with self.assertRaisesRegex(BrowserError, "No page is open"):
            await self.visit.read()
        await self.visit.open("http://shop.example/about")
        self.assertIn("We sell bread", await self.visit.read())

    async def test_tools_report_what_was_done(self):
        steps = []
        tools = Toolbox(Reminders(":memory:"), "open the shop", self.visit, steps.append)
        self.assertTrue(tools.is_unbacked("I've opened the shop, Sir."))
        self.assertFalse((await tools.run_async("open_page", {"url": "http://www.shop.example/"}))[1])
        self.assertEqual((tools.changes, steps), (["Opened shop.example."], ["Opening a page"]))
        self.assertFalse(tools.is_unbacked("I've opened the shop, Sir."))
        self.assertTrue(tools.is_unbacked("I've sent your message, Sir."))
        self.assertTrue((await tools.run_async("click", {"ref": "e999"}))[1])
        self.assertTrue((await tools.run_async("click", {"ref": "css=button"}))[1])
        self.assertTrue((await tools.run_async("read_page", {"part": "x"}))[1])


class PermissionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []
        app = type("App", (), {"send_event": lambda _, event, data=None: self.events.append((event, data)) or True})()
        self.agent = Agent(app, Reminders(":memory:"))

        async def speak(text):
            pass

        self.agent._speak = speak

    async def ask(self):
        task = asyncio.create_task(self.agent._ask_permission("Press “Send”?"))
        await asyncio.sleep(0.01)
        return task, self.agent.question["id"]

    async def test_only_the_right_answer_counts(self):
        for allowed in (True, False):
            task, id = await self.ask()
            self.agent.answer_permission(id - 1, True)
            self.assertFalse(task.done())
            self.agent.answer_permission(id, allowed)
            self.assertIs(await task, allowed)
            self.assertEqual(self.events[-1], ("permission", {"id": 0, "question": ""}))

    async def test_no_answer_means_no(self):
        with patch.object(agent_module, "PERMISSION_TIMEOUT", 0.05):
            task, _ = await self.ask()
            self.assertFalse(await task)

    async def test_stopping_takes_the_question_away(self):
        self.agent.task, _ = await self.ask()
        self.agent._interrupt()
        await asyncio.sleep(0.01)
        self.assertIsNone(self.agent.question)
        self.assertEqual(self.events[-1], ("permission", {"id": 0, "question": ""}))


if __name__ == "__main__":
    unittest.main()

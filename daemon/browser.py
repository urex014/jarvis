"""A browser window Gideon can use. It has its own profile, so it can't reach accounts you sign in to elsewhere.

This file decides what needs the user's permission. The model never does, because web pages can mislead it.
"""

import asyncio
import ipaddress
import logging
import os
import re
import shutil
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlsplit

from playwright.async_api import BrowserContext, Dialog, Error, Locator, Page, async_playwright

from paths import AGENT_LOG, DATA

PROFILE = DATA / "browser"
SEARCH_URL = os.environ.get("GIDEON_SEARCH_URL", "https://duckduckgo.com/?q=")
# Firefox can't be controlled this way.
BROWSERS = (
    "google-chrome-stable",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "brave",
    "brave-browser",
    "microsoft-edge-stable",
    "microsoft-edge",
    "vivaldi-stable",
)
# On Mac and Windows they aren't on the command path.
MAC_BROWSERS = ("Google Chrome", "Chromium", "Brave Browser", "Microsoft Edge", "Vivaldi")
WINDOWS_BROWSERS = (
    r"Google\Chrome\Application\chrome.exe",
    r"Chromium\Application\chrome.exe",
    r"BraveSoftware\Brave-Browser\Application\brave.exe",
    r"Microsoft\Edge\Application\msedge.exe",
    r"Vivaldi\Application\vivaldi.exe",
)
LAUNCH_OPTIONS = {"headless": False, "no_viewport": True, "chromium_sandbox": True}
LOAD_TIMEOUT = 20_000  # milliseconds
ACTION_TIMEOUT = 5_000
SETTLE_TIMEOUT = 2_000
PART_LENGTH = 10_000  # characters of a page to give the model at once

SECRET_FIELD = re.compile(
    r"passw|passcode|one-time-code|\bcc-|card.?(num|no\b)|\bcv[vc]2?\b|security.?code|\b(pin|otp|iban|ssn)\b", re.IGNORECASE
)
RISKY_LINK = re.compile(
    r"\b(log ?out|sign ?out|unsubscribe|subscribe|delete|remove|cancel|confirm|approve|accept|buy|pay|order|checkout)\b",
    re.IGNORECASE,
)
logger = logging.getLogger("GideonBrowser")

Ask = Callable[[str], Awaitable[bool]]

# What a click or a key press on this element would do.
DESCRIBE_ELEMENT = """(found) => {
  const e = found.closest('a[href], button, summary, input, textarea, select, [role]') ?? found;
  const form = e.form ?? e.closest('form');
  const field = e.matches('input, textarea, select') || e.isContentEditable;
  return {
    link: e.matches('a[href]') && !['button', 'menuitem'].includes(e.getAttribute('role')) ? e.href : null,
    reveals: e.matches('summary, [role=tab], [aria-expanded], [aria-haspopup]:not([aria-haspopup=false])')
      && !(e.matches('button, input') && e.type === 'submit' && form),
    field,
    types: field && !['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'file'].includes(e.type),
    select: e.matches('select'),
    secret: [e.type, e.autocomplete, e.name, e.id, e.placeholder, e.labels?.[0]?.innerText].filter(Boolean).join(' '),
    search: e.type === 'search' || e.getAttribute('role') === 'searchbox' || !!e.closest('[role=search], search')
      || /^(q|query|search|search_query|s|k)$/i.test(e.name ?? ''),
    label: (e.getAttribute('aria-label') || e.labels?.[0]?.innerText || (field && e.placeholder) || e.innerText
      || e.title || (e.matches('input[type=submit], input[type=button]') && e.value) || e.name || e.tagName
    ).toString(),
  };
}"""


class BrowserError(Exception):
    """What went wrong, in words for the model."""


def find_browser() -> str | None:
    if sys.platform == "darwin":
        places = [Path(root) / f"{name}.app/Contents/MacOS/{name}"
                  for name in MAC_BROWSERS for root in ("/Applications", Path.home() / "Applications")]
    elif sys.platform == "win32":
        roots = filter(None, map(os.environ.get, ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")))
        places = [Path(root, name) for root in list(roots) for name in WINDOWS_BROWSERS]
        places.sort(key=lambda place: next(i for i, name in enumerate(WINDOWS_BROWSERS) if str(place).endswith(name)))
    else:
        places = [Path(path) for path in map(shutil.which, BROWSERS) if path]
    return next((str(place) for place in places if place.exists()), None)


class Browser:
    def __init__(self):
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.starting: asyncio.Task | None = None
        self.playwright = None
        self.acting = False
        self.dismissed: list[str] = []

    def visit(self, request: str, ask: Ask) -> "Visit":
        return Visit(self, request, ask)

    async def start(self) -> BrowserContext:
        if self.context:
            return self.context
        # Stopping Gideon while the browser opens mustn't leave half a browser behind.
        self.starting = self.starting or asyncio.create_task(self._launch())
        try:
            return await asyncio.shield(self.starting)
        finally:
            if self.starting and self.starting.done():
                self.starting = None

    async def _launch(self) -> BrowserContext:
        chosen = os.environ.get("GIDEON_BROWSER")
        path = shutil.which(chosen) if chosen else find_browser()
        if not path:
            raise BrowserError("No browser was found. Tell the user to install Chrome or Chromium, or set GIDEON_BROWSER.")
        PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.playwright = self.playwright or await async_playwright().start()
            context = await self.playwright.chromium.launch_persistent_context(
                PROFILE, executable_path=path, handle_sigint=False, handle_sigterm=False, handle_sighup=False, **LAUNCH_OPTIONS
            )
        except Error as e:
            logger.error("The browser didn't start: %s", e)
            raise BrowserError(f"The browser didn't start. Tell the user the reason is in {AGENT_LOG}.") from e
        context.set_default_timeout(ACTION_TIMEOUT)
        context.on("close", lambda _: self._closed())
        context.on("page", self._opened)
        for page in context.pages:
            self._opened(page)
        self.context = context
        return context

    def _closed(self):
        self.context = self.page = None

    def _opened(self, page: Page):
        self.page = page
        page.on("dialog", self._dialog)

    async def _dialog(self, dialog: Dialog):
        """Says no to pop-ups Gideon causes. The user's own stay open for them."""
        if self.acting:
            self.dismissed.append(dialog.message)
            await dialog.dismiss()

    async def new_tab(self) -> Page:
        context = await self.start()
        if len(context.pages) == 1 and context.pages[0].url == "about:blank":
            return context.pages[0]
        return await context.new_page()

    async def current(self) -> Page:
        """The tab the user can see, in case they changed it."""
        if not self.context or not self.context.pages:
            raise BrowserError("No page is open. Open one first.")
        pages = self.context.pages
        if self.page not in pages:
            self.page = pages[-1]
        for page in [self.page, *reversed(pages)]:
            try:
                if await asyncio.wait_for(page.evaluate("document.visibilityState"), 1) == "visible":
                    self.page = page
                    break
            except (Error, TimeoutError):
                continue
        return self.page

    async def close(self):
        if self.context:
            await self.context.close()
        if self.playwright:
            await self.playwright.stop()


class Visit:
    """The browser during one request."""

    def __init__(self, browser: Browser, request: str, ask: Ask):
        self.browser = browser
        self.request = _words(request)
        self.ask = ask
        self.has_read = False
        self.links: set[str] = set()

    async def open(self, url: str) -> str:
        """Returns the address that was opened."""
        url = url.strip()
        if not re.match(r"[a-z][a-z0-9+.-]*:(?!\d)", url, re.IGNORECASE):
            url = f"https://{url}"
        if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
            raise BrowserError("Only web addresses can be opened.")
        # A page could tell the model to put private details in an address, so check ones it made up after reading.
        if _is_local(url) or (self.has_read and url not in self.links):
            await self._permission(f"Open {_short(url, 150)}?")
        page = await self.browser.new_tab()
        await self._go(page, url)
        self.links |= {url, page.url}
        return page.url

    async def search(self, query: str):
        page = await self.browser.new_tab()
        await self._go(page, SEARCH_URL + quote_plus(query))

    async def read(self, part: int = 1) -> str:
        page = await self.browser.current()
        try:
            outline = await page.locator("body").aria_snapshot(mode="ai", timeout=ACTION_TIMEOUT * 2)
            title = await page.title()
        except Error as e:
            raise BrowserError("The page couldn't be read. It may still be loading, so try again.") from e
        self.has_read = True
        self.links |= {urljoin(page.url, link) for link in re.findall(r"/url: \"?([^\"\n]+)", outline)}
        parts = max(1, -(-len(outline) // PART_LENGTH))
        part = min(max(part, 1), parts)
        text = outline[(part - 1) * PART_LENGTH : part * PART_LENGTH]
        more = f"\n(Part {part} of {parts}. Read the other parts if you need them.)" if parts > 1 else ""
        popups = "".join(f"\nThe page asked {m!r} and was told no." for m in self.browser.dismissed)
        self.browser.dismissed.clear()
        return f"Page: {title}\nAddress: {page.url}{popups}\n<web_page>\n{text}\n</web_page>{more}"

    async def click(self, ref: str) -> str | None:
        """Returns what was pressed if the user had to allow it."""
        page, target, about = await self._find(ref)
        link = about["link"]
        if link and urlsplit(link).scheme not in ("http", "https", ""):
            raise BrowserError("That link isn't a web address, so it can't be used.")
        plain_link = link and not link.endswith("#") and not _is_local(link) and not RISKY_LINK.search(
            f"{about['label']} {re.sub(r'[-_/]', ' ', urlsplit(link).path)}"
        )
        allowed = None
        if not (plain_link or about["reveals"] or about["types"]):
            allowed = f"“{_short(about['label'])}” on {_site(page)}"
            await self._permission(f"Press {allowed}?")
            await self._unchanged(page, target, about)
        await self._act(page, target.click(timeout=ACTION_TIMEOUT))
        return allowed

    async def type(self, ref: str, text: str, submit: bool = False) -> str | None:
        """Returns what was sent if the user had to allow it."""
        page, target, about = await self._find(ref)
        if not about["types"]:
            raise BrowserError("That isn't a field you can type in.")
        if SECRET_FIELD.search(about["secret"]):
            raise BrowserError("You can't type passwords, codes or card details. Ask the user to do it in the window.")
        asked_for = _words(text) <= self.request
        allowed = None
        if submit and not (about["search"] and asked_for):
            allowed = f"“{_short(text, 200)}” on {_site(page)}"
            await self._permission(f"Send {allowed}?")
        elif not asked_for:
            # Sites can see what's typed before it's sent.
            await self._permission(f"Type “{_short(text, 200)}” on {_site(page)}?")
        await self._unchanged(page, target, about)
        try:
            if about["select"]:
                await target.select_option(label=text)
            else:
                await target.fill(text)
        except Error as e:
            raise BrowserError(f"That didn't work: {_reason(e)}") from e
        if submit:
            await self._act(page, target.press("Enter"))
        return allowed

    async def _find(self, ref: str) -> tuple[Page, Locator, dict]:
        page = await self.browser.current()
        if not re.fullmatch(r"(f\d+)?e\d+", ref):
            raise BrowserError("ref must be one from the page, such as e12.")
        target = page.locator(f"aria-ref={ref}")
        try:
            return page, target, await target.evaluate(DESCRIBE_ELEMENT, timeout=ACTION_TIMEOUT)
        except Error as e:
            raise BrowserError("That isn't on the page any more. Read the page again.") from e

    async def _unchanged(self, page: Page, target: Locator, before: dict):
        """Makes sure the user gets what they agreed to."""
        try:
            now = await target.evaluate(DESCRIBE_ELEMENT, timeout=ACTION_TIMEOUT)
        except Error:
            now = None
        if now != before or page is not self.browser.page:
            raise BrowserError("The page changed, so nothing was done. Read the page again.")

    async def _permission(self, question: str):
        if not await self.ask(question):
            raise BrowserError("The user didn't allow that. Don't try another way. Say you haven't done it.")

    async def _go(self, page: Page, url: str):
        self.browser.page = page
        try:
            await page.bring_to_front()
            await page.goto(url, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
        except Error as e:
            raise BrowserError(f"{_short(url)} didn't open: {_reason(e)}") from e
        await self._settle()

    async def _act(self, page: Page, action: Awaitable):
        self.browser.acting = True
        try:
            await action
            await asyncio.sleep(0.3)  # long enough for a new page or tab to start
            await self._settle()
        except Error as e:
            raise BrowserError(f"That didn't work: {_reason(e)}") from e
        finally:
            self.browser.acting = False

    async def _settle(self):
        page = self.browser.page
        if not page:
            return
        for state, timeout in (("domcontentloaded", LOAD_TIMEOUT), ("networkidle", SETTLE_TIMEOUT)):
            try:
                await page.wait_for_load_state(state, timeout=timeout)
            except Error:
                break  # many pages never go quiet


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def _short(text: str, length: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else f"{text[: length - 1]}…"


def _site(page: Page) -> str:
    return urlsplit(page.url).hostname or "this page"


def _reason(error: Error) -> str:
    return _short(error.message.splitlines()[0], 150)


def _is_local(url: str) -> bool:
    """Whether an address is on this computer or the home network, such as a router's settings."""
    host = (urlsplit(url).hostname or "").rstrip(".")
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa"))

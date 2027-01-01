"""The user's spending, from the bank statements they put in a folder. Everything is kept on this computer.

All the adding up happens here, because models get sums wrong.
"""

import hashlib
import logging
import os
import re
import sqlite3
import statistics
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import statements
from reminders import DATABASE
from statements import Statement, StatementError

logger = logging.getLogger("GideonMoney")

FOLDER = Path(os.environ.get("GIDEON_STATEMENTS") or Path.home() / "Gideon" / "Statements")
MONEY_DATABASE = DATABASE.with_name("money.db")

SYMBOLS = {"NGN": "₦", "GBP": "£", "EUR": "€", "USD": "$", "INR": "₹", "GHS": "₵"}
OWN_TRANSFERS = "between my accounts"  # neither spending nor income
OTHER = "other"
EVERYTHING = "all spending"  # a budget for everything together
CLOSE_TO_BUDGET = 0.8
# The first match wins. Short words need their own boundaries so "bolt" doesn't match "Bolton".
CATEGORY_WORDS = {
    "bank charges": r"(vat ?)?charges?|fee|fees|vat|withholding tax|stamp duty|levy|commission|emtl|sms alert|maintenance|interest charged|cot",
    "income": r"salary|payroll|wages|dividend|interest (paid|earned|capitali[sz]ed)",
    "cash": r"atm|cash withdrawal|cash machine|cardless",
    "phone and internet": r"airtime|data (bundle|plan|purchase|subscription)|mtn|airtel|glo|9mobile|etisalat|vodafone|safaricom|o2|ee|"
    r"three|verizon|t-mobile|at&t|spectranet|smile (comms|communications)|starlink|broadband|internet",
    "subscriptions": r"netflix|spotify|youtube|apple\.com|itunes|icloud|google (one|storage|play)|prime video|amazon prime|"
    r"disney|showmax|dstv|gotv|startimes|multichoice|chatgpt|openai|anthropic|claude\.ai|canva|adobe|microsoft|github|"
    r"dropbox|notion|figma|audible|patreon|subscription",
    "eating out": r"uber ?eats|chowdeck|glovo|bolt food|deliveroo|just ?eat|doordash|restaurants?|cafe|coffee|starbucks|costa|"
    r"kfc|mcdonald'?s|burger|pizza|domino'?s|chicken republic|kilimanjaro|sweet sensation|mr bigg'?s|eatery|bukka|suya|"
    r"grill|bakery|kitchen|lounge|bar|pub|nando'?s|greggs|subway|pret",
    "groceries": r"shoprite|spar|supermarket|supermart|grocer(y|ies)|market ?square|justrite|ebeano|hubmart|tesco|sainsbury'?s|"
    r"asda|aldi|lidl|morrisons|waitrose|co-?op|walmart|kroger|whole ?foods|trader joe'?s|costco|foodco|prince ebeano",
    "transport": r"uber|bolt|lyft|indrive|in-?driver|rida|taxi|cab|fuel|petrol|filling station|total ?energies|nnpc|mobil|oando|"
    r"conoil|shell|esso|texaco|tfl|train|railway|trainline|bus|parking|toll|lcc|brt|cowry|airline|airways|air peace|"
    r"arik|ibom air|ryanair|easyjet|flight",
    "bills": r"rent|electric(ity)?|ikedc|ekedc|aedc|ibedc|phed|kedco|disco|nepa|prepaid meter|meter token|water|waste|lawma|"
    r"council tax|gas|energy|insurance|mortgage|service charge|estate dues|school fees|tuition",
    "health": r"pharmacy|hospital|clinic|dental|dentist|medplus|healthplus|boots|cvs|walgreens|doctor|laborator(y|ies)|hmo|gym|fitness",
    "fun": r"cinema|filmhouse|genesis deluxe|ticket|tix|steam|playstation|xbox|nintendo|bet9ja|sportybet|betking|1xbet|bet365|"
    r"event|concert|hotel|airbnb|booking\.com",
    "shopping": r"jumia|konga|amazon|amzn|aliexpress|temu|shein|ebay|etsy|ikea|zara|h&m|nike|primark|argos|asos|jiji|slot|"
    r"boutique|stores?|mall|plaza",
    "transfers": r"transfer|trf|trsf|nip|neft|faster payment|standing order|zelle|cashapp|venmo|paypal|sent to|received from|"
    r"opay|palmpay|moniepoint|kuda",
}
CATEGORIES = [*CATEGORY_WORDS, OWN_TRANSFERS, OTHER]
CATEGORY_PATTERNS = {name: re.compile(rf"(?<![a-z0-9])({words})(?![a-z0-9])", re.I) for name, words in CATEGORY_WORDS.items()}

# Account, card and phone numbers, also when partly hidden: "5399 41** **** 1234".
LONG_NUMBER = re.compile(r"\d(?:[ -]?[\d*]){5,}|[\dXx*]{2,}[*Xx]{2,}[\dXx* -]*\d{2,}")
NOISE = re.compile(
    r"\b(pos|web|posweb|pur|nip|nibss|instant|outward|between customers|via|gtworld|gtbank|plc|purchase|payment|pymt|card|debit|direct|online|transaction|trans|txn|ref|ng|nga|lagos|lang|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|[^a-z&. ]+", re.I
)


@dataclass
class Entry:
    day: date
    text: str
    amount: int
    currency: str
    category: str


@dataclass
class Budget:
    category: str
    limit: int
    spent: int
    currency: str

    def __str__(self) -> str:
        rest = self.limit - self.spent
        left = f"{money(rest, self.currency)} left" if rest >= 0 else f"{money(-rest, self.currency)} over"
        percent = f"{self.spent * 100 // self.limit}%"
        return f"{self.category}: {money(self.spent, self.currency)} of {money(self.limit, self.currency)} ({percent}), {left}"


def money(amount: int, currency: str) -> str:
    sign, symbol = "-" if amount < 0 else "", SYMBOLS.get(currency, f"{currency} " if currency else "")
    return f"{sign}{symbol}{abs(amount) // 100:,}.{abs(amount) % 100:02}"


def hide_numbers(text: str) -> str:
    return LONG_NUMBER.sub("…", text)


def payee(text: str) -> str:
    """A short name that stays the same each time the same place is paid."""
    words = NOISE.sub(" ", hide_numbers(text)).split()
    return " ".join(words[:3]).lower() or hide_numbers(text)[:30].lower()


class Money:
    def __init__(self, folder: Path | str = FOLDER, path: Path | str = MONEY_DATABASE):
        self.folder = Path(folder)
        self.path = Path(path)
        self.unusable: dict[tuple, str] = {}
        self.added = 0  # statements read since starting
        self.lock = threading.Lock()  # a question and a new file can come at the same time

    def make_folder(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as e:
            logger.warning("Couldn't make the statements folder: %s", e)

    def _open(self) -> sqlite3.Connection:
        """A new connection each time, because this can be used from any thread."""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path)
        os.chmod(self.path, 0o600)
        db.row_factory = sqlite3.Row
        db.executescript(
            """CREATE TABLE IF NOT EXISTS statements (
                hash TEXT PRIMARY KEY, name TEXT, account TEXT, currency TEXT, first_day TEXT, last_day TEXT, checked INTEGER
            );
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY, account TEXT, currency TEXT, day TEXT, text TEXT, amount INTEGER, balance INTEGER
            );
            CREATE TABLE IF NOT EXISTS categories (words TEXT PRIMARY KEY, category TEXT);
            CREATE TABLE IF NOT EXISTS budgets (category TEXT PRIMARY KEY, amount INTEGER);
            CREATE TABLE IF NOT EXISTS told (what TEXT PRIMARY KEY);"""
        )
        return db

    def files(self) -> frozenset[tuple]:
        """What's in the folder, to notice when it changes."""
        found = set()
        for file in self.folder.rglob("*"):
            if file.suffix.lower() == ".pdf" and file.is_file():
                stat = file.stat()
                found.add((file, stat.st_mtime_ns, stat.st_size))
        return frozenset(found)

    def update(self) -> list[str]:
        """Reads any new statements. Returns what's wrong with the ones that can't be used."""
        with self.lock:
            return self._update()

    def _update(self) -> list[str]:
        self.make_folder()
        password = os.environ.get("STATEMENT_PASSWORD", "")
        problems = []
        db = self._open()
        try:
            for key in sorted(self.files()):
                file = key[0]
                if key not in self.unusable:
                    try:
                        self._add(db, file, password)
                        continue
                    except StatementError as e:
                        self.unusable[key] = str(e)
                        logger.warning("Couldn't use a statement: %s", e)
                problems.append(f"{file.name} couldn't be used: {self.unusable[key]}.")
        finally:
            db.close()
        return problems

    def _add(self, db: sqlite3.Connection, file: Path, password: str):
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        if db.execute("SELECT 1 FROM statements WHERE hash = ?", (digest,)).fetchone():
            return
        found = statements.read(file, password)
        with db:
            self._store(db, found)
            days = [t.day.isoformat() for t in found.transactions]
            db.execute(
                "INSERT INTO statements VALUES (?, ?, ?, ?, ?, ?, ?)",
                (digest, file.name, found.account, found.currency, min(days), max(days), found.checked),
            )
        self.added += 1
        logger.info("Read a statement with %d transactions.", len(found.transactions))

    @staticmethod
    def _store(db: sqlite3.Connection, found: Statement):
        """Adds what isn't known yet, because statements overlap. Two equal payments in one file are both real."""

        def same(t) -> tuple:
            # The balance after it tells equal payments apart. Without one, the text has to.
            return (t.day.isoformat(), t.amount, t.balance if t.balance is not None else t.text)

        known = Counter(
            (row["day"], row["amount"], row["balance"] if row["balance"] is not None else row["text"])
            for row in db.execute(
                "SELECT * FROM transactions WHERE account = ? AND currency = ?", (found.account, found.currency)
            )
        )
        for t in found.transactions:
            if known[same(t)] > 0:
                known[same(t)] -= 1
                continue
            db.execute(
                "INSERT INTO transactions (account, currency, day, text, amount, balance) VALUES (?, ?, ?, ?, ?, ?)",
                (found.account, found.currency, t.day.isoformat(), t.text, t.amount, t.balance),
            )

    def entries(
        self, first: date, last: date, categories: list[str] | None = None, text: str = "", direction: str = ""
    ) -> list[Entry]:
        """Transactions from `first` to `last`, oldest first. `direction` is "in", "out" or nothing."""
        db = self._open()
        try:
            rules = db.execute("SELECT * FROM categories ORDER BY length(words) DESC").fetchall()
            rows = db.execute(
                "SELECT * FROM transactions WHERE day BETWEEN ? AND ? ORDER BY day, id", (first.isoformat(), last.isoformat())
            ).fetchall()
        finally:
            db.close()
        found = []
        for row in rows:
            if (direction == "in" and row["amount"] < 0) or (direction == "out" and row["amount"] > 0):
                continue
            if text and _plain(text) not in _plain(row["text"]):
                continue
            category = _category(row["text"], row["amount"], rules)
            if categories and category not in categories:
                continue
            found.append(Entry(date.fromisoformat(row["day"]), row["text"], row["amount"], row["currency"], category))
        return found

    def set_category(self, words: str, category: str) -> int:
        """Returns how many known transactions it applies to."""
        db = self._open()
        try:
            with db:
                db.execute("INSERT OR REPLACE INTO categories VALUES (?, ?)", (_plain(words), category))
            return sum(_plain(words) in _plain(row["text"]) for row in db.execute("SELECT text FROM transactions"))
        finally:
            db.close()

    def set_budget(self, category: str, amount: int):
        """A limit for each month, in cents or kobo. Nothing removes it."""
        db = self._open()
        try:
            with db:
                db.execute("DELETE FROM told WHERE what LIKE ?", (f"budget|{category}|%",))
                if amount:
                    db.execute("INSERT OR REPLACE INTO budgets VALUES (?, ?)", (category, amount))
                else:
                    db.execute("DELETE FROM budgets WHERE category = ?", (category,))
        finally:
            db.close()

    def budgets(self, month: date) -> list[Budget]:
        """Each budget with what was spent in the month `month` is in."""
        db = self._open()
        try:
            rows = db.execute("SELECT * FROM budgets ORDER BY category").fetchall()
            # A budget is in the currency they use most.
            used = db.execute("SELECT currency FROM transactions GROUP BY currency ORDER BY count(*) DESC").fetchone()
        finally:
            db.close()
        if not rows:
            return []
        currency = used["currency"] if used else ""
        first = month.replace(day=1)
        last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        spent: Counter = Counter()
        for e in self.entries(first, last, direction="out"):
            if e.currency == currency and e.category != OWN_TRANSFERS:
                spent[e.category] -= e.amount
                spent[EVERYTHING] -= e.amount
        return [Budget(row["category"], row["amount"], spent[row["category"]], currency) for row in rows]

    def _first_time(self, what: str) -> bool:
        db = self._open()
        try:
            with db:
                return db.execute("INSERT OR IGNORE INTO told VALUES (?)", (what,)).rowcount == 1
        finally:
            db.close()

    def warnings(self, today: date, category: str = "") -> list[str]:
        """What to tell the user about budgets they're close to or over. Each is only returned once a month."""
        periods, _ = self.coverage()
        if not periods:
            return []
        newest = min(periods[-1][1], today)
        if (today.year - newest.year) * 12 + today.month - newest.month > 1:
            return []  # an old statement isn't news
        found = []
        for b in self.budgets(newest):
            if category and b.category != category:
                continue
            level = "over" if b.spent > b.limit else "close" if b.spent >= CLOSE_TO_BUDGET * b.limit else ""
            if not level or not self._first_time(f"budget|{b.category}|{newest:%Y-%m}|{level}"):
                continue
            name = "total" if b.category == EVERYTHING else b.category
            if level == "over":
                found.append(f"You went {money(b.spent - b.limit, b.currency)} over your {money(b.limit, b.currency)} "
                             f"{name} budget for {newest:%B}.")
            else:
                found.append(f"You've used {money(b.spent, b.currency)} of your {money(b.limit, b.currency)} "
                             f"{name} budget for {newest:%B}. That leaves {money(b.limit - b.spent, b.currency)}.")
        return found

    def new_problems(self) -> list[str]:
        """Files that can't be used and haven't been mentioned yet."""
        return [
            f"I couldn't use {key[0].name}: {problem}."
            for key, problem in self.unusable.items()
            if key[0].exists() and self._first_time(f"file|{key[0].name}|{key[1]}|{problem}")
        ]

    def coverage(self) -> tuple[list[tuple[date, date]], bool]:
        """The periods the statements cover, and whether every one was proved by its running balance."""
        db = self._open()
        try:
            rows = db.execute("SELECT * FROM statements ORDER BY first_day").fetchall()
        finally:
            db.close()
        periods: list[tuple[date, date]] = []
        for row in rows:
            first, last = date.fromisoformat(row["first_day"]), date.fromisoformat(row["last_day"])
            # Statements start at their first transaction, so a few quiet days between two isn't a gap.
            if periods and first <= periods[-1][1] + timedelta(days=7):
                periods[-1] = (periods[-1][0], max(periods[-1][1], last))
            else:
                periods.append((first, last))
        return periods, all(row["checked"] for row in rows)

    def regular_payments(self) -> list[dict]:
        """Payments of about the same amount to the same place, every week, month or year."""
        groups = defaultdict(list)
        for e in self.entries(date.min, date.max, direction="out"):
            if e.category not in ("cash", "bank charges", OWN_TRANSFERS):
                groups[payee(e.text), e.currency].append(e)
        found = []
        for (_, currency), entries in groups.items():
            typical = statistics.median(-e.amount for e in entries)
            alike = [e for e in entries if abs(-e.amount - typical) <= 0.2 * typical]
            if len(alike) < 2 or len(alike) < 0.7 * len(entries):
                continue
            gaps = [(b.day - a.day).days for a, b in zip(alike, alike[1:])]
            # Months differ in length, and payments move for weekends.
            for every, low, high, least in (("week", 6, 8, 4), ("month", 26, 35, 2), ("year", 355, 375, 2)):
                if len(alike) >= least and all(low <= gap <= high for gap in gaps):
                    found.append({"text": alike[-1].text, "amount": -alike[-1].amount, "currency": currency,
                                  "every": every, "last": alike[-1].day, "times": len(alike), "category": alike[-1].category})
        return sorted(found, key=lambda p: -p["amount"])


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w&.]+", " ", text.lower()).split())


def _category(text: str, amount: int, rules: list) -> str:
    plain = _plain(text)
    for rule in rules:  # what the user said comes first
        if rule["words"] in plain:
            return rule["category"]
    for name, pattern in CATEGORY_PATTERNS.items():
        if pattern.search(text) and not (name == "income" and amount < 0):
            return name
    return "income" if amount > 0 else OTHER

"""Reads bank statements in PDF.

Every bank lays its statement out differently, so the columns are found by their headings. The running balance then
proves the reading: if a line doesn't add up, the whole file is refused, because a wrong figure is worse than none.
"""

import logging
import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect

logging.getLogger("pdfminer").setLevel(logging.ERROR)

MAX_PAGES = 300
WIDE = 0.8  # a gap this many line heights tall isn't wrapped text

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MONTH = r"(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
DAY = r"(?P<day>\d{1,2})(?:st|nd|rd|th)?"
NAMED_DATES = [
    re.compile(rf"\b{DAY}[\s\-/.,]*{MONTH}\b(?:[\s\-/.,']*(?P<year>\d{{4}}|\d{{2}}\b(?!:)))?", re.IGNORECASE),
    re.compile(rf"\b(?P<year>\d{{4}})[\s\-/.]*{MONTH}[\s\-/.]*{DAY}\b", re.IGNORECASE),
    re.compile(rf"\b{MONTH}[\s\-/.]*{DAY}\b(?!:)(?:[\s\-/.,']*(?P<year>\d{{4}}))?", re.IGNORECASE),
]
ISO_DATE = re.compile(r"\b(?P<year>\d{4})[-/.](?P<month>\d{1,2})[-/.](?P<day>\d{1,2})\b")
NUMBER_DATE = re.compile(r"\b(?P<first>\d{1,2})[-/.](?P<second>\d{1,2})(?:[-/.](?P<year>\d{4}|\d{2}))?\b(?![.,]?\d)")
PART_OF_A_DATE = re.compile(r"^[\d:/\-.,]+(st|nd|rd|th|am|pm|T[\d:.]+Z?)?$|^(am|pm)$", re.IGNORECASE)

MONEY = re.compile(
    r"^(?P<open>\(?)(?P<sign>[-+−–]?)[^\w\s.,()+−–-]{0,3}(?:[A-Z]{3}|N)?(?P<sign2>[-+−–]?)"
    r"(?P<number>\d[\d,]*\.\d{2}|\.\d{2}|\d[\d.]*,\d{2})(?P<close>\)?)(?P<after>-?)(?P<side>cr|dr|od)?\.?$",
    re.IGNORECASE,
)
HEADINGS = [
    ("value_date", r"value date|effective date|val date"),
    ("date", r"\bdate\b|^time$"),
    ("balance", r"balance|\bbal\b"),
    ("amount", r"debit.*credit|credit.*debit|\bdr.*\bcr\b|amount|^value$"),
    ("debit", r"debit|withdraw|money out|paid out|payments? out|outflow|^dr$|^out$"),
    ("credit", r"credit|deposit|money in|paid in|payments? in|inflow|lodg|^cr$|^in$"),
    ("text", r"descri|narrat|detail|particular|remark|memo|payee|counterparty|^transactions?$"),
    ("ignored", r"ref|channel|branch|cheque|check no|type|^s n$|^no$|serial|category|code|session"),
]
MONEY_COLUMNS = ("debit", "credit", "amount", "balance")
OPENING = re.compile(r"\b(opening|previous|start(ing)?|beginning) balance|balance (b/?f|brought|forward from)|brought forward|\bb/f\b", re.I)
SUMMARY = re.compile(r"\b(closing|end(ing)?|available) balance|carried forward|\bc/f\b|^(grand |sub ?)?totals?\b", re.I)
ACCOUNT = re.compile(r"\b(?:account|acct|a/c)\.?\s*(?:number|num|no)?\s*[.:#-]*\s*([\dXx*][\dXx* -]{4,}\d)", re.I)
CURRENCIES = {"₦": "NGN", "£": "GBP", "€": "EUR", "$": "USD", "₹": "INR", "₵": "GHS"}
CODES = re.compile(r"\b(NGN|GBP|EUR|USD|INR|GHS|KES|ZAR|CAD|AUD|AED|UGX|TZS|XOF|XAF|RWF)\b")


class StatementError(Exception):
    """The message tells the user why the file couldn't be used."""


@dataclass
class Transaction:
    day: date
    text: str
    amount: int  # in cents or kobo, and negative for money out
    balance: int | None = None


@dataclass
class Statement:
    transactions: list[Transaction]  # oldest first
    account: str  # the last four digits
    currency: str
    checked: bool  # whether a running balance proved it


@dataclass
class Column:
    kind: str
    left: float  # of the heading
    right: float
    start: float = -math.inf  # where what's below it can start


@dataclass
class Row:
    """A transaction as it's printed, before the whole file has been seen."""

    date_text: str
    words: list[str] = field(default_factory=list)
    amount: int | None = None
    signed: bool = True
    balance: int | None = None
    opening: int | None = None  # a balance to start from, printed just before this row


def read(path: Path | str, password: str = "") -> Statement:
    try:
        with pdfplumber.open(path, password=password) as pdf:
            if len(pdf.pages) > MAX_PAGES:
                raise StatementError(f"it has more than {MAX_PAGES} pages")
            pages = [_lines(page) for page in pdf.pages]
    except StatementError:
        raise
    except Exception as e:
        if isinstance(e, PDFPasswordIncorrect) or any(isinstance(a, PDFPasswordIncorrect) for a in e.args):
            raise StatementError("it needs a password. Put it in ~/.config/gideon/env as STATEMENT_PASSWORD") from e
        raise StatementError("it isn't a PDF that can be opened") from e

    everything = "\n".join(" ".join(w["text"] for w in line) for page in pages for line in page)
    if len(everything) < 50:
        raise StatementError("it's a scanned picture, so there's no text to read")
    transactions, checked = _best(pages, everything)
    account = ACCOUNT.search(everything)
    return Statement(transactions, re.sub(r"\D", "", account[1])[-4:] if account else "", _currency(everything), checked)


def _best(pages: list[list[list[dict]]], everything: str) -> tuple[list[Transaction], bool]:
    """Amounts line up with an edge of their heading, or only start somewhere after it. The balance says which."""
    readings = [rows for by_edges in (True, False) if (rows := _rows(pages, by_edges))]
    if not readings:
        raise StatementError("no table of transactions was found in it")
    # A reading that missed lines or balances could add up only because it can't see what's wrong.
    balances = [sum(r.balance is not None for r in rows) for rows in readings]
    readings = [rows for rows, n in zip(readings, balances) if len(rows) == max(map(len, readings)) and n == max(balances)]
    if not readings:
        raise StatementError("its columns couldn't be told apart")
    problem, unproven = None, None
    for rows in readings:
        try:
            transactions, openings = _transactions(rows, everything)
            transactions, checked = _check(transactions, [r.signed for r in rows], openings)
        except StatementError as e:
            problem = problem or e
            continue
        if checked:
            return transactions, True
        unproven = unproven or transactions
    if problem or not unproven:
        raise problem
    return unproven, False


def _lines(page) -> list[list[dict]]:
    """The words on a page, grouped into lines."""
    words = page.dedupe_chars().extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
    lines: list[list[dict]] = []
    for word in sorted(words, key=lambda w: ((w["top"] + w["bottom"]) / 2, w["x0"])):
        word["text"] = re.sub(r"\(cid:\d+\)", "", word["text"])
        if not word["text"]:
            continue
        middle = (word["top"] + word["bottom"]) / 2
        if lines and abs(middle - (lines[-1][0]["top"] + lines[-1][0]["bottom"]) / 2) < 3:
            lines[-1].append(word)
        else:
            lines.append([word])
    rules = _rules(page)
    for line in lines:
        line.sort(key=lambda w: w["x0"])
        line[0]["row"] = sum(y < (line[0]["top"] + line[0]["bottom"]) / 2 for y in rules)
    return lines


def _rules(page) -> list[float]:
    """How far down the page each line across a table is. They are often drawn one cell at a time."""
    lengths: Counter = Counter()
    for edge in page.horizontal_edges:
        lengths[round(edge["top"])] += edge["x1"] - edge["x0"]
    return [y for y, length in lengths.items() if length > page.width / 2]


def _columns(lines: list[list[dict]]) -> list[Column] | None:
    """The columns, if these lines are the headings of a table of transactions."""
    cells: list[dict] = []
    for word in sorted((w for line in lines for w in line), key=lambda w: (w["x0"], w["top"])):
        # Words of one heading are close together, or above each other.
        cell = next((c for c in cells if word["x0"] < c["right"] + 4 and word["x1"] > c["left"] - 4), None)
        if cell:
            cell["words"].append(word)
            cell["left"], cell["right"] = min(cell["left"], word["x0"]), max(cell["right"], word["x1"])
        else:
            cells.append({"words": [word], "left": word["x0"], "right": word["x1"]})
    columns = []
    for cell in cells:
        words = sorted(cell["words"], key=lambda w: (round(w["top"]), w["x0"]))
        label = re.sub(r"[^a-z]+", " ", " ".join(w["text"] for w in words).lower()).strip()
        if len(label) > 45:
            return None
        kind = next((kind for kind, pattern in HEADINGS if re.search(pattern, label)), "ignored")
        columns.append(Column(kind, cell["left"], cell["right"]))
    kinds = Counter(c.kind for c in columns)
    if not kinds["date"] and kinds["value_date"]:
        next(c for c in columns if c.kind == "value_date").kind = "date"
        kinds["date"] = 1
    has_amounts = kinds["amount"] or (kinds["debit"] and kinds["credit"])
    if not kinds["date"] or not has_amounts or len(columns) < 3 or any(kinds[k] > 1 for k in MONEY_COLUMNS):
        return None
    return columns


def _rows(pages: list[list[list[dict]]], by_edges: bool) -> list[Row]:
    rows: list[Row] = []
    columns = None
    opening = None
    for lines in pages:
        # A line with an amount is a transaction. The lines around it may belong to it, because text wraps.
        found: list[dict] = []
        i = 0
        while i < len(lines):
            if size := _heading_size(lines, i):
                columns = _columns(lines[i:i + size])
                _find_starts(columns, lines[i + size:])
                found.append({"ends": True, "row": lines[i][0]["row"], "bottom": lines[i + size - 1][0]["bottom"]})
                i += size
                continue
            line = lines[i]
            i += 1
            if not columns:
                continue
            dates, money, words = _split(line, columns, by_edges)
            text = " ".join(words)
            amount = next((money[k] for k in ("debit", "credit", "amount") if k in money and money[k][0]), None)
            dated = bool(_find_date(" ".join(dates)))
            top, bottom = line[0]["top"], line[0]["bottom"]
            entry = {"row": line[0]["row"], "top": top, "bottom": bottom, "dates": dates, "words": words, "amount": amount,
                     "balance": money["balance"][0] if "balance" in money else None, "ends": False, "opening": None}
            if OPENING.search(text) and money and not (dated and amount and "balance" in money):
                entry["ends"], entry["opening"] = True, money.get("balance", next(iter(money.values())))[0]
            elif SUMMARY.search(text) and not dated:
                entry["ends"] = True
            elif found and not dated and top - found[-1]["bottom"] > 2.5 * (bottom - top):
                entry["ends"] = True  # a footer
            found.append(entry)

        for group in _groups(found):
            if group[0]["ends"]:
                opening = group[0].get("opening") or opening
                continue
            main = next(e for e in group if e["amount"])
            date_text = " ".join(d for e in group for d in e["dates"])
            if not _find_date(date_text):
                date_text = rows[-1].date_text if rows else ""
            balance = next((e["balance"] for e in group if e["balance"] is not None), None)
            rows.append(Row(date_text, [w for e in group for w in e["words"]], *main["amount"], balance, opening))
            opening = None
    return rows


def _find_starts(columns: list[Column], lines: list[list[dict]]):
    """Headings can be centred over text that isn't, so look for the widest empty strip between two columns."""
    words = [(w["x0"], w["x1"]) for line in lines for w in line]
    for before, column in zip(columns, columns[1:]):
        places = range(int(before.right) + 1, int(column.left) + 1)
        if not places:
            column.start = column.left - 3
            continue
        crossed = [sum(a < x < b for a, b in words) for x in places]
        least = min(crossed)
        strips = [list(strip) for clear, strip in groupby(places, lambda x: crossed[x - places[0]] == least) if clear]
        widest = max(strips, key=len)
        column.start = widest[len(widest) // 2]


def _groups(lines: list[dict]) -> Iterator[list[dict]]:
    """The lines of each transaction. Between two transactions, the widest gap is where one stops."""
    marks = [i for i, line in enumerate(lines) if line["ends"] or line["amount"]]
    start = 0
    for n, mark in enumerate(marks):
        if lines[mark]["ends"]:
            yield [lines[mark]]
            start = mark + 1
            continue
        while any(_gap(lines, i) > WIDE for i in range(start + 1, mark + 1)):
            start += 1
        after = marks[n + 1] if n + 1 < len(marks) else len(lines)
        stop = next((i for i in range(mark + 1, after) if _gap(lines, i) > WIDE), after)
        if stop == after < len(lines) and not lines[after]["ends"]:
            # When the gaps are the same, text goes with the transaction above it.
            stop = max(range(mark + 1, after + 1), key=lambda i: (round(_gap(lines, i), 2), i))
        yield lines[start:stop]
        start = stop


def _gap(lines: list[dict], i: int) -> float:
    """The space above a line, in line heights. A rule across the table always separates."""
    if lines[i]["row"] != lines[i - 1]["row"]:
        return math.inf
    return (lines[i]["top"] - lines[i - 1]["bottom"]) / (lines[i]["bottom"] - lines[i]["top"])


def _heading_size(lines: list[list[dict]], i: int) -> int:
    """How many lines of headings start here, or 0."""
    size = next((n for n in (1, 2, 3) if _close(lines[i:i + n]) and _columns(lines[i:i + n])), 0)
    # Headings over two lines can match by their first line alone.
    if size and i + size < len(lines) and not _has_data(lines[i + size]) and _close(lines[i:i + size + 1]):
        below = " ".join(w["text"] for w in lines[i + size])
        # Long text in one column with no rule above it is already the first transaction.
        under = [c for c in _columns(lines[i:i + size]) if any(w["x0"] < c.right and w["x1"] > c.left for w in lines[i + size])]
        is_text = lines[i + size][0]["row"] != lines[i][0]["row"] or (len(under) < 2 and len(lines[i + size]) > 2)
        if not is_text and _columns(lines[i:i + size + 1]) and not _find_date(below) and not OPENING.search(below):
            size += 1
    return size


def _close(lines: list[list[dict]]) -> bool:
    return all(b[0]["top"] - a[0]["bottom"] < 8 for a, b in zip(lines, lines[1:]))


def _has_data(line: list[dict]) -> bool:
    return any(MONEY.match(w["text"]) for w in line)


def _split(
    line: list[dict], columns: list[Column], by_edges: bool
) -> tuple[list[str], dict[str, tuple[int, bool]], list[str]]:
    """The parts of a line's date, its amounts by column with whether their sign is known, and the other words."""
    dates, words = [], []
    money: dict[str, tuple[int, bool]] = {}
    money_columns = [c for c in columns if c.kind in MONEY_COLUMNS]
    texts = [dict(w) for w in line]
    # Put back together what's printed apart: "₦ 1,200.00", "- 50.00" and "1,200.00 CR".
    for a, b in zip(texts, texts[1:]):
        if re.fullmatch(r"[-+−–(]?[^\w\s.,]{0,2}|[A-Z]{3}", a["text"]) and MONEY.match(b["text"]) and b["x0"] - a["x1"] < 8:
            b["text"], b["x0"], a["text"] = a["text"] + b["text"], a["x0"], ""
        elif MONEY.match(a["text"]) and re.fullmatch(r"(cr|dr|od)\.?", b["text"], re.I) and b["x0"] - a["x1"] < 12:
            a["text"], a["x1"], b["text"] = a["text"] + b["text"], b["x1"], ""
    for word in texts:
        text = word["text"]
        if not text:
            continue
        if found := MONEY.match(text):
            if by_edges:
                column = min(money_columns, key=lambda c: _distance(word, c))
                fits = _distance(word, column) < 12
            else:
                column = next(c for c in reversed(columns) if c.start <= word["x0"] or c is columns[0])
                fits = column in money_columns
            if fits and column.kind not in money:
                money[column.kind] = _amount(found, column.kind)
                continue
        column = next(c for c in reversed(columns) if c.start <= word["x0"] or c is columns[0])
        month = re.fullmatch(MONTH + r"[.,]?", text, re.I)
        if "date" in column.kind and (PART_OF_A_DATE.match(text) or month or _find_date(text)):
            if column.kind == "date":
                dates.append(text)
        elif column.kind not in ("ignored", "value_date"):
            words.append(text)
    return dates, money, words


def _distance(word: dict, column: Column) -> float:
    middle = (word["x0"] + word["x1"]) / 2 - (column.left + column.right) / 2
    return min(abs(word["x1"] - column.right), abs(word["x0"] - column.left), abs(middle))


def _amount(found: re.Match, column: str) -> tuple[int, bool]:
    digits = int(re.sub(r"\D", "", found["number"]))
    side = (found["side"] or "").lower()
    negative = bool(found["open"] and found["close"]) or found["after"] == "-" or (found["sign"] or found["sign2"]) in tuple("-−–")
    if column == "debit":
        return -digits, True
    if column == "credit":
        return digits, True
    if side:
        return (digits if side == "cr" else -digits), True
    return (-digits if negative else digits), negative or "+" in (found["sign"], found["sign2"])


def _find_date(text: str) -> re.Match | None:
    return ISO_DATE.search(text) or next((m for p in NAMED_DATES if (m := p.search(text))), None) or NUMBER_DATE.search(text)


def find_day(text: str) -> date | None:
    """The date in a short text, with the day before the month."""
    found = _find_date(text)
    return _date(found, False, None) if found and found["year"] else None


def _transactions(rows: list[Row], everything: str) -> tuple[list[Transaction], list[int | None]]:
    numbers = [m for r in rows if (m := _find_date(r.date_text)) and "first" in m.groupdict()]
    month_first = any(int(m["second"]) > 12 for m in numbers)
    if month_first and any(int(m["first"]) > 12 for m in numbers):
        raise StatementError("its dates couldn't be understood")
    if numbers and not month_first and not any(int(m["first"]) > 12 for m in numbers):
        # Either could be the month. Statements are in order, so the right one gives the shortest jumps.
        jumps = {}
        for guess in (False, True):
            days = [_date(m, guess, None) for m in numbers]
            jumps[guess] = sum(abs((b - a).days) for a, b in zip(days, days[1:]) if a and b)
        month_first = jumps[True] < jumps[False]
    printed = [d for line in everything.split("\n") for p in (ISO_DATE, *NAMED_DATES, NUMBER_DATE) for m in p.finditer(line)
               if m["year"] and (d := _date(m, month_first, None))]
    latest = max((d for d in printed if d <= date.today()), default=date.today())

    transactions = []
    for row in rows:
        found = _find_date(row.date_text)
        day = _date(found, month_first, latest, min(printed, default=None)) if found else None
        if not day:
            raise StatementError("its dates couldn't be understood")
        transactions.append(Transaction(day, " ".join(row.words)[:300], row.amount, row.balance))
    return transactions, [r.opening for r in rows]


def _date(found: re.Match, month_first: bool, latest: date | None, earliest: date | None = None) -> date | None:
    parts = found.groupdict()
    if "first" in parts:
        day, month = (parts["second"], parts["first"]) if month_first else (parts["first"], parts["second"])
    else:
        day, month = parts["day"], MONTHS.get(parts["month"].lower()[:3]) or parts["month"]
    year = int(parts["year"]) if parts["year"] else (latest or date.today()).year
    try:
        if not parts["year"]:
            # "28 Dec" on a statement up to January is from the year before.
            day_found = datetime(year, int(month), int(day)).date()
            before = day_found.replace(year=year - 1)
            too_early = earliest and before < earliest - timedelta(days=31) and day_found <= date.today()
            return before if latest and day_found > latest and not too_early else day_found
        return date(year + 2000 if year < 100 else year, int(month), int(day))
    except ValueError:
        return None


def _check(
    transactions: list[Transaction], signed: list[bool], openings: list[int | None]
) -> tuple[list[Transaction], bool]:
    """Proves the amounts against the running balance, and works out which are money out if that isn't printed."""
    # When some have a sign, those without one are money in.
    unsure = not all(signed) and not any(s and t.amount < 0 for s, t in zip(signed, transactions))
    if not any(t.balance is not None for t in transactions):
        if unsure:
            raise StatementError("it doesn't show which amounts are money out")
        return sorted(transactions, key=lambda t: t.day), False

    def problems(order: list[Transaction], starts: list[int | None]) -> list[Transaction]:
        wrong, balance, waiting = [], None, 0
        for item, start in zip(order, starts):
            if start is not None:
                balance, waiting = start, 0
            if unsure and balance is not None and item.balance is not None:
                item.amount = abs(item.amount) * (1 if item.balance >= balance + waiting else -1)
            waiting += item.amount
            if item.balance is not None:
                if balance is not None and balance + waiting != item.balance:
                    wrong.append(item)
                balance, waiting = item.balance, 0
        return wrong

    newest_first = list(reversed(transactions))
    if transactions[0].day > transactions[-1].day:
        order, wrong = newest_first, problems(newest_first, [None] * len(openings))
    else:
        order, wrong = transactions, problems(transactions, openings)
        if wrong and transactions[0].day == transactions[-1].day:
            order, wrong = newest_first, problems(newest_first, [None] * len(openings))
    if unsure and order[0].balance is not None and openings[0] is None:
        raise StatementError("it doesn't show whether the first amount is money in or out")
    if wrong:
        first = wrong[0]
        raise StatementError(
            f"{len(wrong)} of its {len(order)} lines don't add up, starting at {first.day:%d %b %Y} ({first.text[:40]})"
        )
    last_proved = order[-1].balance is not None
    # Some banks only print the balance at the end of each day, so fill in the rest.
    for before, item in zip(order, order[1:]):
        if item.balance is None and before.balance is not None:
            item.balance = before.balance + item.amount
    for item, after in reversed(list(zip(order, order[1:]))):
        if item.balance is None and after.balance is not None:
            item.balance = after.balance - after.amount
    return order, last_proved


def _currency(everything: str) -> str:
    if named := re.search(r"currency\W{0,3}([A-Z]{3})\b", everything, re.I):
        return named[1].upper()
    if re.search(r"currency\W{0,3}(nigerian )?naira\b", everything, re.I):
        return "NGN"
    found = Counter(CURRENCIES[c] for c in everything if c in CURRENCIES) or Counter(CODES.findall(everything))
    if not found and re.search(r"\bnaira\b", everything, re.I):
        return "NGN"
    return found.most_common(1)[0][0] if found else ""

#!/usr/bin/env python3
"""Grocery receipt price log. Checks receipts, saves prices, reports changes.

Exit codes: 0 done, 1 problem (nothing saved), 2 needs an answer from the person.
Standard library only. Works on Python 3.9 and later.
"""
import argparse
import contextlib
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

OK, PROBLEM, ASK = 0, 1, 2
CENT, HALF_CENT = Decimal("0.01"), Decimal("0.005")
MAX_ITEMS, MAX_TEXT, MAX_BYTES = 300, 300, 1_000_000
MAX_PDF_BYTES, MAX_PDF_PAGES, MAX_PDF_TEXT, MAX_LINE = 20_000_000, 50, 1_000_000, 2_000
MAX_VALUE = 1_000_000
LOCK_SECONDS = 20
# Limits on what one command prints. --from shows the next part.
SHOW_ROWS, SHOW_ITEMS, SHOW_CHANGES, SHOW_ASKS, SHOW_NAME = 60, 100, 25, 20, 100
MIN_BASKET_DAYS = 28
# Two prices closer than this are the same. Converting sizes, such as grams to ounces, leaves tiny differences.
NOISE = Decimal("0.00005")
WFM = "Whole Foods Market"

# STORE_ALIASES, UNIT_WORDS, SIZE_RE, MULTIPACK_RE, NUTRIENT_RE, and clean() decide how an item is stored. Saved
# links and names point at those stored values. If one of them changes, old rows need a migration, or people lose
# their answers.
STORE_ALIASES = {
    "whole foods": WFM, "whole foods market": WFM, "whole foods mkt": WFM, "wfm": WFM,
}

LOG_COLS = ["store", "branch", "date", "item", "size", "unit", "quantity", "source", "flags",
            "regular_price", "paid_amount", "regular_unit_price", "paid_unit_price"]
ITEM_COLS = ("store", "item", "size", "unit")
LINK_COLS = [f"{c}_{side}" for side in "ab" for c in ITEM_COLS] + ["kind"]
LINK_KINDS = ["same", "size", "similar"]
NAME_COLS = ["store", "item", "plain_name", "size", "unit"]

RECEIPT_FIELDS = {"store", "branch", "date", "subtotal", "subtotal_basis", "item_savings",
                  "order_discount", "tax", "fees", "total", "complete", "items"}
ITEM_FIELDS = {"name", "size", "unit", "quantity", "regular_price", "promotion", "paid"}

# unit -> (dimension, amount in the base unit: oz, fl oz, or ct)
UNITS = {
    "oz": ("weight", Decimal(1)), "lb": ("weight", Decimal(16)),
    "g": ("weight", Decimal("0.03527396195")), "kg": ("weight", Decimal("35.27396195")),
    "fl oz": ("volume", Decimal(1)), "pt": ("volume", Decimal(16)), "qt": ("volume", Decimal(32)),
    "gal": ("volume", Decimal(128)), "ml": ("volume", Decimal("0.0338140227")),
    "l": ("volume", Decimal("33.8140227")), "ct": ("count", Decimal(1)),
}
BASE = {"weight": "oz", "volume": "fl oz", "count": "ct"}
UNIT_WORDS = {
    "fz": "fl oz", "floz": "fl oz", "oz": "oz", "ounce": "oz", "ounces": "oz",
    "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb", "g": "g", "kg": "kg",
    "ct": "ct", "count": "ct", "pk": "ct", "pack": "ct", "gal": "gal", "gallon": "gal",
    "qt": "qt", "quart": "qt", "pt": "pt", "pint": "pt", "ml": "ml", "l": "l",
    "liter": "l", "liters": "l",
}
SIZE_RE = re.compile(
    r"(?<![\d./])(?<!\d,)(\d+(?:\.\d+)?)[\s-]*(fl\.?\s*oz|fz|ounces?|oz|pounds?|lbs?|kg|g|count|ct|pack|pk|"
    r"gallon|gal|quart|qt|pint|pt|ml|liters?|l)\b", re.I)
# Wording that means the printed size may not be the size of the whole package.
MULTIPACK_RE = re.compile(
    r"(?<![a-z])[x\u00d7]\s*\d|\d\s*[x\u00d7](?![a-z])|\b(?:pack|case|box|set)\s+of\s+\d"
    r"|\d[\s-]*(?:cans|bottles)\b", re.I)
NUTRIENT_RE = re.compile(r"\d\s*g\s+(?:of\s+)?(?:\w+\s+)?(?:protein|sugars?|fib(?:er|re)|carbs?|fat)\b", re.I)
FRACTIONS = "\u00bc-\u00be\u2150-\u215e"

# These patterns are a backstop, and they miss some forms. The main protection is SKILL.md, which tells Claude to leave
# personal details out. When a text could be an address or a product, the script refuses it.
EMAIL_RE = re.compile(r"\S+@\S+\.\S+")
CARD_RE = re.compile(
    r"(?:[*\u2022\u25cf\u2219]+\s?|#{2,}\s?|\.{2,}\s?|\bx{2,}[\s-]?|\bx|\bend(?:ing|s)\W+(?:(?:in|with)\W+)?x?"
    r"|\blast\s+(?:4|four)\b(?:\W+digits\b)?\W*x?"
    r"|\b(?:visa|master\s?card|amex|american\s+express)\b(?:\W+[a-z]+){0,3}\W*x?"
    r"|\b(?:discover(?:\s+it)?|debit|credit|card|mc|ebt|account|acct)\b"
    r"(?:\W+(?:card|debit|credit|no|number|ending|in|with))*\W*x?)\d{4}\b", re.I)
LONG_NUMBER_RE = re.compile(
    r"\d(?:[\s().-]*\d){8,}|\b\d{3}-\d{4}\b"
    r"|\b(?:order|member|membership|loyalty|rewards?|transaction|trans|account|acct|receipt|invoice|reference|ref"
    r"|phone)\b"
    r"\W*(?:(?:no|number|id)\b\W*)?(?:[a-z]{1,4}-?)?\d{5,}", re.I)
PO_BOX_RE = re.compile(r"\bp\.?\s*o\.?\s*box\W*\d", re.I)
STREET_WORD = (
    r"(?:street|str|st|avenue|ave|av|boulevard|blvd|road|rd|lane|ln|highway|hwy|parkway|pkwy|drive|dr|circle|cir|court"
    r"|ct|way|place|pl|plaza|plz|terrace|ter|square|sq|trail|trl|loop|row|alley|pike|turnpike|tpke|expressway|expy"
    r"|walk|path)\b")
# A house number, up to four words, and a street word, with no comma in between.
HOUSE_START = r"\b\d{1,6}[a-z]?\s+(?:(?:\d+(?:st|nd|rd|th)|[^\W\d_][\w.'\u2019-]*)\s+)"
STREET_RE = re.compile(
    rf"{HOUSE_START}{{1,4}}{STREET_WORD}|{HOUSE_START}{{0,3}}(?:broadway|highway|hwy|avenue|ave|route|rte)\b", re.I)
BRANCH_STREET_RE = re.compile(r"^\s*\d{1,6}\s+[A-Za-z]")
# The next words finish a street name: a street word, then the end of the text, a comma, an apartment, or a ZIP code.
NAME_WORD = r"(?:\s+(?:\d+(?:st|nd|rd|th)\b|[^\W\d_][\w.'\u2019-]*))"
STREET_ENDS = (rf"{NAME_WORD}{{0,3}}\s+{STREET_WORD}\.?\s*"
               r"(?:$|[,;(#]|(?:apt|apartment|suite|ste|unit|floor)\b|[^,]*\b\d{5}\b)")
# Short forms that are almost always a street, even with more words after them, as in "99 Pack Creek Rd Testville".
STREET_SHORT = rf"{NAME_WORD}{{0,3}}\s+(?:ave|blvd|rd|ln|hwy|pkwy|tpke|expy)\b"
# Right after a size, these start a brand more often than they end a street, as in "6 ct St Pierre Buns".
STREET_NEXT = rf"\s+(?!(?:st|dr|way|square)\b){STREET_WORD}"
STATE = (r"(?:a[klrz]|c[aot]|d[ce]|fl|ga|hi|i[adln]|k[sy]|la|m[adeinost]|n[cdehjmvy]|o[hkr]|pa|ri|s[cd]|t[nx]|ut|v[at]"
         r"|w[aivy])(?=\W*(?:$|\d{5}\b))")
# Food names that use a street word, and brand names that start with a number. A brand doesn't count when the rest of a
# street name comes next, or a state that ends the text or comes before a ZIP code, as in "99 Dr Brown's Way" or
# "99 Fixture St Pierre SD".
FOOD_STREET_RE = re.compile(
    r"\b(?:rocky\s+road|pike\s+place|milky\s+way|sesame\s+street|street\s+(?:corn|tacos?|food)|krispies?\s+squares?"
    r"|trail\s+(?:mix|bars?)|365\s+(?:by\s+whole\s+foods|everyday\s+value|organic)"
    r"|(?:st\.?\s+(?:louis|dalfour|pierre|agur|emilion)|dr\.?\s+(?:pepper|bronner|praeger|brown))"
    r"(?:['\u2019]?s)?['\u2019]?"
    rf"(?!['\u2019]|,?\s+{STATE}|\s+{STREET_WORD}|{STREET_ENDS}|{STREET_SHORT}))(?!\w)", re.I)
# Sizes that come before a name, as in "16 oz Moon Lane Butter". Units that often start a street name stay out of this
# list, as in "99 L Street", "99 Pt Pleasant Ave", and "99 Pound Ridge Rd". The others stay in the text when the next
# words look like the rest of a street name, as in "99 Pack Creek Rd". "99 Pk Ave" and "99 ML King Blvd" aren't sizes.
# Known misses: "99 PACK ST TESTVILLE" looks the same as "6 ct St Moonbeam Rolls", and "99 Pack Creek Road Testville"
# looks the same as "6 pack Moon Road Ale". So do "99 Trail Mix Rd", "99 Fixture St Pierre", and forms such as
# "99 Fixture St Pierre South Dakota" and "99 Dr Brown's Hill Road Testville". Stricter rules refused real products.
PLAIN_SIZE_RE = re.compile(
    r"(?<![\d./])\d+(?:\.\d+)?[\s-]*(?:(?:fl\.?\s*oz|fz|oz|ounces?|lbs?|kg)\b"
    rf"|(?:(?:pack|gal|gallons?|quarts?|pint)\b(?!{STREET_SHORT})|(?:ct|qt)\b|pk\b(?!\s+{STREET_WORD}))"
    rf"(?!{STREET_NEXT}|{STREET_ENDS})|ml\b(?!\W+king\b))", re.I)


class Problem(Exception):
    """Stops the command. The message never holds receipt text."""


# ---------- values ----------

def clean(text):
    text = re.sub(rf"(?<=\d)(?=[{FRACTIONS}])", " ", text)
    text = unicodedata.normalize("NFKC", text).replace("\u2044", "/")
    text = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in text)
    return re.sub(r" +", " ", text).strip()


def key(text):
    return clean(text).casefold()


def check_text(value, where, kind="place", required=True):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise Problem(f"{where} must be text.")
    if len(value) > MAX_TEXT:
        raise Problem(f"{where} is longer than {MAX_TEXT} characters.")
    value = clean(value)
    if required and not value:
        raise Problem(f"{where} is empty.")
    if EMAIL_RE.search(value) or CARD_RE.search(value) or LONG_NUMBER_RE.search(value):
        raise Problem(f"{where} looks like it holds personal details (email, card, or long number).")
    if has_street(value, kind):
        raise Problem(f"{where} looks like it holds a street address.")
    return value


def has_street(value, kind):
    """kind is item, place, or branch. Sizes and food names come out of an item name first. The comma that replaces them
    keeps the words on each side apart."""
    if kind == "item":
        value = PLAIN_SIZE_RE.sub(" , ", FOOD_STREET_RE.sub(" , ", value))
    return bool(STREET_RE.search(value) or PO_BOX_RE.search(value)
                or (kind == "branch" and BRANCH_STREET_RE.search(value)))


def check_number(value, where, places=2, required=True, positive=False):
    if value is None:
        if required:
            raise Problem(f"{where} is missing.")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise Problem(f"{where} must be a number.")
    value = Decimal(value)
    if not value.is_finite():
        raise Problem(f"{where} must be a normal number.")
    if value < 0 or (positive and value == 0):
        raise Problem(f"{where} must be {'more than' if positive else 'at least'} zero.")
    if value >= MAX_VALUE or value != round(value, places):
        raise Problem(f"{where} is too big or has more than {places} decimal places.")
    return value


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def slack(quantity):
    """How far a line can be off when the receipt rounds a price such as 3 for $5.00 to whole cents."""
    if quantity <= 1 or quantity != quantity.to_integral_value():
        return Decimal(0)
    return (quantity * HALF_CENT).quantize(CENT, rounding=ROUND_DOWN)


def shorten(text):
    return text if len(text) <= SHOW_NAME else text[:SHOW_NAME - 3] + "..."


def plain(value):
    if value is None:
        return ""
    return format(value.normalize(), "f") if value else "0"


def store_name(text):
    return STORE_ALIASES.get(key(text), clean(text))


def read_size(name):
    """Returns (size, unit, flag). Never guesses."""
    found = {}
    for number, word in SIZE_RE.findall(name):
        unit = UNIT_WORDS[re.sub(r"[.\s]", "", word.lower())]
        dimension, factor = UNITS[unit]
        found.setdefault((dimension, Decimal(number) * factor), (Decimal(number), unit))
    # A number this big is an item code, not a size.
    found = {k: v for k, v in found.items() if 0 < v[0] < MAX_VALUE}
    if len(found) > 1 or (found and (MULTIPACK_RE.search(name) or NUTRIENT_RE.search(name))):
        return None, "", "size_unclear"
    if not found:
        return None, "", "size_missing"
    size, unit = next(iter(found.values()))
    return size, unit, ""


def check_size(size, unit, where):
    size = check_number(size, f"{where} size", places=3, required=False, positive=True)
    if unit is not None and not isinstance(unit, str):
        raise Problem(f"{where} unit must be text.")
    unit = (unit or "").strip().lower()
    unit = UNIT_WORDS.get(re.sub(r"[.\s]", "", unit), unit)
    if (size is None) != (unit == ""):
        raise Problem(f"{where} needs both a size and a unit, or neither.")
    if unit and unit not in UNITS:
        raise Problem(f"{where} has a unit the script doesn't know.")
    return size, unit


# ---------- receipts ----------

def check_receipt(raw):
    if not isinstance(raw, dict):
        raise Problem("The receipt must be one JSON object.")
    if set(raw) - RECEIPT_FIELDS:
        raise Problem("The receipt has a field that isn't allowed.")
    complete = raw.get("complete")
    if not isinstance(complete, bool):
        raise Problem("complete must be true or false.")
    text_date = raw.get("date")
    if not isinstance(text_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_date):
        raise Problem("The date is missing or isn't YYYY-MM-DD.")
    try:
        date = dt.date.fromisoformat(text_date)
    except ValueError:
        raise Problem("The date isn't a real date.") from None
    if not dt.date(2000, 1, 1) <= date <= dt.date.today():
        raise Problem("The date is in the future or too old.")
    basis = raw.get("subtotal_basis", "before_promotions")
    if basis not in ("before_promotions", "after_promotions"):
        raise Problem("subtotal_basis must be before_promotions or after_promotions.")
    receipt = {
        "store": store_name(check_text(raw.get("store"), "The store name")),
        "branch": check_text(raw.get("branch"), "The branch", kind="branch", required=False),
        "date": date, "complete": complete, "subtotal_basis": basis,
        "subtotal": check_number(raw.get("subtotal"), "The subtotal", required=complete),
        "total": check_number(raw.get("total"), "The total", required=complete),
        "item_savings": check_number(raw.get("item_savings"), "The item savings", required=False),
    }
    for field in ("order_discount", "tax", "fees"):
        receipt[field] = check_number(raw.get(field), field, required=False) or Decimal(0)
    items = raw.get("items")
    if not isinstance(items, list) or not items:
        raise Problem("The receipt has no items.")
    if len(items) > MAX_ITEMS:
        raise Problem(f"The receipt has more than {MAX_ITEMS} items.")
    receipt["items"] = [check_item(item, n) for n, item in enumerate(items, 1)]
    return receipt


def check_item(raw, number):
    where = f"Item {number}"
    if not isinstance(raw, dict):
        raise Problem(f"{where} must be a JSON object.")
    if set(raw) - ITEM_FIELDS:
        raise Problem(f"{where} has a field that isn't allowed.")
    name = check_text(raw.get("name"), f"{where} name", kind="item")
    if re.fullmatch(r"(bag fee|bottle deposit|crv|deposit)", name, re.I):
        raise Problem(f"{where} is a fee. Put it in fees, not in the item list.")
    size, unit = check_size(raw.get("size"), raw.get("unit"), where)
    flag = ""
    if size is None:
        size, unit, flag = read_size(name)
    return {
        "name": name, "size": size, "unit": unit, "flag": flag,
        "quantity": check_number(raw.get("quantity"), f"{where} quantity", places=3, positive=True),
        "regular_price": check_number(raw.get("regular_price"), f"{where} regular price"),
        "promotion": check_number(raw.get("promotion"), f"{where} promotion", required=False) or Decimal(0),
        "paid": check_number(raw.get("paid"), f"{where} paid amount"),
    }


def line_total(item):
    """Quantity times price. Uses the receipt's own amount when only cent rounding separates the two."""
    expected, printed = money(item["quantity"] * item["regular_price"]), item["paid"] + item["promotion"]
    return printed if abs(printed - expected) <= slack(item["quantity"]) else expected


def line_problems(receipt):
    out = []
    for n, item in enumerate(receipt["items"], 1):
        expected = line_total(item) - item["promotion"]
        if expected != item["paid"]:
            out.append(f"Item {n}: quantity times price minus promotion is ${expected:.2f}, "
                       f"but the receipt says ${item['paid']:.2f}.")
    return out


def total_problems(receipt):
    items = receipt["items"]
    promotions = sum((i["promotion"] for i in items), Decimal(0))
    paid = sum((i["paid"] for i in items), Decimal(0))
    subtotal = paid if receipt["subtotal_basis"] == "after_promotions" else sum(map(line_total, items), Decimal(0))
    fees, discount = receipt["fees"], receipt["order_discount"]
    checks = [("Subtotal", subtotal, receipt["subtotal"]), ("Item savings", promotions, receipt["item_savings"]),
              ("Total", paid - discount + receipt["tax"] + fees, receipt["total"])]
    out = []
    for label, mine, printed in checks:
        if printed is None or printed == mine or (label == "Subtotal" and subtotal_fits(receipt, mine)):
            continue
        out.append(f"{label}: the items add up to ${mine:.2f}, but the receipt says ${printed:.2f} "
                   f"(off by ${abs(mine - printed):.2f}).")
    return out


def subtotal_fits(receipt, mine):
    """A store can take the order discount off before the subtotal, and count all or none of the fees in it. It can also
    count some of the fees, but only a printed total can prove that."""
    fees, extras = receipt["fees"], {receipt["subtotal"] - mine, receipt["subtotal"] - mine + receipt["order_discount"]}
    if receipt["total"] is None:
        return bool(extras & {Decimal(0), fees})
    return any(0 <= extra <= fees for extra in extras)


# ---------- Whole Foods PDFs ----------

def pdf_to_text(path):
    if path.stat().st_size > MAX_PDF_BYTES:
        raise Problem("The PDF is over 20 MB, so the script won't read it.")
    tool = shutil.which("pdftotext") or "/opt/homebrew/bin/pdftotext"
    try:
        done = subprocess.run([tool, "-layout", "-l", str(MAX_PDF_PAGES), str(path), "-"],
                              capture_output=True, timeout=60)
    except FileNotFoundError:
        raise Problem("This computer doesn't have pdftotext, so the script can't read the PDF. Share screenshots "
                      "of the order instead. Or install Poppler, a free tool that includes pdftotext.") from None
    except subprocess.TimeoutExpired:
        raise Problem("Reading the PDF took too long.") from None
    except OSError:
        raise Problem("This computer couldn't start pdftotext. Share screenshots of the order instead.") from None
    if done.returncode != 0:
        raise Problem("The PDF couldn't be read. It may be damaged or not a real PDF.")
    if len(done.stdout) > MAX_PDF_TEXT:
        raise Problem("The PDF holds too much text to be one order.")
    return done.stdout.decode("utf-8", "replace")


NOISE_RE = re.compile(r"^(https?://.*|Order Details\s+\d+/\d+/\d+.*|Page \d+ of \d+|Tare Weight:.*|"
                      r"Deliver to\b[^$]*|Your Account\b[^$]*|(?:.*\s)?Hello,[^$]*)$")
END_RE = re.compile(r"^(Collapse|View all items|Need help with this order\?|Purchase Summary)")
PRICE_LINE_RE = re.compile(r"^(.+?)\s+\$([\d,]+\.\d{2})$")
QTY_RE = re.compile(r"^Qty:\s*(\d+(?:\.\d+)?)\s*(lb|oz|kg|g)?\s*@\s*\$([\d,]+\.\d{2})\s*(each|/\s*(?:lb|oz|kg|g))$",
                    re.I)
PROMO_RE = re.compile(r"^\$([\d,]+\.\d{2}) promotions? applied$", re.I)


def amount(text):
    return Decimal(text.replace(",", ""))


def parse_wfm_text(text):
    """Turns pdftotext output into a raw receipt. Copies only the fields it needs."""
    lines = [" ".join(line.split()) for line in text.replace("\f", "\n").splitlines()]
    lines = [line for line in lines if line]
    if "Items in your order" not in lines or not any("Whole Foods Market" in line for line in lines):
        raise Problem("This doesn't look like a Whole Foods order page.")
    if lines.count("Items in your order") > 1 or lines.count("Purchase Summary") > 1:
        raise Problem("This PDF holds more than one order. Make a separate PDF for each order.")
    if max(map(len, lines)) > MAX_LINE:
        raise Problem("The PDF has a line that's too long to be part of an order.")
    raw = {"store": WFM, "branch": None, "date": None, "subtotal": None, "item_savings": None,
           "fees": None, "total": None, "complete": True, "items": []}
    for line in lines:
        match = re.match(r"^Purchased at Whole Foods Market\s*-\s*(.+)$", line)
        if match and raw["branch"] is None:
            raw["branch"] = match.group(1)
        match = re.match(r"^Purchased on \w+, (\w+ \d{1,2}, \d{4})$", line)
        if match and raw["date"] is None:
            try:
                raw["date"] = dt.datetime.strptime(match.group(1), "%B %d, %Y").date().isoformat()
            except ValueError:
                # Not a real date. Leave it empty, and check_receipt stops with a clear message.
                raw["date"] = None
    if any(line.startswith("View all items") for line in lines):
        raw["complete"] = False

    item = None
    for line in lines[lines.index("Items in your order") + 1:]:
        if END_RE.match(line):
            break
        if NOISE_RE.match(line):
            continue
        qty, promo, priced = QTY_RE.match(line), PROMO_RE.match(line), PRICE_LINE_RE.match(line)
        if qty and item:
            item["quantity"], item["regular_price"] = Decimal(qty.group(1)), amount(qty.group(3))
            if qty.group(2):
                item["size"], item["unit"] = 1, qty.group(2).lower()
        elif promo and item:
            item["promotion"] = item.get("promotion", Decimal(0)) + amount(promo.group(1))
        elif priced and (item is None or "quantity" in item):
            item = {"name": priced.group(1), "paid": amount(priced.group(2))}
            raw["items"].append(item)
            if len(raw["items"]) > MAX_ITEMS:
                raise Problem(f"The receipt has more than {MAX_ITEMS} items.")
        elif item and "quantity" not in item:
            item["name"] += " " + line
            if len(item["name"]) > MAX_TEXT:
                raise Problem(f"Item {len(raw['items'])} name is longer than {MAX_TEXT} characters.")
    raw["items"] = [i for i in raw["items"] if key(i["name"]) != "bag fee"]

    if "Purchase Summary" in lines:
        for line in lines[lines.index("Purchase Summary") + 1:]:
            for label, field in (("Item Subtotal", "subtotal"), ("Total Savings", "item_savings"),
                                 ("Tax and Fees", "fees"), ("Grand Total", "total")):
                match = re.match(rf"^{label}\s+-?\$([\d,]+\.\d{{2}})$", line)
                if match and raw[field] is None:
                    raw[field] = amount(match.group(1))
    if raw["subtotal"] is None or raw["total"] is None:
        raw["complete"] = False
    return raw


# ---------- files ----------

def input_path(text, suffixes):
    path = Path(os.path.abspath(os.path.expanduser(text)))
    if path.suffix.lower() not in suffixes:
        raise Problem(f"The file must end in {' or '.join(suffixes)}.")
    if not path.is_file():
        raise Problem("That file doesn't exist.")
    return path


def load_json(path):
    """Returns the value and the bytes it came from."""
    def reject(_):
        raise Problem("The file has a number that isn't a normal number.")
    if path.stat().st_size > MAX_BYTES:
        raise Problem("The JSON file is too big.")
    try:
        data = path.read_bytes()
        return json.loads(data.decode("utf-8-sig"), parse_float=Decimal, parse_constant=reject), data
    except (ValueError, InvalidOperation, RecursionError):
        raise Problem("The file isn't valid JSON.") from None


def load_receipt(text):
    path = input_path(text, (".pdf", ".json"))
    if path.suffix.lower() == ".pdf":
        return check_receipt(parse_wfm_text(pdf_to_text(path))), "wfm-pdf", path, None
    raw, data = load_json(path)
    return check_receipt(raw), "read-by-claude", path, data


def to_cell(value):
    value = clean(str(value))
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def from_cell(value):
    value = value or ""
    return value[1:] if re.match(r"^'[=+\-@]", value) else value


def read_rows(path, columns):
    if not path.exists():
        return []
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != columns:
                raise Problem(f"{path.name} doesn't have the columns the script expects. Another app may have changed "
                              "it, or a newer version of this skill wrote it.")
            rows = list(reader)
    except (UnicodeDecodeError, csv.Error):
        raise Problem(f"{path.name} isn't a UTF-8 CSV file. Another app may have changed it.") from None
    for n, row in enumerate(rows, 2):
        if None in row or None in row.values():
            raise Problem(f"Row {n} of {path.name} has the wrong number of columns.")
    return [{c: from_cell(row[c]) for c in columns} for row in rows]


def try_lock(handle):
    """Returns False when another command holds the lock."""
    try:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    except BlockingIOError:
        return False
    except OSError:
        # On Windows this means the lock is taken. Elsewhere, this kind of drive has no locks, so go on without one.
        return bool(fcntl)
    return True


@contextlib.contextmanager
def locked(data, create=False):
    """Lets one command at a time change the log, so receipts added together all stay."""
    if create:
        data.mkdir(parents=True, exist_ok=True)
    elif not data.is_dir():
        raise Problem(f"There's no price log in {data}. Check the folder.")
    if fcntl:
        handle = os.open(data, os.O_RDONLY)
    else:
        name = hashlib.sha256(os.path.normcase(data.resolve()).encode()).hexdigest()[:16]
        handle = os.open(Path(tempfile.gettempdir()) / f"grocery-prices-{name}.lock", os.O_RDWR | os.O_CREAT)
    try:
        deadline = time.monotonic() + LOCK_SECONDS
        while not try_lock(handle):
            if time.monotonic() > deadline:
                raise Problem("Another command is changing the price log. Try again in a moment.")
            time.sleep(0.05)
        yield
    finally:
        os.close(handle)


def write_rows(path, columns, rows):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            writer.writerows([to_cell(row[c]) for c in columns] for row in rows)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def remove_pending(path, data, seen):
    """Deletes a JSON file only when it's a regular file directly inside the log folder's pending/, and only when it
    still holds what the script read. Another chat may have written a new receipt under the same name."""
    if path.suffix.lower() != ".json" or path.is_symlink():
        return
    real = path.resolve()
    if real.is_file() and real.parent == (data / "pending").resolve():
        try:
            if real.read_bytes() != seen:
                print("The file in pending changed after the script read it, so it's still there.")
                return
            real.unlink()
        except OSError:
            print("The script couldn't delete the file in pending. Delete it by hand.")


def stored_size(size, unit):
    """Checks a size and unit from a CSV file. Returns the size, or None when both are empty."""
    if not size and not unit:
        return None
    if unit not in UNITS or not 0 < Decimal(size) < MAX_VALUE:
        raise ValueError
    return Decimal(size)


def with_numbers(row, where):
    """Adds the parsed values that the report needs. Their names start with an underscore, and they're never saved."""
    try:
        qty, regular, paid = (Decimal(row[c]) for c in ("quantity", "regular_price", "paid_amount"))
        if not (0 < qty < MAX_VALUE and 0 <= regular < MAX_VALUE and 0 <= paid < MAX_VALUE):
            raise ValueError
        each = paid_each(paid, qty, regular)
        return {**row, "_ident": row_ident(row), "_date": dt.date.fromisoformat(row["date"]), "_qty": qty,
                "_regular": regular, "_size": stored_size(row["size"], row["unit"]), "_each": each,
                "_room": Decimal(0) if each == regular else rounding_room(qty)}
    except (ValueError, InvalidOperation):
        raise Problem(f"{where} has a value the script can't read. Another app may have changed it, or a newer version "
                      "of this skill wrote it.") from None


def read_log(data):
    return [with_numbers(row, f"Row {n} of price-log.csv")
            for n, row in enumerate(read_rows(data / "price-log.csv", LOG_COLS), 2)]


def load_links(data):
    links = read_rows(data / "item-links.csv", LINK_COLS)
    if any(link["kind"] not in LINK_KINDS for link in links):
        raise Problem("item-links.csv has a kind of link the script doesn't know. Another app may have changed it, "
                      "or a newer version of this skill wrote it.")
    return links


# ---------- add ----------

def paid_each(paid, quantity, regular):
    """Price paid for one unit. Uses the shelf price when nothing came off, so rounding never looks like a change."""
    return regular if abs(paid - money(quantity * regular)) <= slack(quantity) else paid / quantity


def rounding_room(quantity):
    """How far cent rounding can move the price paid for one unit on sale. By weight, the receipt rounds the price
    before the sale and the sale itself, so that's up to one cent on the line. Otherwise it's up to half a cent."""
    return (HALF_CENT if quantity == quantity.to_integral_value() else CENT) / quantity


def receipt_rows(receipt, source):
    rows = []
    for item in receipt["items"]:
        flags = [f for f in (item["flag"], "" if receipt["complete"] else "unverified") if f]
        size = item["size"]
        rows.append({
            "store": receipt["store"], "branch": receipt["branch"], "date": receipt["date"].isoformat(),
            "item": item["name"], "size": plain(size), "unit": item["unit"],
            "quantity": plain(item["quantity"]), "source": source, "flags": ";".join(flags),
            "regular_price": f"{item['regular_price']:.2f}", "paid_amount": f"{item['paid']:.2f}",
            "regular_unit_price": f"{item['regular_price'] / size:.4f}" if size else "",
            "paid_unit_price": (f"{paid_each(item['paid'], item['quantity'], item['regular_price']) / size:.4f}"
                                if size else ""),
        })
    return rows


def match_key(row):
    return key(row["item"]), row["size"], row["unit"], *(
        Decimal(row[c]) for c in ("quantity", "regular_price", "paid_amount"))


def by_weight(row):
    """True for loose items priced by the pound or kilogram. A package such as "Butter 1 lb" isn't one."""
    return row["size"] == "1" and row["unit"] in ("lb", "kg") and read_size(row["item"])[1] != row["unit"]


def show_size(row):
    if not row["size"]:
        return "size missing"
    return f"sold by the {row['unit']}" if by_weight(row) else f"{row['size']} {row['unit']}"


def show_rows(rows, first=1, more="use --from {}", branch=False):
    last = first + SHOW_ROWS - 1
    for row in rows[first - 1:last]:
        print(f"  - {shorten(row['item'])} | {show_size(row)} | quantity {row['quantity']} | "
              f"regular ${row['regular_price']} | paid ${row['paid_amount']}"
              + (f" | {shorten(row['branch']) or 'no branch'}" if branch else ""))
    if len(rows) > last:
        print(f"  - and {len(rows) - last} more. To see them, {more.format(last + 1)}.")


def cmd_add(args, data):
    receipt, source, path, seen = load_receipt(args.receipt)
    bad = line_problems(receipt)
    totals = total_problems(receipt)
    if bad or (totals and receipt["complete"]):
        print("Nothing saved. The numbers don't match the receipt:")
        show_capped(totals + bad, "-")
        return PROBLEM
    with locked(data, create=True):
        return save_receipt(args, data, receipt, source, path, seen)


def yes_code(receipt, same_day):
    """A number for this receipt and the rows it could replace. A yes counts only for what the person saw."""
    seen = repr((sorted(receipt.items()), [[row[c] for c in LOG_COLS] for row in same_day]))
    return int(hashlib.sha256(seen.encode()).hexdigest(), 16) % 900_000 + 100_000


def older_trip(same_day, branch):
    """The rows that --replace removes: the same branch, or the rows with no branch, or the only branch there is.
    Returns None when the rows come from several branches and nothing says which one it is."""
    trips = gather(same_day, lambda r: key(r["branch"]))
    for name in (key(branch), ""):
        if name in trips:
            return trips[name]
    return next(iter(trips.values())) if len(trips) == 1 else None


def rows_to_lose(old, rows):
    """The older rows that this receipt doesn't have. An item that was bought twice counts twice."""
    left, gone = Counter(map(row_ident, rows)), []
    for row in old or []:
        if left[row_ident(row)]:
            left[row_ident(row)] -= 1
        else:
            gone.append(shorten(row["item"]))
    return gone


def same_day_question(same_day, old, rows, gone, saved):
    text = f"The log already has {len(same_day)} items from this store on this date."
    if old is None:
        return (f"{text} They come from several branches, and this receipt's branch isn't one of them. A different "
                "trip? Use --separate. The same trip? Use the branch name from the log in the JSON file.")
    if saved:
        text += (" Every item on this receipt is one of them. The same receipt again? It's already saved, so change "
                 "nothing.")
    mine, theirs = rows[0]["branch"], old[0]["branch"]
    if mine and theirs and key(mine) != key(theirs):
        text += f" Those are from {shorten(theirs)}, and this receipt says {shorten(mine)}."
    text += (f" A different trip, or another part of the same trip? Use --separate. A corrected or fuller copy of the "
             f"same trip? Use --replace. It deletes {len(old)} older rows from "
             f"{shorten(theirs) or 'a trip with no branch'}")
    text += f", and {len(gone)} of them aren't on this receipt." if gone else "."
    return text + (" If those rows are from more than one trip, it deletes all of those trips." if len(old) > 1 else "")


def save_receipt(args, data, receipt, source, path, seen):
    # Read every file first. Nothing that can fail runs after the save.
    log, names, links = read_log(data), load_names(data), load_links(data)
    rows = receipt_rows(receipt, source)
    same_day = [r for r in log if key(r["store"]) == key(receipt["store"]) and r["_date"] == receipt["date"]]
    old, code = older_trip(same_day, receipt["branch"]), yes_code(receipt, same_day)
    gone, stale = rows_to_lose(old, rows), bool(args.code) and args.code != code
    corrected = args.replace
    if args.code != code:
        args.confirmed = args.new_store = args.replace = args.separate = False
    saved = False
    if same_day and not args.separate and not args.replace:
        upgrade = receipt["complete"] and any("unverified" in r["flags"] for r in same_day)
        branches = {key(r["branch"]) for r in same_day if r["branch"]}
        elsewhere = receipt["branch"] and branches and key(receipt["branch"]) not in branches
        new = Counter(map(match_key, rows)) - Counter(map(match_key, same_day))
        saved = not (upgrade or elsewhere or new)
        # With fewer items than the log, a complete receipt can be a corrected one, so that gets a question. So does an
        # incomplete one when the person asked to replace the older trip.
        if saved and not (gone and (receipt["complete"] or corrected)):
            print("Nothing saved. Every item on this receipt is already in the log. If the person says it's a "
                  f"different trip, use --separate --code {code}.")
            if stale:
                print("The code doesn't match. This receipt or the log changed after the question.")
            if gone:
                print("If it's a corrected copy that leaves out an item, use --replace with no code. The script then "
                      "shows what that deletes.")
            return OK

    asks = []
    if stale:
        asks.append("The code doesn't match. This receipt or the log changed after the question. Are these items "
                    "right?")
    if not receipt["complete"] and not args.confirmed:
        asks.append("This receipt is incomplete, so some items may be missing. Are these items right? "
                    "If yes, use --confirmed. They'll be marked unverified.")
        asks += [f"Warning: {p}" for p in total_problems(receipt)]
    known = {}
    for row in log:
        known.setdefault(key(row["store"]), row["store"])
    if key(receipt["store"]) in known:
        for row in rows:
            row["store"] = known[key(receipt["store"])]
    elif receipt["store"] != WFM and not args.new_store:
        listed = ", ".join(map(shorten, sorted(known.values())[:SHOW_CHANGES])) or "none yet"
        if len(known) > SHOW_CHANGES:
            listed += f", and {len(known) - SHOW_CHANGES} more"
        asks.append(f"{shorten(receipt['store'])} is a new store. Stores in the log: {listed}. "
                    "If it's really new, use --new-store.")
    same_day_open = same_day and not args.separate and (not args.replace or old is None)
    if same_day_open:
        asks.append(same_day_question(same_day, old, rows, gone, saved))
    if asks:
        print("Nothing saved yet. Questions for the person:")
        print("\n".join(f"  ? {a}" for a in asks))
        print(f"After a yes, run the same command with the flags and --code {code}.")
        if same_day_open and gone:
            print("These older items aren't on this receipt, so --replace would delete them:")
            show_capped(gone, "-")
        print("On this receipt:")
        show_rows(rows, args.first)
        if same_day:
            print("Already in the log:")
            show_rows(same_day, args.first, branch=True)
        return ASK

    kept = log
    if args.replace:
        dropped = {id(r) for r in old or []}
        kept = [r for r in log if id(r) not in dropped]
    questions = size_questions(rows, kept, links, names)
    write_rows(data / "price-log.csv", LOG_COLS, kept + rows)
    args.saved = True
    remove_pending(path, data, seen)
    print(f"Saved {len(rows)} items from {shorten(rows[0]['store'])} on {receipt['date']}.")
    print(f"Log folder: {data}")
    if args.replace:
        print(f"Replaced {len(old or [])} older rows.")
    if receipt["complete"]:
        print(f"Totals match: ${receipt['total']:.2f} paid.")
    show_rows(rows, more="use items")
    show_capped(questions)
    show_capped(lost_answers(log, kept + rows, links, names))
    return OK


def show_capped(lines, bullet="?"):
    for line in lines[:SHOW_ASKS]:
        print(f"  {bullet} {line}")
    if len(lines) > SHOW_ASKS:
        print(f"  {bullet} and {len(lines) - SHOW_ASKS} more like these.")


def size_questions(rows, log, links, names):
    """Asks about each new item that would have no size in the report."""
    new = [with_numbers(row, f"Item {n}") for n, row in enumerate(rows, 1)]
    # fill_sizes changes the rows, so it gets copies of the old ones.
    fill_sizes([dict(row) for row in log] + new, names, same_pairs(links))
    out = []
    for row in new:
        if not row["_size"]:
            why = "has more than one size" if "size_unclear" in row["flags"] else "has no size"
            out.append(f"{shorten(row['item'])} {why}. Ask the person for the total size, then use the name command.")
    return out


def lost_answers(before, after, links, names):
    """Says which saved links and names stopped working because a replaced receipt changed an item."""
    lost = {row_ident(r) for r in before} - {row_ident(r) for r in after}
    lost_names = {item_key(r) for r in before} - {item_key(r) for r in after}
    out = [f"The saved link between {shorten(link['item_a'])} and {shorten(link['item_b'])} no longer matches the "
           "log. If they still match, link them again." for link in links if lost & set(link_ends(link))]
    return out + [f"The saved name for {shorten(n['item'])} no longer matches the log. Name the item again."
                  for k, n in names.items() if k in lost_names]


def cmd_parse(args, data):
    receipt = check_receipt(parse_wfm_text(pdf_to_text(input_path(args.pdf, (".pdf",)))))
    print(f"{receipt['store']}, {shorten(receipt['branch']) or 'branch unknown'}, {receipt['date']}, "
          f"{'complete' if receipt['complete'] else 'incomplete'}")
    show_rows(receipt_rows(receipt, "wfm-pdf"), args.first)
    for name in ("subtotal", "item_savings", "fees", "total"):
        print(f"{name}: {'missing' if receipt[name] is None else format(receipt[name], '.2f')}")
    bad = (total_problems(receipt) if receipt["complete"] else []) + line_problems(receipt)
    if bad:
        show_capped(bad, "-")
    elif receipt["complete"]:
        print("The numbers match.")
    elif receipt["subtotal"] is None or receipt["total"] is None:
        print("Some totals are missing.")
    else:
        print("The item list is cut short. In the order, select View all items, then make the PDF again.")
    print("Nothing saved. This only shows the PDF.")
    return PROBLEM if bad else OK


# ---------- items, links, names ----------

def ident(store, item, size, unit):
    return key(store), key(item), str(size), unit


def row_ident(row):
    return ident(*(row[c] for c in ITEM_COLS))


def link_ends(link):
    return tuple(ident(*(link[f"{c}_{side}"] for c in ITEM_COLS)) for side in "ab")


def same_pairs(links):
    return [link_ends(link) for link in links if link["kind"] == "same"]


def item_key(row):
    return key(row["store"]), key(row["item"])


def list_items(log):
    seen = {}
    for row in log:
        seen.setdefault(row_ident(row), row)
    return list(seen.values())


def pick(items, number):
    if not 1 <= number <= len(items):
        raise Problem(f"There's no item number {number}. Run the items command for the list.")
    return items[number - 1]


def cmd_items(args, data):
    items = list_items(read_log(data))
    if not items:
        print(f"The log is empty. Log folder: {data}")
        return OK
    names = load_names(data)
    pick(items, args.first)
    last = min(args.first + SHOW_ITEMS - 1, len(items))
    for n in range(args.first, last + 1):
        row = items[n - 1]
        print(f"{n}. {label(row, names)} | {show_size(row)} | {shorten(row['store'])}")
    if last < len(items):
        print(f"Showing {args.first} to {last} of {len(items)}. For more, use items --from {last + 1}.")
    return OK


def cmd_link(args, data):
    with locked(data):
        items = list_items(read_log(data))
        a, b = pick(items, args.a), pick(items, args.b)
        if args.a == args.b:
            raise Problem("Pick two different items.")
        path = data / "item-links.csv"
        pair = {row_ident(a), row_ident(b)}
        links = [link for link in load_links(data) if set(link_ends(link)) != pair]
        new = {"kind": args.kind}
        for side, row in (("a", a), ("b", b)):
            new.update({f"{c}_{side}": row[c] for c in ITEM_COLS})
        write_rows(path, LINK_COLS, links + [new])
        args.saved = True
    print(f"Linked as {args.kind}: {shorten(a['item'])} ({shorten(a['store'])}) and "
          f"{shorten(b['item'])} ({shorten(b['store'])}).")
    return OK


def cmd_name(args, data):
    path = input_path(args.answer, (".json",))
    raw, seen = load_json(path)
    if not isinstance(raw, dict) or set(raw) - {"name", "size", "unit"}:
        raise Problem("The answer file may hold only name, size, and unit.")
    name = check_text(raw.get("name"), "The name", kind="item")
    size, unit = check_size(raw.get("size"), raw.get("unit"), "The answer")
    with locked(data):
        row = pick(list_items(read_log(data)), args.number)
        names = load_names(data)
        saved = {"size": plain(size), "unit": unit}
        old = names.get(item_key(row))
        kept = not size and old and old["size"]
        if kept:
            saved = {c: old[c] for c in saved}
        names[item_key(row)] = {"store": row["store"], "item": row["item"], "plain_name": name, **saved}
        write_rows(data / "item-names.csv", NAME_COLS, names.values())
        args.saved = True
    remove_pending(path, data, seen)
    print(f"Saved the name for {shorten(row['item'])} at {shorten(row['store'])}: {shorten(name)}.")
    if kept and takes_answer(row):
        print(f"Kept the size you gave before: {saved['size']} {saved['unit']}. If that's wrong, save the name again "
              "with the right size.")
    if size and not takes_answer(row) and (plain(size), unit) != (row["size"], row["unit"]):
        print(f"The size stays {show_size(row)}, because the receipt printed it. If that's wrong, fix the receipt "
              "and add it again with --replace.")
    return OK


def load_names(data):
    names = {}
    for n, row in enumerate(read_rows(data / "item-names.csv", NAME_COLS), 2):
        try:
            stored_size(row["size"], row["unit"])
        except (ValueError, InvalidOperation):
            raise Problem(f"Row {n} of item-names.csv has a size the script can't read.") from None
        names[item_key(row)] = row
    return names


def takes_answer(row):
    """The person's size wins over no size, or over one the script read from the name. It never replaces a size
    that the receipt gave on its own."""
    if not row["size"]:
        return True
    size, unit, _ = read_size(row["item"])
    return (plain(size), unit) == (row["size"], row["unit"])


def label(row, names):
    known = names.get(item_key(row))
    if known and key(known["plain_name"]) != key(row["item"]):
        return f"{shorten(known['plain_name'])} (printed: {shorten(row['item'])})"
    return shorten(row["item"])


# ---------- report ----------

def unit_price(row, paid=False):
    """Price in the base unit (oz, fl oz, or ct), or None when there's no size."""
    if not row["_size"]:
        return None
    return row["_each" if paid else "_regular"] / base_size(row)[1]


def dimension(row):
    return UNITS[row["unit"]][0] if row["_size"] else None


def base_size(row):
    return dimension(row), row["_size"] * UNITS[row["unit"]][1]


def show_unit(row, paid=False):
    value = unit_price(row, paid)
    if by_weight(row):
        return f"${value * UNITS[row['unit']][1]:.2f}/{row['unit']}"
    return f"{value * 100:.1f}\u00a2/{BASE[dimension(row)]}"


def percent(value):
    value = abs(value) * 100
    if value < Decimal("0.05"):
        return "less than 0.1%"
    return f"{value:.0f}%" if value >= 10 or value == value.to_integral_value() else f"{value:.1f}%"


def change_text(old, new):
    if old == new:
        return "no change"
    if old == 0:
        return "was free before"
    return f"{'up' if new > old else 'down'} {percent((new - old) / old)}"


def mark(*rows):
    return " [unverified]" if any("unverified" in r["flags"] for r in rows) else ""


def where(row):
    return ", ".join(shorten(row[c]) for c in ("store", "branch") if row[c])


def cluster(nodes, pairs):
    """Joins nodes that a chain of pairs connects. Returns a dict of node to group."""
    parent = {node: node for node in nodes}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for a, b in pairs:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    return {node: find(node) for node in parent}


def gather(rows, group_of):
    out = {}
    for row in rows:
        out.setdefault(group_of(row), []).append(row)
    return out


def fill_sizes(log, names, same):
    """Uses the person's sizes, then shares a size across "same" links, because those items are the same size."""
    for row in log:
        known = names.get(item_key(row))
        if known and known["size"] and takes_answer(row):
            row["_size"], row["unit"] = Decimal(known["size"]), known["unit"]
    member = cluster({r["_ident"] for r in log}, same)
    for rows in gather(log, lambda r: member[r["_ident"]]).values():
        sized = [r for r in rows if r["_size"] and not by_weight(r)]
        if len({base_size(r) for r in sized}) == 1:
            for row in rows:
                if not row["_size"]:
                    row["_size"], row["unit"] = sized[0]["_size"], sized[0]["unit"]


def one_per_day(rows):
    """Turns an item's lines into one row for each date, so two lines on one receipt never look like a price change.
    Lines at one regular price join, and the price paid is their average. If the regular prices differ, the cheapest
    one stands for that day. The rows must be in date order."""
    out = []
    for lines in gather(rows, lambda r: r["_date"]).values():
        joined = []
        for alike in gather(lines, lambda r: (r["_ident"], r["_regular"])).values():
            qty = sum(r["_qty"] for r in alike)
            joined.append({
                **alike[-1], "_each": sum(r["_each"] * r["_qty"] for r in alike) / qty,
                "_room": sum(r["_room"] * r["_qty"] for r in alike) / qty, "flags": ";".join(r["flags"] for r in alike),
                "branch": alike[-1]["branch"] if len({key(r["branch"]) for r in alike}) == 1 else ""})
        best = min(joined, key=lambda r: (not r["_size"], unit_price(r) or r["_regular"], r["item"]))
        out.append({**best, "_bought": sum(r["_qty"] for r in lines)})
    return out


def settle(old, new):
    return old if abs(new - old) <= old * NOISE else new


def compare_prices(first, last):
    """Returns (old, new, old paid, new paid) on a fair basis, or None. The rows are the same item."""
    if dimension(first) and dimension(first) == dimension(last):
        a, b = base_size(first)[1], base_size(last)[1]
    elif not first["_size"] and not last["_size"]:
        a = b = Decimal(1)
    else:
        return None
    old_paid, new_paid = first["_each"], last["_each"]
    # Just under the full room, so a change from $3.00 to $3.01 for one unit still counts.
    if abs(new_paid - old_paid) < (first["_room"] + last["_room"]) * Decimal("0.9999"):
        new_paid = old_paid
    old, old_paid = first["_regular"] / a, old_paid / a
    return old, settle(old, last["_regular"] / b), old_paid, settle(old_paid, new_paid / b)


def move(old, new):
    return abs(new - old) / old if old else Decimal(new != old)


def page(things, first):
    """The part of a list that one report shows."""
    return things[first - 1:first - 1 + SHOW_CHANGES]


def show_more(total, first):
    last = first + SHOW_CHANGES - 1
    if total > last:
        print(f"- and {total - last} more. To see them, use report --from {last + 1}.")
    elif first > 1 and total < first:
        print("- No more to show.")


def cmd_report(args, data):
    log = read_log(data)
    if not log:
        print(f"The log is empty. Add a receipt first. Log folder: {data}")
        return OK
    names, links = load_names(data), load_links(data)
    chosen = pick(list_items(log), args.item)["_ident"] if args.item else None
    # Rows are grouped by their printed values. Sizes the person gave change only the math.
    # A group is one product at one store. Two names there can be joined through a link to another store.
    joined = cluster({r["_ident"] for r in log}, same_pairs(links))
    member = {node: (root, node[0]) for node, root in joined.items()}
    only = member[chosen] if chosen else None
    fill_sizes(log, names, same_pairs(links))
    groups = gather(sorted(log, key=lambda r: r["_date"]), lambda r: member[r["_ident"]])
    groups = {group: one_per_day(rows) for group, rows in groups.items()}
    latest = {group: rows[-1] for group, rows in groups.items()}

    if only:
        print(f"REPORT ON ONE ITEM: {label(latest[only], names)}")
    else:
        trips = {(key(r["store"]), r["_date"]) for r in log}
        print(f"GROCERY PRICE REPORT: {len(groups)} items, {len(trips)} shopping days, "
              f"{min(r['_date'] for r in log)} to {max(r['_date'] for r in log)}")
    print("Prices come from past receipts, not today's shelf.")
    unverified = [r for r in log if "unverified" in r["flags"]]
    if unverified and not only:
        days = sorted({(r["_date"], shorten(r["store"])) for r in unverified}, reverse=True)
        listed = ", ".join(f"{store} on {date}" for date, store in days[:5]) + (" and others" if len(days) > 5 else "")
        print(f"Unverified: {len(unverified)} prices come from incomplete receipts ({listed}).")

    if only:
        show_changes({only: groups[only]}, names, 1, only)
    else:
        show_changes(groups, names, args.first)
        show_basket(groups)
    show_stores(latest, member, links, names, args.first, only)
    show_swaps(latest, member, links, names, args.first, only)
    return OK


def show_changes(groups, names, first_shown, only=None):
    """Prints the price changes, biggest first. For one item, it prints the prices even when nothing changed."""
    print("\nPRICE CHANGES (same item, same store chain)")
    changed, steady, unclear = [], [], []
    for rows in groups.values():
        if len(rows) < 2:
            continue
        prices = compare_prices(rows[0], rows[-1])
        if not prices:
            unclear.append(rows)
        elif prices[0] == prices[1] and prices[2] == prices[3]:
            steady.append((rows, prices))
        else:
            changed.append((rows, prices))
    changed.sort(key=lambda c: (move(*c[1][:2]), move(*c[1][2:])), reverse=True)
    for rows, (old, new, old_paid, new_paid) in changed + steady if only else page(changed, first_shown):
        print(f"- {label(rows[-1], names)}: regular price {change_text(old, new)}, "
              f"price paid {change_text(old_paid, new_paid)}{mark(rows[0], rows[-1])}")
        show_days(rows[0], rows[-1])
    if not only:
        show_more(len(changed), first_shown)
        if steady:
            print(f"- Items with no price change: {len(steady)}. To see one, use report --item.")
    if unclear:
        print(f"- Items that can't be compared, because the sizes don't match or one is missing: {len(unclear)}.")
        for rows in page(unclear, first_shown):
            print(f"    {label(rows[-1], names)}")
        show_more(len(unclear), first_shown)
    if only and not (changed or steady):
        show_days(*groups[only][-2:])
    if not (changed or steady or unclear):
        print("- This item has been bought on one day only." if only
              else "- No item has been bought on two different days yet.")


def show_days(*rows):
    for row in rows:
        unit = f", {show_unit(row)}" if row["_size"] else ", size missing"
        print(f"    {row['_date']} at {where(row)}: ${row['_regular']:.2f} regular{unit}, "
              f"${row['_each']:.2f} paid{mark(row)}")


def show_basket(groups):
    """Prices the first trip's amounts at both dates. Uses regular prices, so a sale never moves the basket."""
    before = after = Decimal(0)
    used = []
    for rows in groups.values():
        prices = compare_prices(rows[0], rows[-1])
        if prices and prices[0] > 0 and (rows[-1]["_date"] - rows[0]["_date"]).days >= MIN_BASKET_DAYS:
            cost = rows[0]["_bought"] * rows[0]["_regular"]
            before += cost
            after += cost * prices[1] / prices[0]
            used.append((rows[0], rows[-1]))
    print(f"\nBASKET (repeat items at least {MIN_BASKET_DAYS} days apart, regular prices)")
    if not used:
        print("- Not enough history yet.")
        return
    change = change_text(money(before), money(after))
    print(f"- {change[:1].upper() + change[1:]}: "
          f"${before:.2f} then, ${after:.2f} now{mark(*(r for pair in used for r in pair))}")
    print(f"- Covers {len(used)} of {len(groups)} items.")


def matching_names(latest, member, names):
    """Pairs stores that print the same name and size. Skips a pair when the person gave them different names,
    because two stores can print one short name for different products."""
    alike = {}
    for node, group in member.items():
        # A short name with no printed size matches only when the person gave it the same full name at both stores.
        known = names.get(node[:2])
        if latest[group]["_size"] and (node[2] or known):
            name = node[1:] if node[2] else (node[1], key(known["plain_name"]))
            alike.setdefault((name, base_size(latest[group])), []).append(group)
    for found in alike.values():
        known = {g: key(names[item_key(latest[g])]["plain_name"]) for g in found if item_key(latest[g]) in names}
        if len(set(known.values())) > 1:
            found = sorted(known, key=known.get)
            yield from ((a, b) for a, b in zip(found, found[1:]) if known[a] == known[b])
        else:
            yield from zip(found, found[1:])


def show_stores(latest, member, links, names, first_shown, only=None):
    print("\nCHEAPER STORES (same item, different chains)")
    pairs = [(member[a], member[b]) for a, b in same_pairs(links) if a in member and b in member and a[0] != b[0]]
    pairs += matching_names(latest, member, names)
    joined = cluster(latest, pairs)
    results = []
    for groups in gather(latest, joined.get).values():
        rows = [latest[group] for group in groups]
        by_store = {key(r["store"]): r for r in rows}
        if len(by_store) < 2 or (only and only not in groups):
            continue
        sized = [r for r in rows if r["_size"]]
        kinds = Counter(map(dimension, sized))
        usable = [r for r in sized if dimension(r) == kinds.most_common(1)[0][0]]
        # Each store's newest price counts. The cheapest wins only when two are from the same day.
        newest = {}
        for row in sorted(sorted(usable, key=price_order), key=lambda r: r["_date"], reverse=True):
            newest.setdefault(key(row["store"]), row)
        results.append(list(newest.values()) if len(newest) > 1 else list(by_store.values())[:2])
    show_results([("", rows) for rows in results], names, first_shown, only, stores=True)


def show_swaps(latest, member, links, names, first_shown, only=None):
    print("\nSWAPS (links you confirmed)")
    swaps = {}
    for link in links:
        a, b = link_ends(link)
        if link["kind"] != "same" and a in member and b in member and member[a] != member[b]:
            if not only or only in (member[a], member[b]):
                swaps[frozenset((member[a], member[b]))] = link["kind"]
    prefix = {"size": "size swap: ", "similar": "similar item: "}
    show_results([(prefix[kind], [latest[p] for p in pair]) for pair, kind in swaps.items()], names, first_shown, only)


def price_order(row):
    return unit_price(row) or 0, row["store"], row["item"]


def saving(rows):
    """How much less the cheapest row costs per unit than the dearest, or None when they can't be compared."""
    if None in map(dimension, rows) or len(set(map(dimension, rows))) > 1:
        return None
    low, high = unit_price(rows[0]), unit_price(rows[-1])
    return (high - low) / high if high else Decimal(0)


def show_results(results, names, first_shown, only=None, stores=False):
    """Prints the cheapest and the dearest of each set, biggest saving first. For one item, it prints up to 25
    stores."""
    if not results:
        print("- None yet.")
        return
    results = [(prefix, sorted(rows, key=price_order)) for prefix, rows in results]
    results.sort(key=lambda r: -1 if saving(r[1]) is None else saving(r[1]), reverse=True)
    for prefix, rows in page(results, first_shown):
        low, high, gap = rows[0], rows[-1], saving(rows)
        if gap is None:
            why = ("a size is missing" if None in (dimension(low), dimension(high))
                   else "one is sold by weight, volume, or count and the other isn't")
            print(f"- {prefix}{label(low, names)} and {label(high, names)}: can't compare, {why}")
            continue
        text = f"{percent(gap)} cheaper per unit" if gap else "same unit price"
        if stores and gap:
            text = f"{shorten(low['store'])} is {text}" + (f" than {shorten(high['store'])}" if len(rows) > 2 else "")
        print(f"- {prefix}{label(low, names)}: {text}{mark(low, high)}")
        shown = [*rows[:-1][:SHOW_CHANGES - 1], high] if only else [low, high]
        for row in shown:
            paid = f", {show_unit(row, True)} paid" if unit_price(row, True) != unit_price(row) else ""
            print(f"    {label(row, names)}: {show_unit(row)} regular{paid}, "
                  f"{row['_date']} at {where(row)}{mark(row)}")
        if len(rows) > len(shown):
            print(f"    Stores in between: {len(rows) - len(shown)}.")
    show_more(len(results), first_shown)


# ---------- command line ----------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(PROBLEM, "The command isn't right. Check SKILL.md for the format.\n")


def folder(text):
    if not text.strip():
        raise argparse.ArgumentTypeError("empty")
    return Path(os.path.abspath(os.path.expanduser(text)))


def position(text):
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError("not a number from the list")
    return int(text)


def add_from(parser, text):
    parser.add_argument("--from", dest="first", type=position, default=1, help=text)


def build_parser():
    parser = Parser(description="Grocery receipt price log")
    parser.add_argument("--data-dir", type=folder, required=True, help="the folder that holds the price log")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    p = sub.add_parser("parse-wfm", help="show what a Whole Foods PDF says, save nothing")
    p.add_argument("pdf")
    add_from(p, "the item number to start the list at")
    p.set_defaults(run=cmd_parse)
    p = sub.add_parser("add", help="check a receipt and save it")
    p.add_argument("receipt")
    p.add_argument("--confirmed", action="store_true")
    p.add_argument("--new-store", action="store_true")
    p.add_argument("--code", type=position, help="the number that came with the question")
    add_from(p, "the item number to start the list at")
    either = p.add_mutually_exclusive_group()
    either.add_argument("--replace", action="store_true")
    either.add_argument("--separate", action="store_true")
    p.set_defaults(run=cmd_add)
    p = sub.add_parser("items", help="list logged items with numbers")
    add_from(p, "the item number to start at")
    p.set_defaults(run=cmd_items)
    p = sub.add_parser("link", help="save a confirmed match")
    p.add_argument("a", type=int)
    p.add_argument("b", type=int)
    p.add_argument("--as", dest="kind", required=True, choices=LINK_KINDS)
    p.set_defaults(run=cmd_link)
    p = sub.add_parser("name", help="save what a short name means")
    p.add_argument("number", type=int)
    p.add_argument("answer")
    p.set_defaults(run=cmd_name)
    p = sub.add_parser("report", help="show price changes, cheaper stores, and swaps")
    part = p.add_mutually_exclusive_group()
    part.add_argument("--item", type=position, help="show one item, by its number in the items list")
    add_from(part, "the entry to start each list at")
    p.set_defaults(run=cmd_report)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    args.saved = False
    try:
        code = args.run(args, args.data_dir)
        sys.stdout.flush()
        return code
    except Problem as problem:
        print(f"Nothing saved. {problem}")
        return PROBLEM
    except BrokenPipeError:
        # Whoever read the output stopped early. Send the rest nowhere, or Python exits with a code of its own.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return OK if args.saved else PROBLEM
    except OSError as error:
        if args.saved:  # The files are written. Only the message after the save failed.
            return OK
        print(f"Nothing saved. The computer couldn't read or write a file: {error.strerror or 'unknown reason'}.")
        return PROBLEM


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Grocery receipt price log. Checks receipts, saves prices, reports changes.

Exit codes: 0 done, 1 problem (nothing saved), 2 needs an answer from the person.
Standard library only. Works on Python 3.9 and later.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

OK, PROBLEM, ASK = 0, 1, 2
CENT = Decimal("0.01")
MAX_ITEMS, MAX_TEXT, MAX_BYTES = 300, 300, 1_000_000
MAX_PDF_BYTES = 20_000_000
MIN_BASKET_DAYS = 28
WFM = "Whole Foods Market"
STORE_ALIASES = {
    "whole foods": WFM, "whole foods market": WFM, "whole foods mkt": WFM, "wfm": WFM,
}

LOG_COLS = ["store", "branch", "date", "item", "size", "unit", "quantity", "source", "flags",
            "regular_price", "paid_amount", "regular_unit_price", "paid_unit_price"]
LINK_COLS = ["store_a", "item_a", "size_a", "unit_a", "store_b", "item_b", "size_b", "unit_b", "kind"]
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
    r"(?<![\d./])(\d+(?:\.\d+)?)[\s-]*(fl\.?\s*oz|fz|ounces?|oz|pounds?|lbs?|kg|g|count|ct|pack|pk|"
    r"gallon|gal|quart|qt|pint|pt|ml|liters?|l)\b", re.I)
MULTIPACK_RE = re.compile(r"\d\s*[x\u00d7]\s*\d", re.I)

EMAIL_RE = re.compile(r"\S+@\S+\.\S+")
CARD_RE = re.compile(r"(?:[*\u2022#]+\s?|\b[x]{2,}[\s-]?|\bending\s+(?:in\s+)?)\d{4}\b", re.I)
LONG_NUMBER_RE = re.compile(r"\d(?:[\s-]*\d){8,}")
STREET_RE = re.compile(
    r"\b\d{1,5}\s+(?:[\w.']+\s+){1,4}(?:street|st|avenue|ave|boulevard|blvd|road|rd|lane|highway|hwy|"
    r"parkway|pkwy|cir|circle|drive)\.?\s*(?:$|,|#|\d)", re.I)
BRANCH_STREET_RE = re.compile(r"^\s*\d{1,5}\s+[A-Za-z]")


class Problem(Exception):
    """Stops the command. The message never holds receipt text."""


# ---------- values ----------

def clean(text):
    text = unicodedata.normalize("NFKC", text)
    text = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in text)
    return re.sub(r" +", " ", text).strip()


def key(text):
    return clean(text).casefold()


def check_text(value, where, branch=False, required=True):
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
    if STREET_RE.search(value) or (branch and BRANCH_STREET_RE.search(value)):
        raise Problem(f"{where} looks like it holds a street address.")
    return value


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
    if value >= 1_000_000 or value != round(value, places):
        raise Problem(f"{where} is too big or has more than {places} decimal places.")
    return value


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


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
    found = {k: v for k, v in found.items() if v[0] > 0}
    if len(found) > 1 or (found and MULTIPACK_RE.search(name)):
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
        "branch": check_text(raw.get("branch"), "The branch", branch=True, required=False),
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
    name = check_text(raw.get("name"), f"{where} name")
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


def line_problems(receipt):
    out = []
    for n, item in enumerate(receipt["items"], 1):
        expected = money(item["quantity"] * item["regular_price"]) - item["promotion"]
        if expected != item["paid"]:
            out.append(f"Item {n}: quantity times price minus promotion is ${expected:.2f}, "
                       f"but the receipt says ${item['paid']:.2f}.")
    return out


def total_problems(receipt):
    items = receipt["items"]
    regular = sum((money(i["quantity"] * i["regular_price"]) for i in items), Decimal(0))
    promotions = sum((i["promotion"] for i in items), Decimal(0))
    paid = sum((i["paid"] for i in items), Decimal(0))
    checks = [
        ("Subtotal", paid if receipt["subtotal_basis"] == "after_promotions" else regular, receipt["subtotal"]),
        ("Item savings", promotions, receipt["item_savings"]),
        ("Total", paid - receipt["order_discount"] + receipt["tax"] + receipt["fees"], receipt["total"]),
    ]
    return [f"{label}: the items add up to ${mine:.2f}, but the receipt says ${printed:.2f} "
            f"(off by ${abs(mine - printed):.2f})."
            for label, mine, printed in checks if printed is not None and mine != printed]


# ---------- Whole Foods PDFs ----------

def pdf_to_text(path):
    if path.stat().st_size > MAX_PDF_BYTES:
        raise Problem("The PDF is over 20 MB, so the script won't read it.")
    tool = shutil.which("pdftotext") or "/opt/homebrew/bin/pdftotext"
    try:
        done = subprocess.run([tool, "-layout", str(path), "-"], capture_output=True, timeout=60)
    except FileNotFoundError:
        raise Problem("This computer doesn't have pdftotext, so the script can't read the PDF. Share screenshots "
                      "of the order instead. Or install Poppler, a free tool that includes pdftotext.") from None
    except subprocess.TimeoutExpired:
        raise Problem("Reading the PDF took too long.") from None
    if done.returncode != 0:
        raise Problem("The PDF couldn't be read. It may be damaged or not a real PDF.")
    return done.stdout.decode("utf-8", "replace")


NOISE_RE = re.compile(r"^(https?://.*|Order Details\s+\d+/\d+/\d+.*|Page \d+ of \d+|Tare Weight:.*)$")
END_RE = re.compile(r"^(Collapse|View all items|Need help with this order\?|Purchase Summary)")
PRICE_LINE_RE = re.compile(r"^(.+?)\s+\$([\d,]+\.\d{2})$")
QTY_RE = re.compile(r"^Qty:\s*(\d+(?:\.\d+)?)\s*(lb|oz|kg|g)?\s*@\s*\$([\d,]+\.\d{2})\s*(each|/\s*(?:lb|oz|kg|g))$", re.I)
PROMO_RE = re.compile(r"^\$([\d,]+\.\d{2}) promotions? applied$", re.I)


def amount(text):
    return Decimal(text.replace(",", ""))


def parse_wfm_text(text):
    """Turns pdftotext output into a raw receipt. Copies only the fields it needs."""
    lines = [line.strip() for line in text.replace("\f", "\n").splitlines()]
    lines = [line for line in lines if line]
    if "Items in your order" not in lines or not any("Whole Foods Market" in line for line in lines):
        raise Problem("This doesn't look like a Whole Foods order page.")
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
                pass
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
        elif item and "quantity" not in item:
            item["name"] += " " + line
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
    path = Path(os.path.abspath(text))
    if path.suffix.lower() not in suffixes:
        raise Problem(f"The file must end in {' or '.join(suffixes)}.")
    if not path.is_file():
        raise Problem("That file doesn't exist.")
    return path


def load_json(path):
    def reject(_):
        raise Problem("The file has a number that isn't a normal number.")
    if path.stat().st_size > MAX_BYTES:
        raise Problem("The JSON file is too big.")
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal, parse_constant=reject)
    except (ValueError, InvalidOperation, RecursionError):
        raise Problem("The file isn't valid JSON.") from None


def load_receipt(text):
    path = input_path(text, (".pdf", ".json"))
    if path.suffix.lower() == ".pdf":
        return check_receipt(parse_wfm_text(pdf_to_text(path))), "wfm-pdf", path
    return check_receipt(load_json(path)), "read-by-claude", path


def to_cell(value):
    value = clean(str(value))
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def from_cell(value):
    value = value or ""
    return value[1:] if re.match(r"^'[=+\-@]", value) else value


def read_rows(path, columns):
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != columns:
            raise Problem(f"{path.name} doesn't have the columns the script expects.")
        return [{c: from_cell(row[c]) for c in columns} for row in reader]


def write_rows(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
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


def remove_pending(path, data):
    """Deletes a JSON file only when it's a regular file directly inside the log folder's pending/."""
    if path.suffix.lower() != ".json" or path.is_symlink():
        return
    real = path.resolve()
    if real.is_file() and real.parent == (data / "pending").resolve():
        real.unlink()


def read_log(data):
    rows = read_rows(data / "price-log.csv", LOG_COLS)
    for n, row in enumerate(rows, 2):
        try:
            row["_date"] = dt.date.fromisoformat(row["date"])
            row["_qty"] = Decimal(row["quantity"])
            row["_regular"], row["_paid"] = Decimal(row["regular_price"]), Decimal(row["paid_amount"])
            row["_size"] = Decimal(row["size"]) if row["size"] else None
            if row["unit"] and row["unit"] not in UNITS:
                raise ValueError
        except (ValueError, InvalidOperation):
            raise Problem(f"Row {n} of price-log.csv has a value the script can't read.") from None
    return rows


# ---------- add ----------

def paid_each(paid, quantity, regular):
    """Price paid for one unit. Uses the shelf price when nothing came off, so rounding never looks like a change."""
    return regular if paid == money(quantity * regular) else paid / quantity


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
            "paid_unit_price": f"{paid_each(item['paid'], item['quantity'], item['regular_price']) / size:.4f}" if size else "",
        })
    return rows


def match_key(row):
    return key(row["item"]), Decimal(row["quantity"]), Decimal(row["paid_amount"])


def show_size(row):
    if not row["size"]:
        return "size missing"
    return f"sold by the {row['unit']}" if row["size"] == "1" and row["unit"] in ("lb", "kg") else f"{row['size']} {row['unit']}"


def show_rows(rows):
    for row in rows:
        size = show_size(row)
        print(f"  - {row['item']} | {size} | quantity {row['quantity']} | "
              f"regular ${row['regular_price']} | paid ${row['paid_amount']}")


def cmd_add(args, data):
    receipt, source, path = load_receipt(args.receipt)
    bad = line_problems(receipt)
    totals = total_problems(receipt)
    if bad or (totals and receipt["complete"]):
        print("Nothing saved. The numbers don't match the receipt:")
        print("\n".join(f"  - {p}" for p in bad + totals))
        return PROBLEM

    log = read_log(data)
    rows = receipt_rows(receipt, source)
    same_day = [r for r in log if key(r["store"]) == key(receipt["store"]) and r["_date"] == receipt["date"]]
    if same_day and not args.separate and not args.replace:
        upgrade = receipt["complete"] and any("unverified" in r["flags"] for r in same_day)
        if not upgrade and not Counter(map(match_key, rows)) - Counter(map(match_key, same_day)):
            print("Nothing saved. Every item on this receipt is already in the log.")
            return OK

    asks = []
    if not receipt["complete"] and not args.confirmed:
        asks.append("This receipt is incomplete, so some items may be missing. Are these items right? "
                    "If yes, use --confirmed. They'll be marked unverified.")
        asks += [f"Warning: {p}" for p in totals]
    known = {}
    for row in log:
        known.setdefault(key(row["store"]), row["store"])
    if key(receipt["store"]) in known:
        for row in rows:
            row["store"] = known[key(receipt["store"])]
    elif receipt["store"] != WFM and not args.new_store:
        listed = ", ".join(sorted(known.values())) or "none yet"
        asks.append(f"{receipt['store']} is a new store. Stores in the log: {listed}. "
                    "If it's really new, use --new-store.")
    if same_day and not (args.replace or args.separate):
        asks.append(f"The log already has {len(same_day)} items from this store on this date. Same trip? "
                    "Use --replace. A different trip? Use --separate.")
    if asks:
        print("Nothing saved yet. Questions for the person:")
        print("\n".join(f"  ? {a}" for a in asks))
        print("On this receipt:")
        show_rows(rows)
        if same_day:
            print("Already in the log:")
            show_rows(same_day)
        return ASK

    if args.replace:
        dropped = {id(r) for r in same_day}
        log = [r for r in log if id(r) not in dropped]
    write_rows(data / "price-log.csv", LOG_COLS, log + rows)
    remove_pending(path, data)
    print(f"Saved {len(rows)} items from {rows[0]['store']} on {receipt['date']}.")
    print(f"Log folder: {data}")
    if args.replace:
        print(f"Replaced {len(same_day)} older rows.")
    if receipt["complete"]:
        print(f"Totals match: ${receipt['total']:.2f} paid.")
    show_rows(rows)
    answered = {(key(n["store"]), key(n["item"])) for n in read_rows(data / "item-names.csv", NAME_COLS) if n["size"]}
    for row in rows:
        if not row["size"] and (key(row["store"]), key(row["item"])) not in answered:
            why = "has more than one size" if "size_unclear" in row["flags"] else "has no size"
            print(f"  ? {row['item']} {why}. Ask the person for the total size, then use the name command.")
    return OK


def json_ready(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError


def cmd_parse(args, data):
    path = input_path(args.pdf, (".pdf",))
    raw = parse_wfm_text(pdf_to_text(path))
    receipt = check_receipt(raw)
    print(json.dumps(raw, indent=2, default=json_ready, ensure_ascii=False))
    bad = line_problems(receipt) + (total_problems(receipt) if receipt["complete"] else [])
    for problem in bad:
        print(problem, file=sys.stderr)
    return PROBLEM if bad else OK


# ---------- items, links, names ----------

def ident(store, item, size, unit):
    return key(store), key(item), str(size), unit


def row_ident(row):
    return ident(row["store"], row["item"], row["size"], row["unit"])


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
    names = load_names(data)
    for n, row in enumerate(items, 1):
        size = show_size(row)
        print(f"{n}. {label(row, names)} | {size} | {row['store']}")
    return OK


def cmd_link(args, data):
    items = list_items(read_log(data))
    a, b = pick(items, args.a), pick(items, args.b)
    if args.a == args.b:
        raise Problem("Pick two different items.")
    path = data / "item-links.csv"
    pair = {row_ident(a), row_ident(b)}
    links = [link for link in read_rows(path, LINK_COLS)
             if {ident(*(link[f"{c}_{s}"] for c in ("store", "item", "size", "unit"))) for s in "ab"} != pair]
    new = {"kind": args.kind}
    for side, row in (("a", a), ("b", b)):
        for column in ("store", "item", "size", "unit"):
            new[f"{column}_{side}"] = row[column]
    write_rows(path, LINK_COLS, links + [new])
    print(f"Linked as {args.kind}: {a['item']} ({a['store']}) and {b['item']} ({b['store']}).")
    return OK


def cmd_name(args, data):
    row = pick(list_items(read_log(data)), args.number)
    path = input_path(args.answer, (".json",))
    raw = load_json(path)
    if not isinstance(raw, dict) or set(raw) - {"name", "size", "unit"}:
        raise Problem("The answer file may hold only name, size, and unit.")
    name = check_text(raw.get("name"), "The name")
    size, unit = check_size(raw.get("size"), raw.get("unit"), "The answer")
    out = data / "item-names.csv"
    names = [n for n in read_rows(out, NAME_COLS)
             if (key(n["store"]), key(n["item"])) != (key(row["store"]), key(row["item"]))]
    names.append({"store": row["store"], "item": row["item"], "plain_name": name,
                  "size": plain(size), "unit": unit})
    write_rows(out, NAME_COLS, names)
    remove_pending(path, data)
    print(f"Saved the name for {row['item']} at {row['store']}: {name}.")
    return OK


def load_names(data):
    return {(key(n["store"]), key(n["item"])): n for n in read_rows(data / "item-names.csv", NAME_COLS)}


def label(row, names):
    known = names.get((key(row["store"]), key(row["item"])))
    if known and key(known["plain_name"]) != key(row["item"]):
        return f"{known['plain_name']} (printed: {row['item']})"
    return row["item"]


# ---------- report ----------

def row_paid(row):
    return paid_each(row["_paid"], row["_qty"], row["_regular"])


def unit_price(row, paid=False):
    """Price in the base unit (oz, fl oz, or ct), or None when there's no size."""
    if not row["_size"]:
        return None
    price = row_paid(row) if paid else row["_regular"]
    return price / (row["_size"] * UNITS[row["unit"]][1])


def dimension(row):
    return UNITS[row["unit"]][0] if row["_size"] else None


def show_unit(row, paid=False):
    value = unit_price(row, paid)
    if row["unit"] in ("lb", "kg") and row["_size"] == 1:
        return f"${value * UNITS[row['unit']][1]:.2f}/{row['unit']}"
    return f"{value * 100:.1f}\u00a2/{BASE[dimension(row)]}"


def percent(value):
    value = abs(value) * 100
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
    return f"{row['store']}, {row['branch']}" if row["branch"] else row["store"]


def build_groups(log, links):
    """Groups rows that are the same item at the same chain."""
    parent = {row_ident(r): row_ident(r) for r in log}

    def find(node):
        while parent[node] != node:
            node = parent[node]
        return node

    for a, b, kind in links:
        if kind == "same" and a in parent and b in parent and a[0] == b[0]:
            parent[find(a)] = find(b)
    groups = {}
    for row in log:
        groups.setdefault(find(row_ident(row)), []).append(row)
    member = {node: find(node) for node in parent}
    return groups, member


def compare_prices(first, last):
    """Returns (old, new, old paid, new paid) on a fair basis, or None."""
    if dimension(first) and dimension(first) == dimension(last):
        return (unit_price(first), unit_price(last), unit_price(first, True), unit_price(last, True))
    if row_ident(first) == row_ident(last):
        return (first["_regular"], last["_regular"],
                row_paid(first), row_paid(last))
    return None


def cmd_report(args, data):
    log = read_log(data)
    if not log:
        print(f"The log is empty. Add a receipt first. Log folder: {data}")
        return OK
    names = load_names(data)
    links = [(ident(*(l[f"{c}_a"] for c in ("store", "item", "size", "unit"))),
              ident(*(l[f"{c}_b"] for c in ("store", "item", "size", "unit"))), l["kind"])
             for l in read_rows(data / "item-links.csv", LINK_COLS)]
    groups, member = build_groups(log, links)
    # Sizes the person gave fill gaps only. Grouping above uses the printed values.
    for row in log:
        known = names.get((key(row["store"]), key(row["item"])))
        if row["_size"] is None and known and known["size"]:
            row["_size"], row["unit"] = Decimal(known["size"]), known["unit"]
    for rows in groups.values():
        rows.sort(key=lambda r: r["_date"])

    trips = {(key(r["store"]), r["_date"]) for r in log}
    print(f"GROCERY PRICE REPORT: {len(groups)} items, {len(trips)} shopping days, "
          f"{min(r['_date'] for r in log)} to {max(r['_date'] for r in log)}")
    print("Prices come from past receipts, not today's shelf.")

    print("\nPRICE CHANGES (same item, same store chain)")
    basket, shown = [], False
    for rows in groups.values():
        first, last = rows[0], rows[-1]
        prices = compare_prices(first, last)
        if first["_date"] == last["_date"] or not prices:
            continue
        shown = True
        old, new, old_paid, new_paid = prices
        print(f"- {label(last, names)}: regular price {change_text(old, new)}, "
              f"price paid {change_text(old_paid, new_paid)}{mark(first, last)}")
        for row in (first, last):
            unit = f", {show_unit(row)}" if row["_size"] else ", size missing"
            print(f"    {row['_date']} at {where(row)}: ${row['_regular']:.2f} regular{unit}, "
                  f"${row_paid(row):.2f} paid")
        if (last["_date"] - first["_date"]).days >= MIN_BASKET_DAYS and old > 0:
            cost = first["_qty"] * first["_regular"]
            basket.append((cost, cost * new / old, first, last))
    if not shown:
        print("- No item has been bought on two different days yet.")

    print(f"\nBASKET (repeat items at least {MIN_BASKET_DAYS} days apart, regular prices)")
    if basket:
        before, after = sum(b[0] for b in basket), sum(b[1] for b in basket)
        print(f"- {change_text(before, after)[:1].upper() + change_text(before, after)[1:]}: "
              f"${before:.2f} then, ${after:.2f} now{mark(*(r for b in basket for r in b[2:]))}")
        print(f"- Covers {len(basket)} of {len(groups)} items.")
    else:
        print("- Not enough history yet.")

    latest = {k: rows[-1] for k, rows in groups.items()}
    print("\nCHEAPER STORES (same item, different chains)")
    pairs = {}
    for a, b, kind in links:
        if kind == "same" and a in member and b in member and a[0] != b[0]:
            pairs[frozenset((member[a], member[b]))] = True
    by_name = {}
    for node in member:
        by_name.setdefault(node[1:], []).append(member[node])
    for found in by_name.values():
        for i, a in enumerate(found):
            for b in found[i + 1:]:
                if a[0] != b[0] and latest[a]["_size"]:
                    pairs[frozenset((a, b))] = True
    show_pairs(pairs, latest, names, lambda kind: "", stores=True)

    print("\nSWAPS (links you confirmed)")
    swaps = {frozenset((member[a], member[b])): kind for a, b, kind in links
             if kind != "same" and a in member and b in member and member[a] != member[b]}
    show_pairs(swaps, latest, names, lambda kind: "size swap: " if kind == "size" else "similar item: ")
    return OK


def show_pairs(pairs, latest, names, prefix, stores=False):
    if not pairs:
        print("- None yet.")
    for pair, kind in pairs.items():
        a, b = sorted((latest[p] for p in pair), key=lambda r: (unit_price(r) or 0, r["store"], r["item"]))
        head = f"- {prefix(kind)}"
        if dimension(a) is None or dimension(b) is None:
            print(f"{head}{label(a, names)} and {label(b, names)}: can't compare, a size is missing")
            continue
        if dimension(a) != dimension(b):
            print(f"{head}{label(a, names)} and {label(b, names)}: can't compare, "
                  "one is sold by weight, volume, or count and the other isn't")
            continue
        low, high = unit_price(a), unit_price(b)
        gap = "same unit price" if low == high else f"{percent((high - low) / high)} cheaper per unit"
        winner = f"{a['store']} is " if stores and low != high else ""
        print(f"{head}{label(a, names)}: {winner}{gap}{mark(a, b)}")
        for row in (a, b):
            paid = f", {show_unit(row, True)} paid" if unit_price(row, True) != unit_price(row) else ""
            print(f"    {label(row, names)}: {show_unit(row)} regular{paid}, "
                  f"{row['_date']} at {where(row)}")


# ---------- command line ----------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(PROBLEM, "The command isn't right. Check SKILL.md for the format.\n")


def folder(text):
    if not text.strip():
        raise argparse.ArgumentTypeError("empty")
    return Path(os.path.abspath(os.path.expanduser(text)))


def build_parser():
    parser = Parser(description="Grocery receipt price log")
    parser.add_argument("--data-dir", type=folder, required=True, help="the folder that holds the price log")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    p = sub.add_parser("parse-wfm", help="show what a Whole Foods PDF says, save nothing")
    p.add_argument("pdf")
    p.set_defaults(run=cmd_parse)
    p = sub.add_parser("add", help="check a receipt and save it")
    p.add_argument("receipt")
    p.add_argument("--confirmed", action="store_true")
    p.add_argument("--new-store", action="store_true")
    either = p.add_mutually_exclusive_group()
    either.add_argument("--replace", action="store_true")
    either.add_argument("--separate", action="store_true")
    p.set_defaults(run=cmd_add)
    p = sub.add_parser("items", help="list logged items with numbers")
    p.set_defaults(run=cmd_items)
    p = sub.add_parser("link", help="save a confirmed match")
    p.add_argument("a", type=int)
    p.add_argument("b", type=int)
    p.add_argument("--as", dest="kind", required=True, choices=["same", "size", "similar"])
    p.set_defaults(run=cmd_link)
    p = sub.add_parser("name", help="save what a short name means")
    p.add_argument("number", type=int)
    p.add_argument("answer")
    p.set_defaults(run=cmd_name)
    p = sub.add_parser("report", help="show price changes, cheaper stores, and swaps")
    p.set_defaults(run=cmd_report)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.run(args, args.data_dir)
    except Problem as problem:
        print(f"Nothing saved. {problem}")
        return PROBLEM


if __name__ == "__main__":
    sys.exit(main())

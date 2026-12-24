"""Run: python3 evals/grocery-price-tracker/test_receipt_prices.py. All receipts here are made up."""
import contextlib
import copy
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "grocery-price-tracker/scripts/receipt_prices.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPT.parent))
import receipt_prices as rp  # noqa: E402

FULL = (HERE / "fixtures/wfm_full.txt").read_text(encoding="utf-8")
OTHER = json.loads((HERE / "fixtures/other_store.json").read_text(encoding="utf-8"))
SECRETS = ["Testy", "McFixture", "111-2223334", "5556667", "9876", "63011099999", "FIXTURE AVE", "10001"]


def item(name, price, **more):
    qty = more.pop("quantity", 1)
    promo = more.pop("promotion", 0)
    paid = more.pop("paid", round(price * qty - promo, 2))
    return dict(name=name, quantity=qty, regular_price=price, promotion=promo, paid=paid, **more)


def receipt(date, *items, store="Whole Foods", **more):
    base = dict(store=store, branch=None, date=date, complete=True, items=list(items))
    base["subtotal"] = round(sum(i["quantity"] * i["regular_price"] for i in items), 2)
    base["total"] = round(sum(i["paid"] for i in items), 2)
    base.update(more)
    return base


def make_pdf(text):
    """A small real PDF that holds the text in a fixed-width font."""
    lines = [line.encode("ascii", "replace").decode().replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
             for line in text.splitlines()]
    stream = "BT /F1 6 Tf 8 TL 20 780 Td\n" + "\n".join(f"({line}) Tj T*" for line in lines) + "\nET"
    page = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
    parts = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>", page,
             f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
             "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    out, places = "%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{part}\nendobj\n"
    table = "".join(f"{place:010d} 00000 n \n" for place in places)
    return (f"{out}xref\n0 6\n0000000000 65535 f \n{table}trailer\n<< /Size 6 /Root 1 0 R >>\n"
            f"startxref\n{len(out)}\n%%EOF\n").encode("ascii")


def long_order(count):
    """The text of a made-up Whole Foods order with this many items, and no totals."""
    return ("Purchased at Whole Foods Market - Test Heights\nPurchased on Thursday, January 1, 2026\nItems in your order\n"
            + "".join(f"Moon Tea {n} oz  $4.00\nQty: 1 @ $4.00 each\n" for n in range(1, count + 1)))


# GitHub's checks install pdftotext. If it's missing there, these tests must fail, not skip.
RUN_PDFTOTEXT = bool(shutil.which("pdftotext") or os.environ.get("CI"))


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data"
        (self.data / "pending").mkdir(parents=True)
        self.count = 0

    def run_cmd(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = rp.main(["--data-dir", str(self.data), *map(str, argv)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue()

    def write(self, raw, folder=None):
        self.count += 1
        path = (folder or self.root) / f"r{self.count}.json"
        path.write_text(raw if isinstance(raw, str) else json.dumps(raw), encoding="utf-8")
        return path

    def add(self, raw, *flags):
        """With a yes flag, this asks first and then sends the code, as a chat does."""
        path = self.write(raw)
        code, out = self.run_cmd("add", "--", path)
        if not flags:
            return code, out
        found = re.search(r"--code (\d+)", out)
        self.assertTrue(found, f"The script asked nothing, so {flags} would never be sent. It said: {out}")
        return self.run_cmd("add", *flags, "--code", found[1], "--", path)

    def add_ok(self, raw, *flags):
        code, out = self.add(raw, *flags)
        self.assertEqual(code, rp.OK, out)
        return out

    def add_pdf(self, text, *flags):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(b"x")
        with mock.patch.object(rp, "pdf_to_text", return_value=text):
            return self.run_cmd("add", *flags, "--", pdf)

    def parse(self, text, *flags):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(b"x")
        with mock.patch.object(rp, "pdf_to_text", return_value=text):
            return self.run_cmd("parse-wfm", *flags, "--", pdf)

    def refused(self, raw, said, *flags):
        code, out = self.add(raw, *flags)
        self.assertEqual(code, rp.PROBLEM, out)
        self.assertIn(said, out)
        self.assertEqual(self.log_text(), "")

    def log(self):
        return rp.read_log(self.data)

    def log_text(self):
        path = self.data / "price-log.csv"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def number(self, text):
        for line in self.run_cmd("items")[1].splitlines():
            if text in line:
                return line.split(".")[0]
        raise AssertionError(f"{text} not listed")


class WholeFoodsPdf(Base):
    def test_reads_every_line_type(self):
        code, out = self.add_pdf(FULL)
        self.assertEqual(code, rp.OK, out)
        rows = self.log()
        self.assertEqual(len(rows), 5)
        relish, crackers, apples, chai, snack = rows
        self.assertTrue(relish["item"].endswith("Tomatoes from the Moon"))
        self.assertEqual((relish["regular_price"], relish["paid_amount"], relish["size"], relish["unit"]),
                         ("8.25", "6.75", "24", "oz"))
        self.assertEqual((relish["regular_unit_price"], relish["paid_unit_price"]), ("0.3438", "0.2812"))
        self.assertEqual({r["source"] for r in rows}, {"wfm-pdf"})
        self.assertEqual(crackers["quantity"], "2")
        self.assertEqual((apples["quantity"], apples["unit"], apples["regular_unit_price"]), ("1.5", "lb", "2.8000"))
        self.assertEqual((chai["size"], chai["unit"]), ("32", "fl oz"))
        self.assertEqual((snack["flags"], snack["regular_unit_price"]), ("size_missing", ""))
        self.assertEqual(rows[0]["branch"], "Test Heights")

    def test_bag_fee_is_never_an_item(self):
        self.assertEqual(self.add_pdf(FULL)[0], rp.OK)
        self.assertEqual(len(self.log()), 5)
        self.assertNotIn("bag fee", self.log_text().lower())
        self.assertEqual(self.add(receipt("2026-01-05", item("Bag Fee", 0.10)))[0], rp.PROBLEM)

    def test_wrong_subtotal_saves_nothing_and_says_by_how_much(self):
        code, out = self.add_pdf(FULL.replace("$29.80", "$30.80"))
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("Subtotal", out)
        self.assertIn("off by $1.00", out)
        self.assertEqual(self.log_text(), "")

    def test_wrong_grand_total_saves_nothing(self):
        for run in (lambda: self.add_pdf(FULL.replace("Grand Total                                                 $28.40",
                                                      "Grand Total                                                 $29.40")),
                    lambda: self.add(receipt("2026-01-01", item("Tea 8 oz", 4), total=5))):
            code, out = run()
            self.assertEqual(code, rp.PROBLEM)
            self.assertIn("Total: the items add up to", out)
            self.assertIn("off by $1.00", out)
            self.assertNotIn("Subtotal", out)
            self.assertEqual(self.log_text(), "")

    def test_missing_grand_total_needs_a_yes(self):
        code, out = self.add_pdf(FULL.replace("Grand Total", "Grand"))
        self.assertEqual(code, rp.ASK)
        self.assertIn("incomplete", out)
        self.assertEqual(self.log_text(), "")

    def test_two_promotions_add_up(self):
        text = FULL.replace("$1.50 promotions applied", "$1.00 promotion applied\n$0.50 promotion applied")
        self.assertEqual(self.add_pdf(text)[0], rp.OK)
        self.assertEqual(self.log()[0]["paid_amount"], "6.75")

    def test_page_header_inside_an_item_never_joins_its_name(self):
        header = "https://www.amazon.com/x?orderID=111-2223334-5556667   Page 1 of 2\nOrder Details   1/2/26\nDeliver to Testy\nGo New York 10001 All Hello, Testy McFixture Cart\nYour Account"
        self.assertEqual(self.add_pdf(FULL.replace("Tomatoes from the Moon", f"Tomatoes from the Moon\n{header}"))[0], rp.OK)
        self.assertTrue(self.log()[0]["item"].endswith("Tomatoes from the Moon"))

    def test_parse_shows_the_order_and_saves_nothing(self):
        for text, code, said in ((FULL, rp.OK, "The numbers match."),
                                 (FULL.replace("$29.80", "$30.80"), rp.PROBLEM, "off by $1.00")):
            got, out = self.parse(text)
            self.assertEqual(got, code)
            for part in (said, "Moonbeam Oat Crackers, 8 Ounce | 8 oz | quantity 2 | regular $4.00 | paid $8.00",
                         "2026-01-01", "total: 28.40", "Nothing saved"):
                self.assertIn(part, out)
            for secret in SECRETS:
                self.assertNotIn(secret, out)
        self.assertEqual(self.log_text(), "")

    def test_parse_says_what_is_missing(self):
        for text, code, said in ((FULL.replace("Grand Total", "Grand"), rp.OK, "Some totals are missing."),
                                 (FULL.replace("        Collapse", "        View all items"), rp.OK, "The item list is cut short."),
                                 (FULL.replace("$8.25 each", "$8.35 each"), rp.PROBLEM, "Item 1: quantity times price")):
            got, out = self.parse(text)
            self.assertEqual(got, code)
            self.assertIn(said, out)
            self.assertNotIn("The numbers match", out)

    def test_parse_cuts_a_long_list_of_problems(self):
        text = long_order(rp.SHOW_ASKS + 5).replace("@ $4.00", "@ $5.00")
        code, out = self.parse(text + "Purchase Summary\nItem Subtotal  $1.00\nGrand Total  $1.00\n")
        self.assertEqual(code, rp.PROBLEM)
        problems = out.split("\ntotal: 1.00\n")[1].splitlines()
        self.assertIn("Subtotal: ", problems[0])
        self.assertIn("and 7 more like these", problems[rp.SHOW_ASKS])

    def test_two_orders_in_one_pdf_save_nothing(self):
        for text in (FULL + "\n" + FULL, FULL + "\n" + FULL.split("Purchase Summary")[0]):
            code, out = self.add_pdf(text)
            self.assertEqual(code, rp.PROBLEM)
            self.assertIn("more than one order", out)
        self.assertEqual(self.log_text(), "")

    def test_hostile_text_stops_fast(self):
        for text, said in (("Hello, " * 30_000 + "$", "too long to be part of an order"),
                           ("Moon Tea  $4.00\n" + "x\n" * 300_000, "Item 1 name is longer")):
            code, out = self.add_pdf("Purchased at Whole Foods Market - Test Heights\nItems in your order\n" + text)
            self.assertEqual(code, rp.PROBLEM)
            self.assertIn(said, out)

    @unittest.skipUnless(RUN_PDFTOTEXT, "needs pdftotext")
    def test_real_pdf_through_real_pdftotext(self):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(make_pdf(FULL))
        code, out = self.run_cmd("add", "--", pdf)
        self.assertEqual(code, rp.OK, out)
        self.assertIn("Totals match: $28.40", out)
        self.assertEqual(len(self.log()), 5)

    def test_wrong_savings_saves_nothing(self):
        code, out = self.add_pdf(FULL.replace("-$1.50", "-$1.40"))
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("Item savings", out)
        self.assertEqual(self.log_text(), "")

    def test_added_twice_changes_nothing(self):
        self.add_pdf(FULL)
        before = self.log_text()
        code, out = self.add_pdf(FULL)
        self.assertEqual(code, rp.OK)
        self.assertIn("already in the log", out)
        self.assertEqual(self.log_text(), before)

    def test_collapsed_page_needs_a_yes(self):
        text = FULL.replace("        Collapse", "        View all items")
        self.assertEqual(self.add_pdf(text)[0], rp.ASK)
        self.assertEqual(self.log_text(), "")

    def test_no_personal_details_on_success_or_failure(self):
        for text, want in ((FULL.replace("$29.80", "$30.80"), rp.PROBLEM), (FULL, rp.OK)):
            code, out = self.add_pdf(text)
            self.assertEqual(code, want)
            for secret in SECRETS:
                self.assertNotIn(secret, out)
                self.assertNotIn(secret, self.log_text())
        self.assertEqual(len(self.log()), 5)

    def test_not_a_whole_foods_page(self):
        self.assertEqual(self.add_pdf("hello")[0], rp.PROBLEM)


class Sizes(unittest.TestCase):
    def test_forms(self):
        for name, want in {
            "Chai, 32 FZ": ("32", "fl oz"), "Milk 64 fl oz": ("64", "fl oz"), "Pasta, 12 OZ": ("12", "oz"),
            "Comet Mix, 32 Ounce": ("32", "oz"), "Moon Rocks, 2 Lb Bag": ("2", "lb"), "Eggs 12 Ct": ("12", "ct"),
            "Milk 1 gal": ("1", "gal"), "Milk 1 QT": ("1", "qt"), "Cream 1 pt": ("1", "pt"),
            "Rice 500g": ("500", "g"), "Rice 2 kg": ("2", "kg"), "Water 750 ml": ("750", "ml"),
            "Water 1.5 L": ("1.5", "l"),
        }.items():
            size, unit, flag = rp.read_size(name)
            self.assertEqual((rp.plain(size), unit, flag), (*want, ""), name)

    def test_every_unit_word(self):
        meaning = {"fz": "fl oz", "floz": "fl oz", "ounce": "oz", "ounces": "oz", "lbs": "lb", "pound": "lb", "pounds": "lb",
                   "count": "ct", "pk": "ct", "pack": "ct", "gallon": "gal", "quart": "qt", "pint": "pt", "liter": "l",
                   "liters": "l"}
        for word, unit in rp.UNIT_WORDS.items():
            with self.subTest(word):
                self.assertEqual(unit, meaning.get(word, word))
                self.assertEqual(rp.read_size(f"Moon 3 {word}"), (3, unit, ""))

    def test_an_item_code_is_not_a_size(self):
        for name, want in (("1234567 CT MOON NAPKINS", (None, "", "size_missing")), ("41234567 L", (None, "", "size_missing")),
                           ("1000000 G", (None, "", "size_missing")), ("1234567 CT MOON NAPKINS 200 CT", (200, "ct", "")),
                           ("999999 CT", (999999, "ct", ""))):
            self.assertEqual(rp.read_size(name), want, name)

    def test_missing_or_unclear(self):
        for name in ("ORG WHL MLK", "Moon Ground 80/20", "Milk 1/2 gal", "Milk \u00bd gal", "Cream \u00be qt",
                     "Moon Beef 1\u00bd lb", "Water 1,500 ml"):
            self.assertEqual(rp.read_size(rp.clean(name)), (None, "", "size_missing"), name)
        for name in ("Soda 12 ct, 12 oz", "Soda 6 x 12 oz", "Bar 20g protein 2.1 oz", "Moon Yogurt 15g protein",
                     "Soda 12 fl oz (Pack of 6)", "Soda, Pack of 6, 12 oz", "Soda 12 oz x 6", "Soda 12 oz 6 cans",
                     "Soda 12 oz, case of 24", "Soda 12 oz, box of 6", "Soda 12 oz, set of 6", "Soda 12 oz 6 bottles",
                     "Bar 20g sugar", "Bar 20g fiber", "Bar 20g carbs", "Bar 20g fat"):
            self.assertEqual(rp.read_size(rp.clean(name)), (None, "", "size_unclear"), name)

    def test_stored_identity_stays_the_same(self):
        # Saved links and names point at these values. A change here breaks them in people's logs.
        for name, want in {
            "Moon Tea,  8 OZ": ("wfm", "moon tea, 8 oz", "8", "oz"),
            "Chai 32 FZ": ("wfm", "chai 32 fz", "32", "fl oz"),
            "MILK \u00bd GAL": ("wfm", "milk 1/2 gal", "", ""),
            "Soda 12 oz, pack of 6": ("wfm", "soda 12 oz, pack of 6", "", ""),
            "Bar 20g protein": ("wfm", "bar 20g protein", "", ""),
        }.items():
            size, unit, _ = rp.read_size(rp.clean(name))
            self.assertEqual(rp.ident("WFM", name, rp.plain(size), unit), want)
        self.assertEqual(rp.store_name("WFM"), "Whole Foods Market")


class JsonDoor(Base):
    def test_other_store_with_tax_and_discount(self):
        self.assertEqual(self.add(OTHER)[0], rp.ASK)
        out = self.add_ok(OTHER, "--new-store")
        self.assertIn("Saved 3 items from Corner Test Mart", out)
        self.assertIn("Totals match: $11.00", out)
        self.assertEqual({r["store"] for r in self.log()}, {"Corner Test Mart"})
        self.assertEqual({r["source"] for r in self.log()}, {"read-by-claude"})
        self.assertIn("ORG WHL MLK has no size", out)

    def test_bad_values(self):
        # Every total here matches, so only the named problem can stop the receipt.
        good = receipt("2026-01-01", item("Tea 8 oz", 4))
        self.add_ok(good)
        (self.data / "price-log.csv").unlink()

        def change(**kw):
            return {**copy.deepcopy(good), **kw}

        def tea(price=4, **kw):
            raw = receipt("2026-01-01", item("Tea 8 oz", price))
            raw["items"][0].update(kw)
            return raw

        def odd(number):
            return json.dumps(tea(paid=1)).replace('"paid": 1', f'"paid": {number}')
        bad = {
            "unknown field": (change(address="x"), "The receipt has a field"),
            "unknown item field": (tea(note="x"), "Item 1 has a field"),
            "bad date": (change(date="2026-02-30"), "isn't a real date"),
            "missing date": (change(date=None), "The date is missing"),
            "odd date": (change(date="1/2/26"), "The date is missing or isn't YYYY-MM-DD"),
            "short date": (change(date="20260101"), "The date is missing or isn't YYYY-MM-DD"),
            "future": (change(date="2999-01-01"), "in the future or too old"),
            "too old": (change(date="1999-12-31"), "in the future or too old"),
            "negative": (receipt("2026-01-01", item("Tea 8 oz", -4), item("Jam 8 oz", 9)), "Item 1 regular price must be at least zero"),
            "zero quantity": (receipt("2026-01-01", item("Tea 8 oz", 4, quantity=0)), "quantity must be more than zero"),
            "three decimals": (receipt("2026-01-01", item("Tea 8 oz", 4.125, paid=4.125), subtotal=4.125, total=4.125),
                               "more than 2 decimal places"),
            "too big": (receipt("2026-01-01", item("Tea 8 oz", 1_000_000)), "is too big"),
            "too many": (receipt("2026-01-01", *good["items"] * 301), "more than 300 items"),
            "no totals": (change(total=None), "The total is missing"),
            "text price": (tea(paid="4"), "paid amount must be a number"),
            "true price": (tea(price=1, paid=True), "paid amount must be a number"),
            "long name": (tea(name="x" * 301), "longer than 300 characters"),
            "empty name": (tea(name=" "), "Item 1 name is empty"),
            "bad unit": (tea(size=1, unit="hogshead"), "a unit the script doesn't know"),
            "size only": (tea(size=1), "needs both a size and a unit"),
            "unit only": (tea(unit="oz"), "needs both a size and a unit"),
            "complete as text": (change(complete="false"), "complete must be true or false"),
            "unknown basis": (change(subtotal_basis="x"), "subtotal_basis must be"),
            "nan": (odd("NaN"), "isn't a normal number"), "infinity": (odd("Infinity"), "isn't a normal number"),
            "huge": (odd("1e999999"), "is too big"), "not json": ("{", "isn't valid JSON"),
            "list": ([], "must be one JSON object"),
            "no items": (change(items=[], subtotal=0, total=0), "The receipt has no items"),
        }
        for name, (raw, said) in bad.items():
            with self.subTest(name):
                self.refused(raw, said)
        for value in (rp.Decimal("NaN"), rp.Decimal("Infinity")):
            with self.assertRaisesRegex(rp.Problem, "must be a normal number"):
                rp.check_number(value, "It")

    def test_json_with_a_byte_order_mark(self):
        self.add_ok("\ufeff" + json.dumps(receipt("2026-01-01", item("Tea 8 oz", 4))))

    def test_an_item_code_never_locks_the_log(self):
        self.add_ok(receipt("2026-01-01", item("1234567 CT MOON NAPKINS", 4)))
        self.assertEqual(self.run_cmd("report")[0], rp.OK)
        self.add_ok(receipt("2026-01-02", item("Tea 8 oz", 4)))

    def test_personal_details_in_allowed_fields(self):
        for secret in ("VISA *9876", "xxxx9876", "ending in 9876", "63011099999999994120520260",
                       "me@example.com", "99 FIXTURE AVE", "111-2223334-5556667", "111 2223334 5556667",
                       "VISA 9876", "Card 9876", "VISA ...9876", "card ending: 9876", "Visa card ending in 9876",
                       "####9876", "(212) 555-0123", "212.555.0123", "555-0123", "Order 12345678", "Member # 12345678",
                       "99 Fixture Ave Apt 3", "99 Fixture Ave New York", "99 Fixture St Apt 4", "99 Fixture Ct",
                       "99 Fixture Ln", "99 Fixture Way", "99 Fixture Place", "99 Fixture Court", "99 Fixture Dr",
                       "99 W 42nd St", "99 Broadway", "99 Fixture Ave, Apt 4G", "99 Fixture Ave #4G",
                       "99 Fixture St, Apt 4L", "99 Fixture Ave Apt 4G", "99 L Street", "99 G St",
                       "MOON TEA 8 OZ 99 FIXTURE AVE", "99 FIXTURE AVE MOON TEA 8 OZ", "Tea 2 lb, 99 Fixture St",
                       "VISA x9876", "Visa Debit x9876", "Visa ending with 9876", "Visa Signature 9876",
                       "Debit x9876", "ending in x9876", "Visa World Elite 9876", "Card with 9876", "x9876",
                       "ends in 9876", "last 4 9876", "last four: 9876", "last 4 digits 9876", "Discover it x9876",
                       "\u2022\u2022\u2022\u2022 9876", "\u25cf\u25cf\u25cf\u25cf 9876", "Order ABC12345", "99 Fixture St 8 oz",
                       "99 FIXTURE ST 8 OZ MOON TEA", "99 Fixture St Moon Tea", "MOON TEA 99 FIXTURE ST NEW YORK",
                       "99 Fixture Dr Testville NY", "99 Fixture St (rear)", "99 PK AVE", "MOON TEA 8 OZ 99 ML KING BLVD",
                       "99 Pk Ave Moon Tea", "99 FIXTURE ROAD SALT LAKE CITY", "99A Fixture Ave", "123456 Fixture Rd",
                       "99 \u00c9clair Ave", "99 Fixture-Moon Ave", "99 Highway 9", "99 Avenue B", "99 Route 9", "99 St Louis Ave", "99 Dr Pepper Way",
                       "99 PACK CREEK RD", "99 Pack River Ave", "99 Pack House Rd", "MOON TEA 8 OZ 99 Pack Fixture Road",
                       "99 Pack Creek Rd Testville NY", "99 Pack Creek Road, Testville", "99 Pack Creek Road Apt 4",
                       "99 Pack Creek Road Testville 10001", "99 Pack 42nd St", "99 CT King Rd", "99 Gal Moon St",
                       "99 Quart Hill Rd", "99 Pint St", "99 Qt Moon Ave.", "99 St Louis Park Rd", "99 St Pierre Ave Testville",
                       "99 PK PL NEW YORK", "99 CT ST", "99 PACK PLACE TESTVILLE",
                       "99 PK ST TESTVILLE", "99 St Louis Park Rd Testville",
                       "99 St Louis Street Testville", "99 St Louis Park Street", "99 Dr Brown's Way", "99 Dr. Brown\u2019s Rd",
                       "99 Dr Browns Way", "99 Dr Praeger's Way", "99 Fixture St Pierre SD", "99 Fixture St Louis, MO 10001",
                       "PO Box 99", "P.O. Box 99",
                       "Location: 99 Fixture Plaza", "Store 99 Fixture Place", "Store 1042 Union Square",
                       *(f"{word} 9876" for word in ("Mastercard", "Amex", "American Express", "Discover", "credit", "MC",
                                                     "EBT", "acct", "account")),
                       *(f"{word} 12345678" for word in ("member", "membership", "loyalty", "rewards", "transaction", "trans",
                                                         "account", "acct", "receipt", "invoice", "reference", "ref", "phone")),
                       *(f"99 Fixture {word}" for word in (
                           "Street", "Avenue", "Av", "Boulevard", "Blvd", "Road", "Rd", "Lane", "Highway", "Hwy", "Parkway",
                           "Pkwy", "Drive", "Circle", "Cir", "Pl", "Plaza", "Plz", "Terrace", "Ter", "Square", "Sq", "Trail",
                           "Trl", "Loop", "Row", "Alley", "Pike", "Turnpike", "Tpke", "Expressway", "Expy",
                           "Str", "Walk", "Path"))):
            for field in ("name", "branch", "store"):
                raw = receipt("2026-01-01", item("Tea 8 oz", 4))
                target = raw["items"][0] if field == "name" else raw
                target[field] = secret
                with self.subTest(secret=secret, field=field):
                    code, out = self.add(raw)
                    self.assertEqual(code, rp.PROBLEM)
                    self.assertNotIn(secret, out)
        for branch in ("10 TEST CIR", "10 Testway", "Test Mart, 99 Fixture Dr New York", "Store 99 Fixture Ave",
                       "Store 1042, 99 Fixture Place", "#4 99 Fixture Square"):
            self.assertEqual(self.add(receipt("2026-01-01", item("Tea 8 oz", 4), branch=branch))[0], rp.PROBLEM)
        for fee in ("Bottle Deposit", "CRV", "deposit"):
            self.assertIn("is a fee", self.add(receipt("2026-01-01", item(fee, 0.05)))[1])

    def test_names_that_could_be_an_address_are_refused(self):
        """Known false alarms. The person picks another name, and the log never holds an address."""
        for name in ("1 pound Moon Avenue Coffee", "1 pt Moon Lane Cream", "6 ct Moon Lane", "3 Cheese Square Ravioli"):
            self.refused(receipt("2026-01-01", item(name, 4)), "street address")

    def test_every_state_after_a_city_that_is_also_a_brand(self):
        states = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
                  "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split()
        self.assertEqual(len(set(states)), 51)
        for state in states:
            for end in (state, f"{state} 10001", f"{state}.", f"{state.lower()}, 10001"):
                self.assertTrue(rp.has_street(f"99 Fixture St Pierre {end}", "item"), end)
            # CT is also short for Court.
            self.assertEqual(rp.has_street(f"2 Moon Dr Pepper {state} Moon", "item"), state == "CT", state)

    def test_known_addresses_that_get_through(self):
        """These look the same as a product. If a change starts to refuse one, check that no product name breaks."""
        for name in ("99 PACK ST TESTVILLE", "99 Pack Creek Road Testville", "99 Trail Mix Rd", "99 Fixture St Pierre",
                     "99 Fixture St Pierre South Dakota", "99 Fixture St Pierre S.D. 10001", "99 Fixture St Pierre Apt 4",
                     "99 Dr Brown's Hill Road Testville"):
            self.assertFalse(rp.has_street(name, "item"), name)
            self.assertTrue(rp.has_street(name, "branch"), name)

    def test_names_with_numbers_are_allowed(self):
        names = ["365 by Test Mart, Organic Comet Mix, 32 Ounce", "365 Organic St Moonbeam Ribs",
                 "Moon Ground 80/20", "2% Milk 64 fl oz", "7 Up 12 ct", "Dr Pepper 20 fl oz",
                 "Ice Cream 48 oz Rocky Road", "2 ct Rocky Road", "10 Moon Rocky Road, 1 pt", "2 Milky Way",
                 "BANANAS #4011", "OG 94011 BANANAS", "365 Mexican Style Street Corn", "365 Moon Eggs 12 Ct",
                 "12 Rice Krispie Square", "10 lb Moon Road Salt", "16 oz Moon Lane Butter",
                 "6 ct Moon Avenue Bagels", "12 ct Country Lane Eggs", "1 gallon Moon Lane Milk", "1 gal Moon Lane Milk",
                 "12 pack Moon Lane Rolls", "6 pk Moon Lane Ale", "24 ct Moon Broadway Buns", "1 qt Moon Lane Cream",
                 "750 ml Moon Lane Water", "365 Organic St Louis Ribs", "7 Up 12 ct Dr Pepper 6 ct", "2 Moon Dr Pepper", "2 Bros Pike Place Coffee",
                 "100 Calorie Moon Trail Mix", "Napkins 2 x 1000 ct",
                 "6 CT ST PIERRE BRIOCHE BUNS", "12 PACK DR. BROWN'S CREAM SODA", "12 PK DR BROWNS CREAM SODA",
                 "2021 Moon St Emilion Wine", "2 ct St Agur Cheese", "2 Moon St Agur Cheese", "6 PK ST PIERRE BUNS", "6 ct St Moonbeam Rolls", "6 pack Way Better Chips",
                 "6 pack Moon Road Ale", "1 pack Moon Buns 12 ct", "3 CT MOON RD PEPPERS",
                 "2 Moon Dr. Praeger's Burgers", "2 Moon Dr Bronner's Soap", "2 Moon Dr Brown\u2019s Soda",
                 "2 Liter Dr Pepper CA CRV", "2 Liter Dr Pepper NY Deposit", "2 Liter Dr Pepper or Cola",
                 "3 Racks St Louis in Sauce", "2 Moon St Louis's Ribs", "2019 Moon St Emilion La Fleur",
                 "2 Moon St Pierre's Buns", "2 Moon Dr Browns' Soda", "2 Moon Dr. Brown's in Cans"]
        self.add_ok(receipt("2026-01-01", *(item(n, 4) for n in names), branch="42nd Street"))
        self.assertEqual(len(self.log()), len(names))
        for n, branch in enumerate(("Store #1042", "Union Square", "Store No. 1042", "Town Plaza"), 2):
            self.add_ok(receipt(f"2026-01-{n:02}", item("Tea 8 oz", 4), branch=branch))

    def test_three_for_five_dollars(self):
        limes = item("Moon Limes 1 ct", 1.67, quantity=3, paid=5.00)
        self.add_ok(receipt("2026-01-01", limes, subtotal=5.00))
        self.assertEqual(self.add(receipt("2026-01-02", {**limes, "paid": 4.98}, subtotal=4.98))[0], rp.PROBLEM)
        for quantity in (1, 1.5, 2.5):
            off = item("Moon Limes 1 ct", 2.00, quantity=quantity, paid=2 * quantity - 0.01)
            self.assertEqual(self.add(receipt("2026-01-03", off, subtotal=2 * quantity - 0.01))[0], rp.PROBLEM)

    def test_subtotal_may_include_a_deposit(self):
        cola = item("Moon Cola 12 fl oz", 2.00)
        self.add_ok(receipt("2026-01-01", cola, subtotal=2.05, fees=0.05, total=2.05))
        self.add_ok(receipt("2026-01-02", cola, subtotal=2.00, fees=0.05, total=2.05))
        self.assertEqual(self.add(receipt("2026-01-03", cola, subtotal=2.10, fees=0.05, total=2.05))[0], rp.PROBLEM)
        # The deposit is in the subtotal and the bag fee isn't.
        self.add_ok(receipt("2026-01-04", cola, subtotal=2.05, fees=0.15, total=2.15))
        for subtotal, total in ((1.99, 2.15), (2.16, 2.15), (2.05, 2.10)):
            self.assertEqual(self.add(receipt("2026-01-05", cola, subtotal=subtotal, fees=0.15, total=total))[0], rp.PROBLEM)

    def test_subtotal_may_come_after_the_order_discount(self):
        steak = item("Moon Steak 8 oz", 30, quantity=2)
        self.add_ok(receipt("2026-01-01", steak, subtotal=55, order_discount=5, total=55))
        self.add_ok(receipt("2026-01-02", steak, subtotal=60, order_discount=5, total=55))
        for subtotal in (57, 54, 61):
            self.assertEqual(self.add(receipt("2026-01-03", steak, subtotal=subtotal, order_discount=5, total=55))[0], rp.PROBLEM)

    def test_an_incomplete_subtotal_that_is_off_gets_a_warning(self):
        tea = item("Tea 8 oz", 4), item("Jam 8 oz", 4)
        for subtotal, warned in ((10, True), (8, False), (13, False)):
            code, out = self.add(receipt("2026-01-01", *tea, subtotal=subtotal, fees=5, total=None, complete=False))
            self.assertEqual((code, "Warning: Subtotal" in out), (rp.ASK, warned), subtotal)

    def test_a_long_list_of_problems_starts_with_the_totals(self):
        bad = [item(f"Moon Tea {n} oz", 4, paid=3) for n in range(1, rp.SHOW_ASKS + 6)]
        code, out = self.add(receipt("2026-01-01", *bad, total=1))
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("Total: ", out.splitlines()[1])
        self.assertIn("and 6 more like these", out)
        self.assertEqual(len(out.splitlines()), rp.SHOW_ASKS + 2)

    def test_incomplete_always_needs_a_yes(self):
        tea = item("Tea 8 oz", 4)
        for raw in (receipt("2026-01-01", tea, complete=False),
                    receipt("2026-01-01", tea, complete=False, total=9),
                    receipt("2026-01-01", tea, complete=False, total=None, subtotal=None)):
            code, out = self.add(raw)
            self.assertEqual(code, rp.ASK)
            self.assertIn("Tea 8 oz", out)
            self.assertEqual("Warning: Total" in out and "off by $5.00" in out, raw["total"] == 9)
            self.assertEqual(self.log_text(), "")
            self.add_ok(raw, "--confirmed")
            self.assertEqual(self.log()[0]["flags"], "unverified")
            (self.data / "price-log.csv").unlink()

    def test_confirmed_never_skips_line_math(self):
        path = self.write(receipt("2026-01-01", item("Tea 8 oz", 4, paid=3), complete=False))
        code = rp.yes_code(rp.load_receipt(str(path))[0], [])
        got, out = self.run_cmd("add", "--confirmed", "--code", code, "--", path)
        self.assertEqual((got, self.log_text()), (rp.PROBLEM, ""))
        self.assertIn("but the receipt says $3.00", out)

    def test_store_names(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), store="Whole Foods"))
        self.add_ok(receipt("2026-01-02", item("Tea 8 oz", 4), store="whole foods market"))
        self.assertEqual({r["store"] for r in self.log()}, {"Whole Foods Market"})
        code, out = self.add(receipt("2026-01-03", item("Tea 8 oz", 4), store="Newish Mart"))
        self.assertEqual(code, rp.ASK)
        self.assertIn("Whole Foods Market", out)
        self.add_ok(receipt("2026-01-03", item("Tea 8 oz", 4), store="Newish Mart"), "--new-store")
        self.add_ok(receipt("2026-01-04", item("Tea 8 oz", 4), store="NEWISH MART"))
        self.assertEqual([r["store"] for r in self.log()][-2:], ["Newish Mart"] * 2)

    def test_new_store_question_cuts_a_long_list(self):
        for n in range(rp.SHOW_CHANGES + 2):
            self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), store=f"{chr(65 + n)} Mart " + "x" * 200), "--new-store")
        out = self.add(receipt("2026-01-01", item("Tea 8 oz", 4), store="Newish Mart"))[1]
        self.assertIn("and 2 more", out)
        self.assertEqual(out.count(" Mart x"), rp.SHOW_CHANGES)
        self.assertNotIn("x" * 100, out)


class SameDay(Base):
    tea, jam, rice = item("Tea 8 oz", 4), item("Jam 10 oz", 5), item("Rice 2 lb", 3)

    def test_full_after_partial_counts_once(self):
        self.add_ok(receipt("2026-01-01", self.tea, complete=False), "--confirmed")
        full = receipt("2026-01-01", self.tea, self.jam, branch="Test Heights")
        self.assertEqual(self.add(full)[0], rp.ASK)
        self.add_ok(full, "--replace")
        self.assertEqual([r["item"] for r in self.log()], ["Tea 8 oz", "Jam 10 oz"])
        self.assertEqual({r["flags"] for r in self.log()}, {""})

    def test_full_receipt_can_verify_the_same_items(self):
        self.add_ok(receipt("2026-01-01", self.tea, complete=False), "--confirmed")
        self.assertEqual(self.add(receipt("2026-01-01", self.tea))[0], rp.ASK)
        out = self.add_ok(receipt("2026-01-01", self.tea), "--replace")
        self.assertIn("Replaced 1 older rows.", out)
        self.assertEqual([r["flags"] for r in self.log()], [""])

    def test_the_same_incomplete_receipt_twice(self):
        raw = receipt("2026-01-01", self.tea, complete=False)
        self.add_ok(raw, "--confirmed")
        self.assertIn("already in the log", self.add_ok(raw))

    def test_an_identical_trip_counts_when_the_person_says_so(self):
        raw = receipt("2026-01-01", self.tea)
        self.add_ok(raw)
        self.add_ok(raw, "--separate")
        self.assertEqual(len(self.log()), 2)
        self.add_ok(raw, "--replace")
        self.assertEqual(len(self.log()), 1)
        self.assertEqual(self.run_cmd("add", "--replace", "--separate", "--", self.write(raw))[0], rp.PROBLEM)

    def test_repeated_lines_count(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        self.assertEqual(self.add(receipt("2026-01-01", self.tea, self.tea))[0], rp.ASK)
        self.assertEqual(self.add(receipt("2026-01-01", item("Tea 8 oz", 4, quantity=2)))[0], rp.ASK)

    def test_partial_after_full_adds_nothing(self):
        self.add_ok(receipt("2026-01-01", self.tea, self.jam))
        self.assertEqual(self.add(receipt("2026-01-01", self.tea, complete=False))[0], rp.OK)
        self.assertEqual(len(self.log()), 2)

    def test_a_corrected_receipt_can_drop_a_wrong_item(self):
        self.add_ok(receipt("2026-01-01", self.tea, self.jam))
        fixed = receipt("2026-01-01", self.tea)
        code, out = self.add(fixed)
        self.assertEqual(code, rp.ASK)
        self.assertIn("A corrected or fuller copy of the same trip? Use --replace", out)
        self.assertIn(f"--replace would delete them:\n  - {self.jam['name']}\n", out)
        self.add_ok(fixed, "--replace")
        self.assertEqual([r["item"] for r in self.log()], [self.tea["name"]])
        self.assertIn("already in the log", self.add_ok(fixed))

    def test_an_incomplete_corrected_receipt_can_drop_a_wrong_item(self):
        self.add_ok(receipt("2026-01-01", self.tea, self.jam, complete=False), "--confirmed")
        fixed = receipt("2026-01-01", self.tea, complete=False)
        code, out = self.add(fixed)
        self.assertEqual(code, rp.OK)
        self.assertIn("corrected copy that leaves out an item, use --replace with no code", out)
        path = self.write(fixed)
        code, out = self.run_cmd("add", "--confirmed", "--replace", "--", path)
        self.assertEqual((code, len(self.log())), (rp.ASK, 2))
        self.assertIn(f"--replace would delete them:\n  - {self.jam['name']}\n", out)
        yes = re.search(r"--code (\d+)", out)[1]
        self.assertEqual(self.run_cmd("add", "--confirmed", "--replace", "--code", yes, "--", path)[0], rp.OK)
        self.assertEqual([r["item"] for r in self.log()], [self.tea["name"]])
        self.assertNotIn("corrected copy", self.add_ok(fixed))

    def test_one_of_two_saved_trips_again_says_it_is_saved(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        path = self.write(receipt("2026-01-01", self.jam))
        yes = re.search(r"--code (\d+)", self.run_cmd("add", "--", path)[1])[1]
        again = ("add", "--separate", "--code", yes, "--", path)
        self.assertEqual(self.run_cmd(*again)[0], rp.OK)
        before = self.log_text()
        for command in (("add", "--", path), again):
            code, out = self.run_cmd(*command)
            self.assertEqual((code, self.log_text()), (rp.ASK, before))
            self.assertIn("The same receipt again? It's already saved, so change nothing.", out)
        for other in (self.rice, item("Jam 10 oz", 6)):
            self.assertNotIn("already saved", self.add(receipt("2026-01-01", other))[1])

    def test_replace_warns_about_two_trips_even_when_nothing_is_missing(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        self.add_ok(receipt("2026-01-01", self.tea), "--separate")
        out = self.add(receipt("2026-01-01", self.tea, item("Tea 8 oz", 5)))[1]
        self.assertNotIn("aren't on this receipt", out)
        self.assertIn("more than one trip, it deletes all of those trips", out)

    def test_replace_warns_about_a_second_trip_with_the_same_items(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        self.add_ok(receipt("2026-01-01", self.tea), "--separate")
        code, out = self.add(receipt("2026-01-01", item("Tea 8 oz", 5)))
        self.assertEqual(code, rp.ASK)
        self.assertIn("deletes 2 older rows from a trip with no branch, and 1 of them aren't on this receipt", out)
        self.assertIn("more than one trip, it deletes all of those trips", out)
        self.assertIn("--replace would delete them:\n  - Tea 8 oz\n", out)

    def test_a_separate_trip_never_lists_rows_to_delete(self):
        self.add_ok(receipt("2026-01-01", self.jam))
        raw = receipt("2026-01-01", self.tea, complete=False)
        self.assertIn("--replace would delete them", self.add(raw)[1])
        code, out = self.add(raw, "--separate")
        self.assertEqual(code, rp.ASK)
        self.assertIn("This receipt is incomplete", out)
        self.assertNotIn("--replace", out)

    def test_replace_across_the_only_two_branches_names_both(self):
        """A person can type a branch differently from the PDF, so this stays possible. The question names both."""
        self.add_ok(receipt("2026-01-01", self.tea, branch="Test Heights"))
        moved = receipt("2026-01-01", self.tea, branch="Mill Pond")
        said = "Those are from Test Heights, and this receipt says Mill Pond."
        self.assertIn(said, self.add(moved)[1])
        self.assertIn("Replaced 1 older rows", self.add_ok(moved, "--replace"))
        self.assertEqual([r["branch"] for r in self.log()], ["Mill Pond"])
        for branch in ("MILL POND", None):
            self.assertNotIn("Those are from", self.add(receipt("2026-01-01", self.rice, branch=branch))[1])

    def test_different_trip(self):
        self.add_ok(receipt("2026-01-01", self.tea, branch="Test Heights"))
        other = receipt("2026-01-01", self.rice, branch="Test Village")
        self.assertEqual(self.add(other)[0], rp.ASK)
        self.add_ok(other, "--separate")
        self.assertEqual(len(self.log()), 2)

    def test_a_changed_receipt_is_never_called_a_duplicate(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 5), branch="Test Heights"))
        sale = receipt("2026-01-01", item("Tea 8 oz", 6, promotion=1), branch="Test Heights")
        self.assertEqual(self.add(sale)[0], rp.ASK)
        self.assertEqual(self.add(receipt("2026-01-01", item("Tea 8 oz", 5), branch="Test Village"))[0], rp.ASK)
        self.assertIn("already in the log", self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 5))))

    def test_a_size_that_was_missing_is_a_changed_receipt(self):
        self.add_ok(receipt("2026-01-01", item("Tea", 4)))
        self.assertEqual(self.add(receipt("2026-01-01", item("Tea", 4, size=8, unit="oz")))[0], rp.ASK)

    def test_replace_is_quiet_when_the_answers_still_match(self):
        self.add_ok(receipt("2026-01-01", self.tea, self.jam, self.rice))
        self.run_cmd("link", 1, 2, "--as", "similar")
        self.run_cmd("name", 1, self.write({"name": "Moon Tea"}))
        out = self.add_ok(receipt("2026-01-01", self.tea, self.jam, item("Rice 2 lb", 4)), "--replace")
        self.assertNotIn("no longer matches", out)

    def test_replace_says_which_answers_are_lost(self):
        self.add_ok(receipt("2026-01-01", item("Moon Tea 8 oz", 4)))
        self.add_ok(receipt("2026-03-02", item("MN TAE 8 oz", 5)))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.run_cmd("name", 2, self.write({"name": "Moon Tea"}))
        out = self.add_ok(receipt("2026-03-02", item("MN TEA 8 oz", 5)), "--replace")
        self.assertIn("The saved link between Moon Tea 8 oz and MN TAE 8 oz no longer matches", out)
        self.assertIn("The saved name for MN TAE 8 oz no longer matches", out)

    def test_replace_keeps_the_other_branches(self):
        heights = receipt("2026-01-01", self.tea, branch="Test Heights")
        self.add_ok(heights)
        self.add_ok(receipt("2026-01-01", self.jam, branch="Mill Pond"), "--separate")
        fixed = receipt("2026-01-01", item("Rice 2 lb", 4), branch="mill pond")
        code, out = self.add(fixed)
        self.assertEqual(code, rp.ASK)
        self.assertIn("deletes 1 older rows from Mill Pond, and 1 of them aren't on this receipt", out)
        self.assertIn(f"--replace would delete them:\n  - {self.jam['name']}\n", out)
        self.assertIn("paid $4.00 | Test Heights", out)
        self.assertIn("Replaced 1 older rows", self.add_ok(fixed, "--replace"))
        self.assertEqual({(r["branch"], r["item"]) for r in self.log()},
                         {("Test Heights", self.tea["name"]), ("mill pond", "Rice 2 lb")})

    def test_replace_never_picks_between_branches(self):
        self.add_ok(receipt("2026-01-01", self.tea, branch="Test Heights"))
        self.add_ok(receipt("2026-01-01", self.tea, branch="Mill Pond"), "--separate")
        before = self.log_text()
        other = receipt("2026-01-01", self.jam, branch="Town Plaza")
        for raw in (other, {**other, "branch": None}):
            code, out = self.add(raw, "--replace")
            self.assertEqual((code, self.log_text()), (rp.ASK, before))
            self.assertIn("several branches", out)
        self.add_ok(other, "--separate")
        self.assertEqual(len(self.log()), 3)

    def test_replace_finds_the_trip_with_no_branch(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        self.add_ok(receipt("2026-01-01", self.tea, branch="Test Heights"), "--separate")
        self.add_ok(receipt("2026-01-01", self.jam, branch="Mill Pond"), "--replace")
        self.assertEqual({r["branch"] for r in self.log()}, {"Test Heights", "Mill Pond"})

    def test_a_replace_that_loses_nothing_says_so_by_leaving_it_out(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        out = self.add(receipt("2026-01-01", self.tea, self.jam))[1]
        self.assertIn("deletes 1 older rows from a trip with no branch.", out)
        self.assertNotIn("aren't on this receipt", out)
        self.assertNotIn("more than one trip", out)

    def test_replace_leaves_other_days_and_stores(self):
        self.add_ok(receipt("2026-01-01", self.tea))
        self.add_ok(receipt("2026-01-02", self.tea))
        self.add_ok(receipt("2026-01-01", self.tea, store="B Mart"), "--new-store")
        self.add_ok(receipt("2026-01-01", self.jam), "--replace")
        self.assertEqual(sorted((r["store"], r["date"], r["item"]) for r in self.log()), [
            ("B Mart", "2026-01-01", "Tea 8 oz"), ("Whole Foods Market", "2026-01-01", "Jam 10 oz"),
            ("Whole Foods Market", "2026-01-02", "Tea 8 oz")])


class Files(Base):
    def test_formula_text_is_harmless_in_all_three_files(self):
        for start in ("=", "+", "-", "@", "\t=", "\uff1d"):
            with self.subTest(start):
                name = f"{start}SUM(1) 8 oz"
                raw = receipt("2026-01-01", item(name, 4), item("Tea 8 oz", 4))
                self.add_ok(raw)
                self.assertEqual(self.log()[0]["item"], rp.clean(name))
                self.assertIn("already in the log", self.add_ok(raw))
                self.assertEqual(self.run_cmd("link", 1, 2, "--as", "similar")[0], rp.OK)
                self.assertEqual(self.run_cmd("name", 1, self.write({"name": name}))[0], rp.OK)
                for file in ("price-log.csv", "item-links.csv", "item-names.csv"):
                    with (self.data / file).open(newline="", encoding="utf-8") as handle:
                        for row in rp.csv.reader(handle):
                            for cell in row:
                                self.assertNotIn(cell[:1], ("=", "+", "-", "@", "\t"))
                    (self.data / file).unlink()

    def test_odd_characters_survive(self):
        self.add_ok(receipt("2026-01-01", item('Tea,\t"best"\nkind 8 oz', 4)))
        self.assertEqual(self.log()[0]["item"], 'Tea, "best" kind 8 oz')

    def test_crash_keeps_the_old_log(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        before = self.log_text()
        for target in ("receipt_prices.os.replace", "receipt_prices.os.fsync"):
            with mock.patch(target, side_effect=OSError(28, "disk full")):
                code, out = self.add(receipt("2026-01-02", item("Jam 8 oz", 4)))
            self.assertEqual(code, rp.PROBLEM)
            self.assertIn("Nothing saved. The computer couldn't read or write a file: disk full.", out)
            self.assertEqual(self.log_text(), before)
            self.assertEqual(list(self.data.glob(".*.tmp")), [])

    def test_damaged_files_stop_before_anything_is_saved(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        log = self.data / "price-log.csv"
        good = log.read_bytes()
        names, links = self.data / "item-names.csv", self.data / "item-links.csv"
        name_head = ",".join(rp.NAME_COLS).encode() + b"\n"
        cases = [(names, b"store,item,extra\n", "item-names.csv"), (links, b"a,b\n", "item-links.csv"),
                 (names, name_head + b"WFM,Tea,Tea,64oz,oz\n", "Row 2 of item-names.csv"),
                 (names, name_head + b"WFM,Tea\n", "Row 2 of item-names.csv"),
                 (links, ",".join(rp.LINK_COLS).encode() + b"\nWFM,Tea,8,oz,WFM,Jam,8,oz,bundle\n", "a kind of link"),
                 (log, good.replace(b"branch", b"place"), "price-log.csv"),
                 (log, good.replace(b"Tea", b"T\xe9a"), "price-log.csv isn't a UTF-8")]
        cases += [(log, good.replace(b",8,oz,1,", part), "Row 2 of price-log.csv")
                  for part in (b",8,oz,NaN,", b",8,oz,0,", b",8,,1,", b",x,oz,1,", b",0,oz,1,", b",NaN,oz,1,")]
        cases += [(log, good.replace(b",4.00,4.00,", part), "Row 2 of price-log.csv")
                  for part in (b",NaN,4.00,", b",4.00,NaN,", b",4.00,-1,", b",1000000,4.00,")]
        cases.append((log, good.replace(b"2026-01-01", b"1/1/2026"), "Another app may have changed it"))
        for path, body, said in cases:
            with self.subTest(said=said, body=body[-40:]):
                path.write_bytes(body)
                pending = self.write(receipt("2026-01-02", item("Jam 8 oz", 4)), self.data / "pending")
                code, out = self.run_cmd("add", pending)
                self.assertEqual(code, rp.PROBLEM)
                self.assertIn(said, out)
                self.assertNotIn("Saved", out)
                self.assertEqual(path.read_bytes(), body)
                self.assertEqual(log.read_bytes(), body if path == log else good)
                self.assertTrue(pending.exists())
                self.assertEqual(self.run_cmd("report")[0], rp.PROBLEM)
                path.unlink()
                log.write_bytes(good)

    def test_log_saved_by_a_spreadsheet_app_still_opens(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        log = self.data / "price-log.csv"
        log.write_bytes(b"\xef\xbb\xbf" + log.read_bytes())
        self.assertEqual(len(self.log()), 1)

    def test_log_folder_that_is_a_file(self):
        self.data = self.root / "file"
        for command in (("link", 1, 2, "--as", "same"), ("name", 1, self.write({"name": "Tea"}))):
            code, out = self.run_cmd(*command)
            self.assertEqual(code, rp.PROBLEM)
            self.assertIn("There's no price log in", out)
            self.assertFalse(self.data.exists())
        self.data.write_text("x")
        code, out = self.add(receipt("2026-01-01", item("Tea 8 oz", 4)))
        self.assertEqual(code, rp.PROBLEM)
        self.assertNotIn(str(self.root), out)

    def shell(self, *argv, **env):
        return subprocess.Popen([sys.executable, "-B", str(SCRIPT), "--data-dir", str(self.data), *map(str, argv)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, **env})

    def test_commands_at_the_same_moment_all_stick(self):
        paths = [self.write(receipt(f"2026-01-{n:02}", item(f"Tea {n} oz", 4))) for n in range(1, 9)]
        for run in [self.shell("add", "--", path) for path in paths]:
            out = run.communicate()[0]
            self.assertEqual(run.returncode, 0, out)
        self.assertEqual(len(self.log()), 8)
        answers = [self.write({"name": f"Moon Tea {n}"}) for n in range(1, 5)]
        runs = [self.shell("link", 1, n, "--as", "size") for n in range(2, 6)]
        for run in runs + [self.shell("name", n, path) for n, path in enumerate(answers, 1)]:
            out = run.communicate()[0]
            self.assertEqual(run.returncode, 0, out)
        self.assertEqual(len(rp.read_rows(self.data / "item-links.csv", rp.LINK_COLS)), 4)
        self.assertEqual(len(rp.load_names(self.data)), 4)
        self.assertEqual({p.name for p in self.data.iterdir()},
                         {"pending", "price-log.csv", "item-links.csv", "item-names.csv"})

    def test_a_busy_log_says_so(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Jam 8 oz", 4)))
        more = self.write(receipt("2026-01-02", item("Tea 8 oz", 4)))
        answer = self.write({"name": "Moon Tea"})
        with rp.locked(self.data), mock.patch.object(rp, "LOCK_SECONDS", 0):
            for command in (("add", more), ("link", 1, 2, "--as", "size"), ("name", 1, answer)):
                with self.subTest(command[0]):
                    code, out = self.run_cmd(*command)
                    self.assertEqual(code, rp.PROBLEM)
                    self.assertIn("Another command", out)

    def test_trouble_after_the_save_is_never_called_nothing_saved(self):
        pending = self.write(receipt("2026-01-01", item("Tea 8 oz", 4)), self.data / "pending")
        with mock.patch.object(Path, "unlink", side_effect=OSError(13, "no access")):
            code, out = self.run_cmd("add", pending)
        self.assertEqual((code, len(self.log())), (rp.OK, 1))
        self.assertIn("Delete it by hand", out)
        with mock.patch.object(rp, "show_rows", side_effect=OSError(5, "screen trouble")):
            code, out = self.add(receipt("2026-01-02", item("Tea 8 oz", 4), item("Jam 8 oz", 4)))
        self.assertEqual((code, len(self.log())), (rp.OK, 3))
        self.assertNotIn("Nothing saved", out)
        answer = self.write({"name": "Moon Tea"})
        for command in (("link", 1, 2, "--as", "size"), ("name", 1, answer)):
            with mock.patch.object(rp, "shorten", side_effect=OSError(5, "screen trouble")):
                self.assertEqual(self.run_cmd(*command), (rp.OK, ""))
        self.assertEqual((len(rp.load_links(self.data)), len(rp.load_names(self.data))), (1, 1))

    def test_a_reader_that_stops_early_changes_nothing(self):
        path = self.write(receipt("2026-01-01", item("Tea 8 oz", 4)))
        for argv, code in ((("add", "--", path), rp.OK), (("report",), rp.PROBLEM)):
            read, write = os.pipe()
            os.close(read)
            run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--data-dir", str(self.data), *map(str, argv)],
                                 stdout=write, stderr=subprocess.PIPE)
            os.close(write)
            self.assertEqual((run.returncode, run.stderr), (code, b""))
        self.assertEqual(len(self.log()), 1)

    def test_names_the_screen_cannot_show_still_save(self):
        run = self.shell("add", "--", self.write(receipt("2026-01-01", item("Tea \u2192 8 oz", 4))),
                         PYTHONIOENCODING="cp1252")
        self.assertIn("Tea \u2192 8 oz", run.communicate()[0].decode("utf-8"))
        self.assertEqual(run.returncode, 0)

    def test_delete_rule(self):
        pending = self.data / "pending"
        inside = self.write(receipt("2026-01-01", item("Tea 8 oz", 4)), pending)
        self.assertEqual(self.run_cmd("add", inside)[0], rp.OK)
        self.assertFalse(inside.exists())
        outside = self.write(receipt("2026-01-02", item("Tea 8 oz", 4)))
        self.assertEqual(self.run_cmd("add", outside)[0], rp.OK)
        self.assertTrue(outside.exists())
        dotted = self.write(receipt("2026-01-03", item("Tea 8 oz", 4)), self.data)
        self.assertEqual(self.run_cmd("add", f"{pending}/../{dotted.name}")[0], rp.OK)
        self.assertTrue(dotted.exists())
        pdf = pending / "order.pdf"
        pdf.write_bytes(b"x")
        with mock.patch.object(rp, "pdf_to_text", return_value=FULL.replace("January 1", "January 9")):
            self.assertEqual(self.run_cmd("add", "--", pdf)[0], rp.OK)
        self.assertTrue(pdf.exists())
        target = self.write(receipt("2026-01-04", item("Tea 8 oz", 4)))
        link = pending / "link.json"
        link.symlink_to(target)
        self.assertEqual(self.run_cmd("add", link)[0], rp.OK)
        self.assertTrue(target.exists())

    def test_question_keeps_the_pending_file(self):
        inside = self.write(receipt("2026-01-01", item("Tea 8 oz", 4), complete=False), self.data / "pending")
        self.assertEqual(self.run_cmd("add", inside)[0], rp.ASK)
        self.assertTrue(inside.exists())

    def test_a_yes_counts_only_for_the_receipt_it_was_about(self):
        path = self.data / "pending/receipt.json"
        path.write_text(json.dumps(receipt("2026-01-01", item("Tea 8 oz", 4), store="A Mart")))
        out = self.run_cmd("add", "--", path)[1]
        code = re.search(r"--code (\d+)", out)[1]
        mine = path.read_text()
        path.write_text(json.dumps(receipt("2026-01-01", item("Jam 8 oz", 4), store="B Mart")))
        for flags in (("--code", code), ()):
            got, out = self.run_cmd("add", "--new-store", *flags, "--", path)
            self.assertEqual((got, self.log_text()), (rp.ASK, ""))
            self.assertIn("B Mart is a new store", out)
            self.assertEqual("The code doesn't match" in out, bool(flags))
        self.assertTrue(path.exists())
        path.write_text(mine)
        self.assertEqual(self.run_cmd("add", "--new-store", "--code", code, "--", path)[0], rp.OK)
        self.assertFalse(path.exists())

    def test_a_wrong_code_never_saves_a_receipt_that_needs_no_question(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        before = self.log_text()
        for raw, said in ((receipt("2026-01-02", item("Jam 8 oz", 4)), rp.ASK),
                          (receipt("2026-01-01", item("Tea 8 oz", 4)), rp.OK)):
            path = self.write(raw, self.data / "pending")
            code, out = self.run_cmd("add", "--new-store", "--code", 1, "--", path)
            self.assertEqual((code, self.log_text()), (said, before))
            self.assertIn("The code doesn't match", out)
            self.assertEqual("already in the log" in out, said == rp.OK)
            self.assertTrue(path.exists())
        path = self.write(receipt("2026-01-02", item("Jam 8 oz", 4)))
        code = re.search(r"--code (\d+)", self.run_cmd("add", "--code", 1, "--", path)[1])[1]
        self.assertEqual(self.run_cmd("add", "--code", code, "--", path)[0], rp.OK)

    def test_every_yes_flag_needs_the_right_code(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        before = self.log_text()
        cases = {"--confirmed": receipt("2026-01-02", item("Jam 8 oz", 4), complete=False),
                 "--new-store": receipt("2026-01-02", item("Jam 8 oz", 4), store="B Mart"),
                 "--replace": receipt("2026-01-01", item("Jam 8 oz", 4)),
                 "--separate": receipt("2026-01-01", item("Jam 8 oz", 4))}
        for flag, raw in cases.items():
            for more in ((), ("--code", 1)):
                with self.subTest(flag=flag, more=more):
                    self.assertEqual(self.run_cmd("add", flag, *more, "--", self.write(raw))[0], rp.ASK)
                    self.assertEqual(self.log_text(), before)

    def test_a_yes_to_replace_counts_only_for_the_rows_it_was_about(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        path = self.write(receipt("2026-01-01", item("Tea 8 oz", 5)))
        code = re.search(r"--code (\d+)", self.run_cmd("add", "--", path)[1])[1]
        self.add_ok(receipt("2026-01-01", item("Jam 8 oz", 4)), "--separate")
        before = self.log_text()
        got, out = self.run_cmd("add", "--replace", "--code", code, "--", path)
        self.assertEqual((got, self.log_text()), (rp.ASK, before))
        self.assertIn("The code doesn't match", out)

    def test_a_file_that_arrives_during_the_save_stays(self):
        real = rp.write_rows

        def save(*args):
            real(*args)
            path.write_text("new")
        for command, raw in ((("add",), receipt("2026-01-01", item("Tea 8 oz", 4))), (("name", 1), {"name": "Moon Tea"})):
            path = self.write(raw, self.data / "pending")
            with self.subTest(command[0]), mock.patch.object(rp, "write_rows", save):
                code, out = self.run_cmd(*command, "--", path)
                self.assertEqual((code, path.read_text()), (rp.OK, "new"))
                self.assertIn("changed after the script read it", out)

    def test_wrong_file_type_or_missing(self):
        text = self.root / "a.txt"
        text.write_text("x")
        good = self.root / "good.txt"
        good.write_text(json.dumps(receipt("2026-01-01", item("Tea 8 oz", 4))))
        code, out = self.run_cmd("add", "--", good)
        self.assertEqual((code, self.log_text()), (rp.PROBLEM, ""))
        self.assertIn("must end in .pdf or .json", out)
        for path in (text, self.root / "gone.pdf", self.root):
            self.assertEqual(self.run_cmd("add", "--", path)[0], rp.PROBLEM)

    def test_text_file_named_pdf_saves_nothing(self):
        fake = self.root / "fake.pdf"
        fake.write_text("hello")
        with mock.patch("receipt_prices.subprocess.run", return_value=mock.Mock(returncode=1, stdout=b"")):
            code, out = self.run_cmd("add", "--", fake)
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("not a real PDF", out)
        self.assertEqual(self.log_text(), "")

    @unittest.skipUnless(RUN_PDFTOTEXT, "needs pdftotext")
    def test_real_pdftotext_refuses_a_text_file(self):
        fake = self.root / "fake.pdf"
        fake.write_text("hello")
        code, out = self.run_cmd("add", "--", fake)
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("not a real PDF", out)

    def test_pdftotext_trouble_is_a_plain_message(self):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(b"x")
        for trouble, said in ((PermissionError(13, "no"), "couldn't start pdftotext"),
                              (subprocess.TimeoutExpired("x", 60), "took too long")):
            with mock.patch("receipt_prices.subprocess.run", side_effect=trouble):
                code, out = self.run_cmd("add", "--", pdf)
            self.assertEqual(code, rp.PROBLEM)
            self.assertIn(said, out)
        huge = mock.Mock(returncode=0, stdout=b"x" * (rp.MAX_PDF_TEXT + 1))
        with mock.patch("receipt_prices.subprocess.run", return_value=huge):
            self.assertIn("too much text", self.run_cmd("add", "--", pdf)[1])

    def test_long_pdfs_are_cut_short(self):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(b"x")
        with mock.patch("receipt_prices.subprocess.run", return_value=mock.Mock(returncode=0, stdout=b"")) as run:
            rp.pdf_to_text(pdf)
        command = run.call_args[0][0]
        self.assertEqual(command[command.index("-l") + 1], "50")
        self.assertEqual(run.call_args[1]["timeout"], 60)
        with self.assertRaisesRegex(rp.Problem, "more than 300 items"):
            rp.parse_wfm_text(long_order(rp.MAX_ITEMS + 1))

    def test_big_files_are_refused(self):
        for name, limit in (("big.pdf", rp.MAX_PDF_BYTES), ("big.json", rp.MAX_BYTES)):
            path = self.root / name
            with path.open("wb") as handle:
                handle.truncate(limit + 1)
            with self.subTest(name), mock.patch("receipt_prices.subprocess.run") as run:
                code, out = self.run_cmd("add", "--", path)
                self.assertEqual(code, rp.PROBLEM)
                self.assertRegex(out, "over 20 MB|too big")
                run.assert_not_called()

    def test_no_pdftotext_offers_screenshots(self):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(b"x")
        with mock.patch("receipt_prices.subprocess.run", side_effect=FileNotFoundError):
            code, out = self.run_cmd("add", "--", pdf)
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("screenshots", out)
        self.assertNotIn("brew", out)
        self.assertEqual(self.log_text(), "")

    def test_log_folder_is_required(self):
        for argv in (["report"], ["--data-dir", "", "report"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                rp.main(argv)
            self.assertEqual(stop.exception.code, rp.PROBLEM)

    def test_log_folder_expands_home(self):
        path = self.write(receipt("2026-01-01", item("Tea 8 oz", 4)))
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rp.main(["--data-dir", "~/prices", "add", "--", str(path)]), rp.OK)
        self.assertTrue((self.root / "prices/price-log.csv").is_file())

    def test_receipt_path_expands_home(self):
        path = self.write(receipt("2026-01-01", item("Tea 8 oz", 4)))
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}):
            self.assertEqual(self.run_cmd("add", "--", f"~/{path.name}")[0], rp.OK)

    def test_prints_the_log_folder(self):
        for command in ("items", "report"):
            self.assertIn(str(self.data), self.run_cmd(command)[1])
        self.assertIn(str(self.data), self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4))))

    def test_real_shell_with_odd_file_names(self):
        for n, name in enumerate(("a b $(touch HACKED);touch HACKED2.json", "-dash.json", "`touch HACKED3`.json"), 1):
            (self.root / name).write_text(json.dumps(receipt(f"2026-01-0{n}", item("Tea 8 oz", 4))))
            line = (f"{shlex.quote(sys.executable)} -B {shlex.quote(str(SCRIPT))} "
                    f"--data-dir {shlex.quote(str(self.data))} add -- '{name}'")
            done = subprocess.run(["/bin/sh", "-c", line], cwd=self.root, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(self.log()), 3)
        self.assertEqual(list(self.root.glob("HACKED*")), [])

    def test_dash_pdf_reaches_pdftotext_as_a_full_path(self):
        (self.root / "-dash.pdf").write_bytes(b"x")
        old = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old)
        with mock.patch("receipt_prices.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=FULL.encode())
            self.assertEqual(self.run_cmd("add", "--", "-dash.pdf")[0], rp.OK)
        command = run.call_args[0][0]
        self.assertTrue(command[-2].startswith("/"))
        self.assertTrue(command[-2].endswith("/-dash.pdf"))
        self.assertNotIn("shell", run.call_args[1])


class Report(Base):
    def report(self):
        code, out = self.run_cmd("report")
        self.assertEqual(code, rp.OK, out)
        return out

    def section(self, name):
        return self.report().split(name)[1].split("\n\n")[0]

    def test_price_up_25_percent(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5), item("Jam 8 oz", 5)))
        changes = self.section("PRICE CHANGES")
        for text in ("regular price up 25%", "2026-01-01 at Whole Foods Market: $4.00 regular",
                     "2026-03-02 at Whole Foods Market: $5.00 regular"):
            self.assertIn(text, changes)
        basket = self.section("BASKET")
        self.assertIn("Up 25%", basket)
        self.assertIn("1 of 2 items", basket)

    def test_one_trip_gives_no_percentage(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), branch="Test Heights"))
        out = self.report()
        for text in ("1 items, 1 shopping days, 2026-01-01 to 2026-01-01", "Prices come from past receipts",
                     "No item has been bought on two different days yet", "Not enough history yet"):
            self.assertIn(text, out)
        self.assertNotIn("%", out)

    def test_an_unchanged_price_is_never_up_or_down(self):
        for size in (12, 14, 15, 24):
            for price in (3.49, 4.99, 5.00, 7.77):
                with self.subTest(size=size, price=price):
                    self.data = self.root / f"same{size}-{price}"
                    for date in ("2026-01-01", "2026-03-02"):
                        self.add_ok(receipt(date, item(f"Tea {size} oz", price)))
                    self.assertIn(f"No change: ${price:.2f} then, ${price:.2f} now", self.section("BASKET"))
                    self.assertIn("no price change: 1", self.section("PRICE CHANGES"))

    def test_the_same_size_in_other_units_is_not_a_change(self):
        for n, (old, new) in enumerate((("1 kg", "35.274 oz"), ("1 l", "33.814 fl oz"))):
            self.data = self.root / f"units{n}"
            self.add_ok(receipt("2026-01-01", item(f"Moon {old}", 5)))
            self.add_ok(receipt("2026-03-02", item(f"Sun {new}", 5)))
            self.run_cmd("link", 1, 2, "--as", "same")
            self.assertIn("no price change: 1", self.section("PRICE CHANGES"))
            self.assertIn("No change", self.section("BASKET"))

    def test_a_tiny_change_is_still_a_change(self):
        self.add_ok(receipt("2026-01-01", item("Moon Steak 8 oz", 40.00)))
        self.add_ok(receipt("2026-03-02", item("Moon Steak 8 oz", 40.01)))
        self.assertIn("regular price up less than 0.1%", self.section("PRICE CHANGES"))
        self.assertIn("Up less than 0.1%: $40.00 then, $40.01 now", self.section("BASKET"))

    def test_two_lines_for_one_item_are_not_a_price_change(self):
        full, free, coupon = item("Tea 8 oz", 5), item("Tea 8 oz", 5, promotion=5), item("Tea 8 oz", 5, promotion=1)
        for n, lines in enumerate(((full, free), (free, full), (coupon, full), (full, coupon))):
            with self.subTest(n):
                self.data = self.root / f"lines{n}"
                self.add_ok(receipt("2026-01-01", *lines))
                self.add_ok(receipt("2026-03-02", *lines[::-1]))
                self.assertIn("no price change: 1", self.section("PRICE CHANGES"))
                self.assertIn("No change: $10.00 then, $10.00 now", self.section("BASKET"))
        self.add_ok(receipt("2026-04-01", full, full))
        self.assertIn("regular price no change, price paid up 11%", self.section("PRICE CHANGES"))
        self.assertIn("$4.50 paid", self.section("PRICE CHANGES"))

    def test_two_trips_on_one_day_keep_their_warnings(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), branch="Test Heights", complete=False), "--confirmed")
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), branch="Test Village"), "--separate")
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5), branch="Test Village"))
        changes = self.section("PRICE CHANGES")
        for text in ("[unverified]", "2026-01-01 at Whole Foods Market: $4.00", "2026-03-02 at Whole Foods Market, Test Village"):
            self.assertIn(text, changes)
        self.assertNotIn("Unverified:", self.run_cmd("report", "--item", 1)[1])

    def test_a_basket_that_looks_the_same_says_no_change(self):
        self.add_ok(receipt("2026-01-01", item("Moon Salt 1 lb", 1)))
        self.add_ok(receipt("2026-03-02", item("Sun Salt 453 g", 1)))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.assertIn("No change: $1.00 then, $1.00 now", self.section("BASKET"))

    def test_two_regular_prices_on_one_day_use_the_cheapest(self):
        for date in ("2026-01-01", "2026-03-02"):
            lines = [item("Tea 8 oz", 5), item("Tea 8 oz", 4, promotion=1)]
            self.add_ok(receipt(date, *(lines if date < "2026-02" else lines[::-1])))
        self.assertIn("no price change: 1", self.section("PRICE CHANGES"))
        out = self.run_cmd("report", "--item", 1)[1]
        self.assertEqual(out.count("$4.00 regular, 50.0\u00a2/oz, $3.00 paid"), 2)

    def test_two_loose_lines_on_one_day(self):
        for date, weights in (("2026-01-01", (1.13, 0.87)), ("2026-03-02", (0.93, 1.81))):
            lines = [item("Moon Roast", 4.30, quantity=w, paid=round(4.30 * w + 1e-9, 2), size=1, unit="lb") for w in weights]
            total = round(sum(i["paid"] for i in lines), 2)
            self.add_ok(receipt(date, *lines, subtotal=total))
        self.assertIn("no price change: 1", self.section("PRICE CHANGES"))

    def test_older_receipt_added_later(self):
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5)))
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        changes = self.section("PRICE CHANGES")
        self.assertIn("regular price up 25%", changes)
        self.assertLess(changes.index("2026-01-01"), changes.index("2026-03-02"))

    def test_basket_counts_every_item_and_quantity(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4, quantity=2), item("Jam 8 oz", 10)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5), item("Jam 8 oz", 11, quantity=3)))
        # 2 x $4 + $10 = $18 then. 2 x $5 + $11 = $21 now.
        self.assertIn("Up 17%: $18.00 then, $21.00 now", self.section("BASKET"))
        self.assertIn("2 of 2 items", self.section("BASKET"))

    def test_free_before(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 0)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5)))
        self.assertIn("was free before", self.section("PRICE CHANGES"))

    def test_too_close_for_a_basket(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        self.add_ok(receipt("2026-01-28", item("Tea 8 oz", 5)))
        basket = self.section("BASKET")
        self.assertIn("Not enough history yet", basket)
        self.assertNotIn("%", basket)
        self.add_ok(receipt("2026-01-29", item("Tea 8 oz", 5)))
        self.assertIn("Up 25%", self.section("BASKET"))

    def test_sale_ending_is_not_a_price_increase(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4, promotion=1)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 4)))
        changes = self.section("PRICE CHANGES")
        for text in ("regular price no change, price paid up 33%", "$3.00 paid", "$4.00 paid"):
            self.assertIn(text, changes)

    def test_weight_bought_is_not_a_price_change(self):
        self.add_ok(receipt("2026-01-01", item("Moon Roast", 4.30, quantity=1.81, paid=7.78, size=1, unit="lb"), subtotal=7.78))
        self.add_ok(receipt("2026-03-02", item("Moon Roast", 4.30, quantity=0.93, paid=4.00, size=1, unit="lb"), subtotal=4.00))
        self.assertIn("Items with no price change: 1.", self.section("PRICE CHANGES"))
        code, out = self.run_cmd("report", "--item", 1)
        self.assertIn("regular price no change, price paid no change", out)
        self.assertIn("$4.30/lb", out)

    def test_rounding_on_a_sale_by_weight_is_not_a_change(self):
        for date, weight, paid, regular in (("2026-01-01", 1.81, 5.97, 7.78), ("2026-03-02", 0.93, 3.07, 4.00)):
            roast = item("Moon Roast", 4.30, quantity=weight, promotion=round(regular - paid, 2), paid=paid, size=1, unit="lb")
            self.add_ok(receipt(date, roast, subtotal=regular))
        self.assertIn("Items with no price change: 1.", self.section("PRICE CHANGES"))
        self.add_ok(receipt("2026-04-01", item("Moon Roast", 4.30, promotion=0.90, size=1, unit="lb")))
        self.assertIn("price paid up 3", self.section("PRICE CHANGES"))

    def test_two_rounded_amounts_on_one_line_are_not_a_change(self):
        for date, weight, regular, promotion in (("2026-01-01", 1.12, 10.23, 1.53), ("2026-03-02", 2.23, 20.36, 3.06)):
            roast = item("Moon Roast", 9.13, quantity=weight, promotion=promotion, paid=round(regular - promotion, 2),
                         size=1, unit="lb")
            self.add_ok(receipt(date, roast, subtotal=regular))
        self.assertIn("Items with no price change: 1.", self.section("PRICE CHANGES"))

    def test_a_real_change_by_weight_still_shows(self):
        for name, quantity, old, new, *flags in (
                ("Sale Roast", 2, (8.60, 2.00), (8.60, 1.94)),
                ("Plain Roast", 0.5, (2.15, 0), (2.16, 0), "--separate"),
                ("Half Roast", 2.5, (10.75, 2.50), (10.75, 2.43), "--separate")):
            for date, (before, off) in (("2026-01-01", old), ("2026-03-02", new)):
                price = 4.32 if before == 2.16 else 4.30
                roast = item(name, price, quantity=quantity, promotion=off, paid=round(before - off, 2), size=1, unit="lb")
                self.add_ok(receipt(date, roast, subtotal=before), *flags)
        changes = self.section("PRICE CHANGES")
        for text in ("Sale Roast: regular price no change, price paid up 0.9%", "Half Roast: regular price no change, price paid up 0.8%",
                     "Plain Roast: regular price up 0.5%, price paid up 0.5%"):
            self.assertIn(text, changes)

    def test_rounding_on_two_loose_lines_is_not_a_change(self):
        def day(date, weights):
            rows = []
            for n, weight in enumerate(weights):
                weight = rp.Decimal(weight)
                paid = rp.money(weight * rp.Decimal("4.30")) - rp.money(weight * rp.Decimal("1.07"))
                rows.append(rp.with_numbers({"store": "WFM", "branch": "", "date": date, "item": "Moon Roast", "size": "1",
                                             "unit": "lb", "quantity": str(weight), "flags": "", "regular_price": "4.30",
                                             "paid_amount": str(paid)}, "Row"))
            return rp.one_per_day(rows)[0]
        # A tiny last line must not raise the allowance for the whole day. It's two cents over 5.1 pounds.
        self.assertAlmostEqual(float(day("2026-01-01", ("5", "0.1"))["_room"]), 0.02 / 5.1, 2)
        self.assertLess(day("2026-01-01", ("5.05", "0.11"))["_room"], rp.Decimal("0.01"))
        weights = ("0.11", "0.37", "0.93", "1.81", "3.70")
        pairs = [(a, b) for a in weights for b in weights]
        for first in pairs:
            for last in pairs:
                old, new, old_paid, new_paid = rp.compare_prices(day("2026-01-01", first), day("2026-03-02", last))
                self.assertEqual((old, old_paid), (new, new_paid), (first, last))

    def test_a_multi_buy_sale_is_not_a_change(self):
        self.add_ok(receipt("2026-01-01", item("Moon Limes 1 ct", 2, quantity=3, promotion=1)))
        self.add_ok(receipt("2026-03-02", item("Moon Limes 1 ct", 2, promotion=0.33)))
        self.assertIn("no price change: 1", self.section("PRICE CHANGES"))
        self.add_ok(receipt("2026-04-01", item("Moon Limes 1 ct", 2, promotion=0.32)))
        self.assertIn("price paid up 0.8%", self.section("PRICE CHANGES"))
        # The same number of units leaves no rounding to allow for.
        for n, (units, old, new) in enumerate(((4, 2.00, 1.96), (3, 1.00, 0.99))):
            self.data = self.root / f"units{n}"
            self.add_ok(receipt("2026-01-01", item("Moon Limes 1 ct", 2, quantity=units, promotion=old)))
            self.add_ok(receipt("2026-03-02", item("Moon Limes 1 ct", 2, quantity=units, promotion=new)))
            self.assertIn("price paid up", self.section("PRICE CHANGES"))

    def test_one_cent_on_a_whole_item_is_a_change(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4, promotion=1)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 4, promotion=0.99)))
        self.assertIn("price paid up 0.3%", self.section("PRICE CHANGES"))

    def test_three_for_five_dollars_is_the_shelf_price(self):
        self.add_ok(receipt("2026-01-01", item("Moon Limes 1 ct", 1.67, quantity=3, paid=5.00), subtotal=5.00))
        self.add_ok(receipt("2026-03-02", item("Moon Limes 1 ct", 1.67)))
        self.assertIn("Items with no price change: 1.", self.section("PRICE CHANGES"))

    def test_store_gap_is_not_a_price_change(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5), store="B Mart"), "--new-store")
        self.assertNotIn("%", self.section("PRICE CHANGES"))
        self.assertIn("Not enough history", self.section("BASKET"))
        stores = self.section("CHEAPER STORES")
        for text in ("Whole Foods Market is 20% cheaper", "50.0\u00a2/oz", "62.5\u00a2/oz", "2026-01-01", "2026-03-02"):
            self.assertIn(text, stores)

    def test_same_link_across_stores(self):
        self.add_ok(receipt("2026-01-01", item("Moon Milk 64 fl oz", 6)))
        self.add_ok(receipt("2026-01-02", item("MN MLK", 4), store="B Mart"), "--new-store")
        self.run_cmd("name", self.number("MN MLK"), self.write({"name": "Moon Milk", "size": 0.5, "unit": "gal"}))
        self.assertEqual(self.run_cmd("link", self.number("Moon Milk 64"), self.number("MN MLK"), "--as", "same")[0], rp.OK)
        self.assertIn("B Mart is 33% cheaper", self.section("CHEAPER STORES"))
        self.assertIn("Moon Milk (printed: MN MLK)", self.report())

    def test_same_link_inside_one_chain(self):
        self.add_ok(receipt("2026-01-01", item("Moon Tea 8 oz", 4)))
        self.add_ok(receipt("2026-03-02", item("MN TEA 8 oz", 5)))
        self.assertNotIn("up", self.section("PRICE CHANGES"))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.assertIn("up 25%", self.section("PRICE CHANGES"))

    def test_size_swap(self):
        self.add_ok(receipt("2026-01-01", item("Comet Mix, 10 oz, Frozen", 4.00)))
        self.add_ok(receipt("2026-03-02", item("Comet Mix, 32 Ounce", 9.60)))
        self.assertIn("None yet", self.section("SWAPS"))
        self.run_cmd("link", 1, 2, "--as", "size")
        swaps = self.section("SWAPS")
        for text in ("size swap: Comet Mix, 32 Ounce: 25% cheaper", "30.0\u00a2/oz", "40.0\u00a2/oz"):
            self.assertIn(text, swaps)
        self.assertNotIn("down", self.report())

    def test_units_convert(self):
        for n, (a, b) in enumerate((("1 kg", "35.274 oz"), ("1000 g", "1 kg"), ("1 l", "33.814 fl oz"),
                                    ("1000 ml", "1 l"), ("2 pt", "1 qt"), ("4 qt", "1 gal"), ("16 oz", "1 lb")), 1):
            with self.subTest(a=a, b=b):
                self.data = self.root / f"units{n}"
                self.add_ok(receipt("2026-01-01", item(f"Moon {a}", 9), item(f"Sun {b}", 6)))
                self.run_cmd("link", 1, 2, "--as", "similar")
                self.assertIn(f"similar item: Sun {b}: 33% cheaper per unit", self.section("SWAPS"))

    def test_same_link_gives_a_short_name_its_size(self):
        self.add_ok(receipt("2026-01-01", item("Moon Milk 64 fl oz", 4)))
        self.add_ok(receipt("2026-02-15", item("Moon Milk 64 fl oz", 5)))
        self.add_ok(receipt("2026-03-02", item("MN MLK", 6)))
        self.assertIn("up 25%", self.section("PRICE CHANGES"))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.assertIn("regular price up 50%, price paid up 50%", self.section("PRICE CHANGES"))
        self.assertIn("Up 50%", self.section("BASKET"))
        self.add_ok(receipt("2026-03-02", item("MNMK", 3), store="B Mart"), "--new-store")
        self.run_cmd("link", 1, 3, "--as", "same")
        self.assertIn("B Mart is 50% cheaper", self.section("CHEAPER STORES"))

    def test_same_link_with_different_sizes_is_never_guessed(self):
        self.add_ok(receipt("2026-01-01", item("Moon Milk 64 fl oz", 4), item("Moon Milk 32 fl oz", 3)))
        self.add_ok(receipt("2026-03-02", item("MN MLK", 6)))
        self.run_cmd("link", 1, 3, "--as", "same")
        self.run_cmd("link", 2, 3, "--as", "same")
        changes = self.section("PRICE CHANGES")
        self.assertIn("can't be compared", changes)
        self.assertNotIn("%", changes)
        self.assertIn("    MN MLK", changes)

    def test_a_loose_item_never_shares_its_size(self):
        self.add_ok(receipt("2026-01-01", item("Moon Apples", 2, size=1, unit="lb"), item("APL", 3)))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.assertIn("APL has no size", self.add_ok(receipt("2026-03-02", item("APL", 3))))
        self.assertIn("can't be compared", self.section("PRICE CHANGES"))

    def test_a_same_link_answers_the_size_question(self):
        self.add_ok(receipt("2026-01-01", item("Moon Milk 64 fl oz", 6), item("MN MLK", 6), item("Moon Milk 32 fl oz", 4)))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.assertNotIn("has no size", self.add_ok(receipt("2026-01-02", item("MN MLK", 6))))
        self.run_cmd("link", 3, 2, "--as", "same")
        self.assertIn("MN MLK has no size", self.add_ok(receipt("2026-01-03", item("MN MLK", 6))))

    def test_a_corrected_size_answers_the_size_question(self):
        # The question and the report have to agree on an item's size.
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Tea Box 80 oz", 5), item("TB", 6)))
        self.run_cmd("name", 1, self.write({"name": "Tea", "size": 80, "unit": "oz"}))
        self.run_cmd("link", 1, 2, "--as", "same")
        self.run_cmd("link", 2, 3, "--as", "same")
        self.assertNotIn("has no size", self.add_ok(receipt("2026-03-02", item("TB", 6))))
        self.assertIn("7.5\u00a2/oz", self.run_cmd("report", "--item", 3)[1])
        self.add_ok(receipt("2026-01-01", item("MN BTR", 4), item("BUTTR", 4), store="B Mart"), "--new-store")
        self.run_cmd("name", self.number("MN BTR"), self.write({"name": "Moon butter", "size": 1, "unit": "lb"}))
        self.run_cmd("link", self.number("MN BTR"), self.number("BUTTR"), "--as", "same")
        self.assertNotIn("has no size", self.add_ok(receipt("2026-03-02", item("BUTTR", 4), store="B Mart")))

    def test_only_a_same_link_answers_the_size_question(self):
        self.add_ok(receipt("2026-01-01", item("Moon Milk 64 fl oz", 6), item("MN MLK", 6)))
        for kind, *flags in (("size",), ("similar", "--replace")):
            self.run_cmd("link", 1, 2, "--as", kind)
            self.assertIn("MN MLK has no size", self.add_ok(receipt("2026-01-02", item("MN MLK", 6)), *flags))
        self.assertIn("has more than one size", self.add_ok(receipt("2026-01-03", item("Soda 12 oz, pack of 6", 6))))

    def test_the_persons_size_fixes_one_read_from_the_name(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Moon Apples", 2, size=1, unit="lb")))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5), item("Moon Apples", 3, size=1, unit="lb")))
        self.assertNotIn("size stays", self.run_cmd("name", 1, self.write({"name": "Tea", "size": 80, "unit": "oz"}))[1])
        self.assertIn("5.0\u00a2/oz", self.section("PRICE CHANGES"))
        self.assertIn("The size stays sold by the lb",
                      self.run_cmd("name", 2, self.write({"name": "Apples", "size": 3, "unit": "lb"}))[1])
        self.assertIn("$2.00/lb", self.section("PRICE CHANGES"))

    def test_one_pound_package_is_not_sold_by_weight(self):
        out = self.add_ok(receipt("2026-01-01", item("Butter 1 lb", 4)))
        self.assertIn("Butter 1 lb | 1 lb |", out)

    def test_a_new_name_keeps_the_size_the_person_gave(self):
        self.add_ok(receipt("2026-01-01", item("MN MLK", 8)))
        self.run_cmd("name", 1, self.write({"name": "Moon Milk", "size": 64, "unit": "fl oz"}))
        code, out = self.run_cmd("name", 1, self.write({"name": "Moon Whole Milk"}))
        self.assertEqual(code, rp.OK)
        self.assertIn("Kept the size you gave before: 64 fl oz.", out)
        self.assertIn("12.5\u00a2", self.run_cmd("report", "--item", 1)[1])
        out = self.run_cmd("name", 1, self.write({"name": "Moon Whole Milk", "size": 32, "unit": "fl oz"}))[1]
        self.assertNotIn("Kept", out)
        self.assertIn("25.0\u00a2", self.run_cmd("report", "--item", 1)[1])

    def test_a_new_name_says_nothing_about_a_size_it_never_had(self):
        self.add_ok(receipt("2026-01-01", item("MN MLK", 8)))
        for name in ("Moon Milk", "Moon Whole Milk"):
            self.assertNotIn("Kept", self.run_cmd("name", 1, self.write({"name": name}))[1])

    def test_a_kept_size_is_not_named_when_the_receipt_printed_one(self):
        self.add_ok(receipt("2026-01-01", item("MN BTR", 4, size=8, unit="oz")))
        self.run_cmd("name", 1, self.write({"name": "Butter", "size": 1, "unit": "lb"}))
        self.assertNotIn("Kept", self.run_cmd("name", 1, self.write({"name": "Moon Butter"}))[1])

    def test_short_names_never_match_across_stores_alone(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 5)))
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 4), store="B Mart"), "--new-store")
        self.run_cmd("name", 1, self.write({"name": "Whole milk", "size": 1, "unit": "gal"}))
        self.run_cmd("name", 2, self.write({"name": "Oat milk", "size": 64, "unit": "fl oz"}))
        self.assertIn("None yet", self.section("CHEAPER STORES"))
        self.run_cmd("name", 1, self.write({"name": "Oat milk", "size": 0.5, "unit": "gal"}))
        self.assertIn("B Mart is 20% cheaper", self.section("CHEAPER STORES"))
        self.run_cmd("name", 1, self.write({"name": "Oat milk", "size": 1, "unit": "gal"}))
        self.assertIn("None yet", self.section("CHEAPER STORES"))

    def test_short_names_need_the_same_printed_name(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 5)))
        self.add_ok(receipt("2026-01-01", item("OG MILK", 4), store="B Mart"), "--new-store")
        for n in (1, 2):
            self.run_cmd("name", n, self.write({"name": "Whole milk", "size": 1, "unit": "gal"}))
        self.assertIn("None yet", self.section("CHEAPER STORES"))

    def test_two_names_joined_through_another_store(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK 64 fl oz", 4)))
        self.add_ok(receipt("2026-11-01", item("ORGANIC MILK 64 fl oz", 6)))
        self.add_ok(receipt("2026-11-02", item("Moon Milk 64 fl oz", 5), store="B Mart"), "--new-store")
        self.run_cmd("link", 1, 3, "--as", "same")
        self.run_cmd("link", 2, 3, "--as", "same")
        self.assertIn("up 50%", self.section("PRICE CHANGES"))
        self.assertIn("B Mart is 17% cheaper", self.section("CHEAPER STORES"))

    def test_the_newest_price_names_the_cheaper_store(self):
        # B Mart's two names are linked, so both of the other store's items match it. The old $4.00 price must not win.
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4)))
        self.add_ok(receipt("2026-11-01", item("Moon Tea 8 oz", 6)))
        self.add_ok(receipt("2026-11-02", item("Tea 8 oz", 5), item("Moon Tea 8 oz", 5), store="B Mart"), "--new-store")
        self.run_cmd("link", 3, 4, "--as", "same")
        self.assertIn("B Mart is 17% cheaper", self.section("CHEAPER STORES"))

    def test_short_names_with_shared_sizes_never_match_alone(self):
        self.add_ok(receipt("2026-01-01", item("Moon Whole Milk 64 fl oz", 5), item("ORG MLK", 5)))
        self.add_ok(receipt("2026-01-01", item("Sun Oat Milk 64 fl oz", 4), item("ORG MLK", 4), store="B Mart"), "--new-store")
        self.run_cmd("link", 1, 2, "--as", "same")
        self.run_cmd("link", 3, 4, "--as", "same")
        self.assertIn("None yet", self.section("CHEAPER STORES"))

    def test_each_store_counts_once(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Tea Box 8 oz", 8)))
        self.add_ok(receipt("2026-01-01", item("Moon Tea 8 oz", 6), store="B Mart"), "--new-store")
        self.run_cmd("link", 1, 3, "--as", "same")
        self.run_cmd("link", 2, 3, "--as", "same")
        self.assertIn("Whole Foods Market is 33% cheaper", self.section("CHEAPER STORES"))

    def test_one_odd_unit_never_hides_the_other_stores(self):
        for n, (size, price) in enumerate((("16 oz", 4), ("16 oz", 5), ("16 fl oz", 9)), 1):
            self.add_ok(receipt("2026-01-01", item(f"Moon Soup {size}", price), store=f"Mart {n}"), "--new-store")
        self.run_cmd("link", 1, 3, "--as", "same")
        self.assertIn("Mart 1 is 20% cheaper", self.section("CHEAPER STORES"))
        self.data = self.root / "odd-first"
        for n, (size, price) in enumerate((("16 fl oz", 9), ("16 oz", 4), ("16 oz", 5)), 1):
            self.add_ok(receipt("2026-01-01", item(f"Moon Soup {size}", price), store=f"Mart {n}"), "--new-store")
        self.run_cmd("link", 1, 2, "--as", "same")
        self.assertIn("Mart 2 is 20% cheaper", self.section("CHEAPER STORES"))

    def test_different_names_from_the_person_split_a_match(self):
        self.add_ok(receipt("2026-01-01", item("MLK 64 fl oz", 5)))
        self.add_ok(receipt("2026-01-01", item("MLK 64 fl oz", 4), store="B Mart"), "--new-store")
        self.assertIn("20% cheaper", self.section("CHEAPER STORES"))
        self.run_cmd("name", 1, self.write({"name": "Whole milk"}))
        self.run_cmd("name", 2, self.write({"name": "Oat milk"}))
        self.assertIn("None yet", self.section("CHEAPER STORES"))

    def test_many_stores_give_one_entry(self):
        for n, price in enumerate((5, 4, 8, 6), 1):
            self.add_ok(receipt("2026-01-01", item("Tea 8 oz", price), store=f"Mart {n}"), "--new-store")
        stores = self.section("CHEAPER STORES")
        self.assertEqual(stores.count("- "), 1)
        self.assertIn("Mart 2 is 50% cheaper per unit than Mart 3", stores)
        self.assertIn("Stores in between: 2.", stores)
        everything = self.run_cmd("report", "--item", 1)[1]
        self.assertTrue(all(f"at Mart {n}" in everything.split("CHEAPER STORES")[1] for n in (1, 2, 3, 4)))

    def test_only_a_same_link_counts_across_stores(self):
        self.add_ok(receipt("2026-01-01", item("Sun Tea 8 oz", 5, promotion=1), complete=False), "--confirmed")
        self.add_ok(receipt("2026-01-01", item("Moon Tea 8 oz", 3), store="B Mart"), "--new-store")
        self.run_cmd("link", 1, 2, "--as", "similar")
        self.assertIn("None yet", self.section("CHEAPER STORES"))
        swaps = self.section("SWAPS")
        for text in ("similar item: Moon Tea 8 oz: 40% cheaper per unit [unverified]", "50.0\u00a2/oz paid"):
            self.assertIn(text, swaps)
        self.run_cmd("link", 2, 1, "--as", "same")
        self.assertIn("[unverified]", self.section("CHEAPER STORES"))
        self.assertIn("None yet", self.section("SWAPS"))
        self.assertEqual(len(rp.read_rows(self.data / "item-links.csv", rp.LINK_COLS)), 1)

    def test_a_pair_with_no_size_says_so(self):
        self.add_ok(receipt("2026-01-01", item("Moon Soup 16 oz", 4), item("MYSTERY", 5)))
        self.run_cmd("link", 1, 2, "--as", "similar")
        self.assertIn("can't compare, a size is missing", self.section("SWAPS"))
        self.assertNotIn("%", self.section("SWAPS"))

    def test_long_output_is_cut_and_the_biggest_change_comes_first(self):
        count = rp.SHOW_ITEMS + 5
        old = [item(f"Moon Tea {n} oz", 10) for n in range(1, count + 1)]
        new = [item(f"Moon Tea {n} oz", 10 + n) for n in range(1, count + 1)]
        out = self.add_ok(receipt("2026-01-01", *old))
        self.assertIn(f"and {count - rp.SHOW_ROWS} more", out)
        self.add_ok(receipt("2026-03-02", *new))
        changes = self.section("PRICE CHANGES")
        self.assertIn(f"Moon Tea {count} oz", changes.splitlines()[1])
        self.assertEqual(changes.count("regular price"), rp.SHOW_CHANGES)
        self.assertIn(f"and {count - rp.SHOW_CHANGES} more. To see them, use report --from {rp.SHOW_CHANGES + 1}.", changes)
        seen, first = [], 1
        while "No more to show" not in (part := self.run_cmd("report", "--from", first)[1].split("BASKET")[0]):
            self.assertLessEqual(part.count("regular price up"), rp.SHOW_CHANGES)
            seen += [line for line in part.splitlines() if "regular price up" in line]
            first += rp.SHOW_CHANGES
        self.assertEqual((len(seen), len(set(seen))), (count, count))
        self.assertIn(f"{count} of {count} items", self.section("BASKET"))
        listed = self.run_cmd("items")[1]
        self.assertEqual(len(listed.splitlines()), rp.SHOW_ITEMS + 1)
        self.assertIn(f"use items --from {rp.SHOW_ITEMS + 1}", listed)
        self.assertEqual(self.run_cmd("items", "--from", rp.SHOW_ITEMS + 1)[1].splitlines()[0][:4], "101.")
        self.assertEqual(self.run_cmd("items", "--from", 0)[0], rp.PROBLEM)

    def test_long_store_and_swap_lists_are_cut_too(self):
        count = rp.SHOW_CHANGES + 5
        self.add_ok(receipt("2026-01-01", *(item(f"Moon Tea {n} oz", 100) for n in range(1, count + 1))))
        self.add_ok(receipt("2026-01-01", *(item(f"Moon Tea {n} oz", 100 - n) for n in range(1, count + 1)),
                            store="B Mart"), "--new-store")
        stores = self.section("CHEAPER STORES")
        for n in range(1, count + 1):
            self.run_cmd("link", n, count + n, "--as", "similar")
        for text in (stores, self.section("SWAPS")):
            self.assertEqual(text.count("cheaper per unit"), rp.SHOW_CHANGES)
            self.assertIn("30% cheaper", text.splitlines()[1])
            self.assertIn("and 5 more. To see them, use report --from 26.", text)
        self.assertEqual(self.run_cmd("report", "--from", 26)[1].count("cheaper per unit"), 10)
        one = self.run_cmd("report", "--item", 3)[1]
        self.assertEqual(one.count("cheaper per unit"), 2)
        self.assertIn("REPORT ON ONE ITEM: Moon Tea 3 oz", one)
        self.assertNotIn("BASKET", one)

    def test_unclear_items_are_paged(self):
        count = rp.SHOW_CHANGES + 5
        self.add_ok(receipt("2026-01-01", *(item(f"Tea {n}", 4, size=1, unit="oz") for n in range(count))))
        self.add_ok(receipt("2026-01-02", *(item(f"Tea {n}", 4, size=1, unit="fl oz") for n in range(count))))
        for n in range(1, count + 1):
            self.run_cmd("link", n, count + n, "--as", "same")
        first, second = (self.run_cmd("report", "--from", n)[1] for n in (1, 26))
        self.assertEqual((first.count("\n    Tea "), second.count("\n    Tea ")), (25, 5))
        self.assertIn(f"missing: {count}.", first)
        self.assertIn("and 5 more. To see them, use report --from 26.", first.split("BASKET")[0])

    def test_one_item(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Jam 8 oz", 3), item("MYSTERY", 2)))
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 4), item("MYSTERY", 2, size=8, unit="oz")))
        self.run_cmd("link", 3, 4, "--as", "same")
        for n, texts in ((1, ("regular price no change", "2026-01-01", "2026-03-02", "50.0\u00a2/oz")),
                         (2, ("on one day only", "2026-01-01 at Whole Foods Market: $3.00 regular"))):
            out = self.run_cmd("report", "--item", n)[1]
            for text in (*texts, "Prices come from past receipts"):
                self.assertIn(text, out)
        self.assertNotIn("Tea", out)
        for bad in (0, 9, "x", -1):
            self.assertEqual(self.run_cmd("report", "--item", bad)[0], rp.PROBLEM)
        self.assertEqual(self.run_cmd("report", "--item", 1, "--from", 2)[0], rp.PROBLEM)

    def test_output_stays_small_with_the_longest_names(self):
        def long(start):
            return (start + " " + "moon " * 60)[:290]
        for n in range(4):
            for date, price in (("2026-01-01", 100), ("2026-03-02", 150)):
                tea = [item(long(f"Tea {i}"), price + i + n, size=8, unit="oz") for i in range(1, 121)]
                self.add_ok(receipt(date, *tea, store=long(f"Mart {n}"), branch=long("Heights")),
                            *(["--new-store"] if date == "2026-01-01" else []))
        for command in (("report",), ("report", "--from", 26), ("report", "--item", 1), ("items",)):
            with self.subTest(command):
                self.assertLess(len(self.run_cmd(*command)[1]), 60_000)

    def test_the_rest_of_a_long_receipt(self):
        count = rp.SHOW_ROWS + 5
        tea = [item(f"Moon Tea {n} oz", 4) for n in range(1, count + 1)]
        first, last = "Moon Tea 1 oz", f"Moon Tea {count} oz"
        partial = receipt("2026-01-01", *tea, complete=False)
        out = self.add(partial)[1]
        self.assertNotIn(last, out)
        self.assertIn(f"and 5 more. To see them, use --from {rp.SHOW_ROWS + 1}.", out)
        out = self.add(partial, "--from", rp.SHOW_ROWS + 1)[1]
        self.assertEqual((out.count("Moon Tea"), last in out, first in out), (5, True, False))
        self.assertIn("and 5 more. To see them, use items.", self.add_ok(partial, "--confirmed"))
        again = self.add(receipt("2026-01-01", item("Jam 8 oz", 4)), "--from", rp.SHOW_ROWS + 1)[1]
        self.assertIn(last, again.split("Already in the log:")[1])
        self.assertNotIn(last, self.parse(long_order(count))[1])
        self.assertIn(last, self.parse(long_order(count), "--from", rp.SHOW_ROWS + 1)[1])

    def test_only_the_first_size_questions_are_listed(self):
        out = self.add_ok(receipt("2026-01-01", *(item(f"MYSTERY {chr(65 + n)}", 4) for n in range(rp.SHOW_ASKS + 3))))
        self.assertEqual(out.count("has no size"), rp.SHOW_ASKS)
        self.assertIn("and 3 more like these", out)

    def test_long_names_are_cut_on_screen_only(self):
        name = "Moon " * 50 + "Tea 8 oz"
        out = self.add_ok(receipt("2026-01-01", item(name, 4)))
        self.assertNotIn(name, out)
        self.assertEqual(self.log()[0]["item"], name)

    def test_never_compares_weight_with_volume(self):
        self.add_ok(receipt("2026-01-01", item("Moon Soup 16 oz", 4), item("Sun Soup 16 fl oz", 5)))
        self.run_cmd("link", 1, 2, "--as", "similar")
        swaps = self.section("SWAPS")
        self.assertIn("can't compare", swaps)
        self.assertNotIn("%", swaps)

    def test_missing_size_never_gets_a_unit_price(self):
        self.add_ok(receipt("2026-01-01", item("MYSTERY", 4)))
        self.add_ok(receipt("2026-03-02", item("MYSTERY", 5)))
        changes = self.section("PRICE CHANGES")
        self.assertIn("regular price up 25%, price paid up 25%", changes)
        self.assertIn("size missing", changes)
        self.assertNotIn("\u00a2", changes)

    def test_short_name_stays_and_belongs_to_one_store(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 4)))
        self.add_ok(receipt("2026-01-02", item("ORG MLK", 5), store="B Mart"), "--new-store")
        self.assertEqual(self.run_cmd("name", 1, self.write({"name": "Whole Milk", "size": 1, "unit": "gal"}))[0], rp.OK)
        listed = self.run_cmd("items")[1].splitlines()
        self.assertIn("Whole Milk (printed: ORG MLK)", listed[0])
        self.assertNotIn("Whole Milk", listed[1])
        self.assertEqual(self.log()[0]["item"], "ORG MLK")

    def test_a_new_answer_replaces_the_old_one(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 4)))
        for name in ("Whole Milk", "Oat Milk"):
            answer = self.write({"name": name, "size": 1, "unit": "gal"}, self.data / "pending")
            self.assertEqual(self.run_cmd("name", 1, answer)[0], rp.OK)
            self.assertFalse(answer.exists())
        self.assertEqual([n["plain_name"] for n in rp.load_names(self.data).values()], ["Oat Milk"])
        self.assertNotIn("has no size", self.add_ok(receipt("2026-01-02", item("ORG MLK", 4))))

    def test_name_rejects_unsafe_answers(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 4)))
        for raw in ({"name": "me@example.com"}, {"name": "Milk", "note": "x"}, {"name": ""}, {"size": 1, "unit": "gal"},
                    {"name": "Milk", "size": 1}, {"name": "99 FIXTURE AVE"}, []):
            self.assertEqual(self.run_cmd("name", 1, self.write(raw))[0], rp.PROBLEM)
        self.assertFalse((self.data / "item-names.csv").exists())

    def test_one_item_marks_every_unverified_price(self):
        self.add_ok(receipt("2026-01-01", item("Moon Tea 8 oz", 5), store="B Mart", complete=False),
                    "--confirmed", "--new-store")
        out = self.run_cmd("report", "--item", 1)[1]
        self.assertIn("$5.00 paid [unverified]", out)
        for store, price in (("A Mart", 4), ("C Mart", 6)):
            self.add_ok(receipt("2026-01-01", item("Moon Tea 8 oz", price), store=store), "--new-store")
        out = self.run_cmd("report", "--item", 1)[1].split("CHEAPER STORES")[1]
        self.assertRegex(out, r"at B Mart \[unverified\]")
        self.assertRegex(out, r"at A Mart\n")
        self.assertRegex(out, r"at C Mart\n")

    def test_unverified_is_marked(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), complete=False), "--confirmed")
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5)))
        self.assertIn("[unverified]", self.section("PRICE CHANGES"))
        self.assertIn("[unverified]", self.section("BASKET"))

    def test_unverified_prices_are_counted_with_one_trip(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Jam 8 oz", 4), complete=False), "--confirmed")
        self.assertIn("Unverified: 2 prices come from incomplete receipts (Whole Foods Market on 2026-01-01)", self.report())

    def test_empty_log(self):
        self.assertIn("empty", self.report())

    def test_link_takes_numbers_only(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Jam 8 oz", 4)))
        for pair in ((1, 1), (1, 9), (0, 1), ("Tea", 2)):
            self.assertEqual(self.run_cmd("link", *pair, "--as", "same")[0], rp.PROBLEM)


if __name__ == "__main__":
    unittest.main()

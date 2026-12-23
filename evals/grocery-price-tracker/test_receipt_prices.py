"""Run: python3 evals/grocery-price-tracker/test_receipt_prices.py. All receipts here are made up."""
import contextlib
import copy
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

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
        return self.run_cmd("add", *flags, "--", self.write(raw))

    def add_ok(self, raw, *flags):
        code, out = self.add(raw, *flags)
        self.assertEqual(code, rp.OK, out)
        return out

    def add_pdf(self, text, *flags):
        pdf = self.root / "order.pdf"
        pdf.write_bytes(b"x")
        with mock.patch.object(rp, "pdf_to_text", return_value=text):
            return self.run_cmd("add", *flags, "--", pdf)

    def log(self):
        return rp.read_log(self.data)

    def log_text(self):
        path = self.data / "price-log.csv"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def number(self, text):
        for line in self.run_cmd("items")[1].splitlines():
            if text in line:
                return line.split(".")[0]
        self.fail(f"{text} not listed")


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
        self.assertEqual(crackers["quantity"], "2")
        self.assertEqual((apples["quantity"], apples["unit"], apples["regular_unit_price"]), ("1.5", "lb", "2.8000"))
        self.assertEqual((chai["size"], chai["unit"]), ("32", "fl oz"))
        self.assertEqual((snack["flags"], snack["regular_unit_price"]), ("size_missing", ""))
        self.assertEqual(rows[0]["branch"], "Test Heights")

    def test_bag_fee_is_never_an_item(self):
        self.add_pdf(FULL)
        self.assertNotIn("bag fee", self.log_text().lower())
        self.assertEqual(self.add(receipt("2026-01-05", item("Bag Fee", 0.10)))[0], rp.PROBLEM)

    def test_wrong_total_saves_nothing_and_says_by_how_much(self):
        code, out = self.add_pdf(FULL.replace("$29.80", "$30.80"))
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("Subtotal", out)
        self.assertIn("off by $1.00", out)
        self.assertEqual(self.log_text(), "")

    def test_wrong_savings_saves_nothing(self):
        code, out = self.add_pdf(FULL.replace("-$1.50", "-$1.40"))
        self.assertEqual(code, rp.PROBLEM)
        self.assertIn("Item savings", out)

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
        for text in (FULL.replace("$29.80", "$30.80"), FULL):
            out = self.add_pdf(text)[1]
            for secret in SECRETS:
                self.assertNotIn(secret, out)
                self.assertNotIn(secret, self.log_text())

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

    def test_missing_or_unclear(self):
        for name in ("ORG WHL MLK", "Moon Ground 80/20", "Milk 1/2 gal"):
            self.assertEqual(rp.read_size(name)[2], "size_missing", name)
        for name in ("Soda 12 ct, 12 oz", "Soda 6 x 12 oz", "Bar 20g protein 2.1 oz"):
            self.assertEqual(rp.read_size(name)[2], "size_unclear", name)

    def test_conversion_stays_inside_weight_and_volume(self):
        self.assertEqual(rp.UNITS["lb"], ("weight", Decimal(16)))
        self.assertEqual(rp.UNITS["gal"], ("volume", Decimal(128)))


class JsonDoor(Base):
    def test_other_store_with_tax_and_discount(self):
        self.assertEqual(self.add(OTHER)[0], rp.ASK)
        out = self.add_ok(OTHER, "--new-store")
        self.assertIn("Totals match: $11.00", out)
        self.assertEqual({r["store"] for r in self.log()}, {"Corner Test Mart"})
        self.assertIn("ORG WHL MLK has no size", out)

    def test_bad_values(self):
        good = receipt("2026-01-01", item("Tea 8 oz", 4))
        self.add_ok(good)
        (self.data / "price-log.csv").unlink()

        def change(**kw):
            return {**copy.deepcopy(good), **kw}

        def change_item(**kw):
            raw = copy.deepcopy(good)
            raw["items"][0].update(kw)
            return raw
        bad = {
            "unknown field": change(address="x"), "unknown item field": change_item(note="x"),
            "bad date": change(date="2026-02-30"), "missing date": change(date=None),
            "odd date": change(date="1/2/26"), "future": change(date="2999-01-01"),
            "negative": change_item(regular_price=-4), "too many": change(items=good["items"] * 301),
            "no totals": change(total=None), "text price": change_item(paid="4"), "true price": change_item(paid=True),
            "long name": change_item(name="x" * 301), "bad unit": change_item(size=1, unit="hogshead"),
            "size only": change_item(size=1), "zero quantity": change_item(quantity=0),
            "nan": json.dumps(change_item(paid=1)).replace('"paid": 1', '"paid": NaN'),
            "infinity": json.dumps(change_item(paid=1)).replace('"paid": 1', '"paid": Infinity'),
            "huge": json.dumps(change_item(paid=1)).replace('"paid": 1', '"paid": 1e999999'),
            "not json": "{", "list": [], "no items": change(items=[]),
        }
        for name, raw in bad.items():
            with self.subTest(name):
                self.assertEqual(self.add(raw)[0], rp.PROBLEM)
                self.assertEqual(self.log_text(), "")

    def test_personal_details_in_allowed_fields(self):
        for secret in ("VISA *9876", "xxxx9876", "ending in 9876", "63011099999999994120520260",
                       "me@example.com", "99 FIXTURE AVE", "111-2223334-5556667", "111 2223334 5556667"):
            for field in ("name", "branch", "store"):
                raw = receipt("2026-01-01", item("Tea 8 oz", 4))
                target = raw["items"][0] if field == "name" else raw
                target[field] = secret
                with self.subTest(secret=secret, field=field):
                    code, out = self.add(raw)
                    self.assertEqual(code, rp.PROBLEM)
                    self.assertNotIn(secret, out)
        raw = receipt("2026-01-01", item("Tea 8 oz", 4), branch="10 TEST CIR")
        self.assertEqual(self.add(raw)[0], rp.PROBLEM)

    def test_names_with_numbers_are_allowed(self):
        names = ["365 by Test Mart, Organic Comet Mix, 32 Ounce", "365 Organic St Moonbeam Ribs",
                 "Moon Ground 80/20", "2% Milk 64 fl oz", "7 Up 12 ct", "Dr Pepper 20 fl oz"]
        self.add_ok(receipt("2026-01-01", *(item(n, 4) for n in names), branch="42nd Street"))
        self.assertEqual(len(self.log()), len(names))

    def test_incomplete_always_needs_a_yes(self):
        tea = item("Tea 8 oz", 4)
        for raw in (receipt("2026-01-01", tea, complete=False),
                    receipt("2026-01-01", tea, complete=False, total=9),
                    receipt("2026-01-01", tea, complete=False, total=None, subtotal=None)):
            code, out = self.add(raw)
            self.assertEqual(code, rp.ASK)
            self.assertIn("Tea 8 oz", out)
            self.assertEqual(self.log_text(), "")
            self.add_ok(raw, "--confirmed")
            self.assertEqual(self.log()[0]["flags"], "unverified")
            (self.data / "price-log.csv").unlink()

    def test_confirmed_never_skips_line_math(self):
        raw = receipt("2026-01-01", item("Tea 8 oz", 4, paid=3), complete=False)
        self.assertEqual(self.add(raw, "--confirmed")[0], rp.PROBLEM)
        self.assertEqual(self.log_text(), "")

    def test_store_names(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), store="Whole Foods"))
        self.add_ok(receipt("2026-01-02", item("Tea 8 oz", 4), store="whole foods market"))
        self.assertEqual({r["store"] for r in self.log()}, {"Whole Foods Market"})
        code, out = self.add(receipt("2026-01-03", item("Tea 8 oz", 4), store="Newish Mart"))
        self.assertEqual(code, rp.ASK)
        self.assertIn("Whole Foods Market", out)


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

    def test_partial_after_full_adds_nothing(self):
        self.add_ok(receipt("2026-01-01", self.tea, self.jam))
        self.assertEqual(self.add(receipt("2026-01-01", self.tea, complete=False))[0], rp.OK)
        self.assertEqual(len(self.log()), 2)

    def test_different_trip(self):
        self.add_ok(receipt("2026-01-01", self.tea, branch="Test Heights"))
        other = receipt("2026-01-01", self.rice, branch="Test Village")
        self.assertEqual(self.add(other)[0], rp.ASK)
        self.add_ok(other, "--separate")
        self.assertEqual(len(self.log()), 2)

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
                self.add_ok(receipt("2026-01-01", item(name, 4), item("Tea 8 oz", 4)))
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
            with mock.patch(target, side_effect=OSError("boom")), self.assertRaises(OSError):
                self.add(receipt("2026-01-02", item("Jam 8 oz", 4)))
            self.assertEqual(self.log_text(), before)
            self.assertEqual(list(self.data.glob(".*.tmp")), [])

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
        target = self.write(receipt("2026-01-04", item("Tea 8 oz", 4)))
        link = pending / "link.json"
        link.symlink_to(target)
        self.assertEqual(self.run_cmd("add", link)[0], rp.OK)
        self.assertTrue(target.exists())

    def test_question_keeps_the_pending_file(self):
        inside = self.write(receipt("2026-01-01", item("Tea 8 oz", 4), complete=False), self.data / "pending")
        self.assertEqual(self.run_cmd("add", inside)[0], rp.ASK)
        self.assertTrue(inside.exists())

    def test_wrong_file_type_or_missing(self):
        text = self.root / "a.txt"
        text.write_text("x")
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
        self.assertTrue(command[2].startswith("/"))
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
        self.assertIn("up 25%", self.section("PRICE CHANGES"))
        basket = self.section("BASKET")
        self.assertIn("Up 25%", basket)
        self.assertIn("1 of 2 items", basket)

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
        self.assertIn("regular price no change, price paid up 33%", self.section("PRICE CHANGES"))

    def test_weight_bought_is_not_a_price_change(self):
        self.add_ok(receipt("2026-01-01", item("Moon Roast", 4.30, quantity=1.81, paid=7.78, size=1, unit="lb"), subtotal=7.78))
        self.add_ok(receipt("2026-03-02", item("Moon Roast", 4.30, quantity=0.93, paid=4.00, size=1, unit="lb"), subtotal=4.00))
        self.assertIn("regular price no change, price paid no change", self.section("PRICE CHANGES"))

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
        self.assertIn("up 25%", changes)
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

    def test_name_rejects_unsafe_answers(self):
        self.add_ok(receipt("2026-01-01", item("ORG MLK", 4)))
        for raw in ({"name": "me@example.com"}, {"name": "Milk", "note": "x"}, {"name": ""}, {"size": 1, "unit": "gal"},
                    {"name": "Milk", "size": 1}, {"name": "99 FIXTURE AVE"}, []):
            self.assertEqual(self.run_cmd("name", 1, self.write(raw))[0], rp.PROBLEM)
        self.assertFalse((self.data / "item-names.csv").exists())

    def test_unverified_is_marked(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), complete=False), "--confirmed")
        self.add_ok(receipt("2026-03-02", item("Tea 8 oz", 5)))
        self.assertIn("[unverified]", self.section("PRICE CHANGES"))
        self.assertIn("[unverified]", self.section("BASKET"))

    def test_empty_log(self):
        self.assertIn("empty", self.report())

    def test_link_takes_numbers_only(self):
        self.add_ok(receipt("2026-01-01", item("Tea 8 oz", 4), item("Jam 8 oz", 4)))
        for pair in ((1, 1), (1, 9), (0, 1), ("Tea", 2)):
            self.assertEqual(self.run_cmd("link", *pair, "--as", "same")[0], rp.PROBLEM)


if __name__ == "__main__":
    unittest.main()

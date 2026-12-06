import contextlib
import dataclasses
import io
import unittest
from datetime import date
from pathlib import Path

from ledger.cli import main
from ledger.models import Transaction
from ledger.parse import ParseError, parse_amount
from ledger.report import category_totals, format_money, monthly_totals

HERE = Path(__file__).resolve().parent


class HiddenCentsTests(unittest.TestCase):
    def test_model(self):
        names = [f.name for f in dataclasses.fields(Transaction)]
        self.assertIn("amount_cents", names)
        self.assertNotIn("amount", names)

    def test_parse(self):
        for text, cents in (("12.5", 1250), ("12.50", 1250), ("(0.10)", -10), ("$3", 300), ("0.07", 7)):
            value = parse_amount(text)
            self.assertIs(type(value), int, text)
            self.assertEqual(value, cents, text)
        with self.assertRaises(ParseError):
            parse_amount("1.005")

    def test_reports(self):
        rows = [Transaction(date(2026, 1, 27), -10, "fees", ""), Transaction(date(2026, 1, 28), -20, "fees", ""),
                Transaction(date(2026, 1, 2), 10000, "salary", "")]
        self.assertEqual(monthly_totals(rows), {"2026-01": (10000, 30)})
        self.assertEqual(category_totals(rows), [("fees", 30)])
        self.assertIs(type(monthly_totals(rows)["2026-01"][1]), int)

    def test_format(self):
        self.assertEqual(format_money(123450), "1,234.50")
        self.assertEqual(format_money(-5), "-0.05")
        self.assertEqual(format_money(0), "0.00")

    def test_no_float_left(self):
        for path in Path("ledger").glob("*.py"):
            self.assertNotIn("float", path.read_text(), str(path))

    def test_cli_output_unchanged(self):
        for command in ("summary", "categories"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main([command, str(HERE / "plain.csv")]), 0)
            self.assertEqual(out.getvalue(), (HERE / "expected_{}.txt".format(command)).read_text(), command)


if __name__ == "__main__":
    unittest.main()

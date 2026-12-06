import contextlib
import io
import unittest
from pathlib import Path

from ledger.cli import main
from ledger.parse import ParseError, parse_amount, parse_line, read_file


class HiddenFixTests(unittest.TestCase):
    def test_quoted_description(self):
        t = parse_line('2026-02-11,(120.00),dining,"Dinner with Sam, Alex"', 1)
        self.assertEqual(t.description, "Dinner with Sam, Alex")
        self.assertAlmostEqual(t.amount, -120.0)

    def test_quoted_amount_with_separator(self):
        t = parse_line('2026-03-15,"(1,200.00)",travel,"Flights, Lisbon"', 1)
        self.assertAlmostEqual(t.amount, -1200.0)
        self.assertEqual(t.category, "travel")

    def test_thousands_separator(self):
        self.assertAlmostEqual(parse_amount("1,234.56"), 1234.56)

    def test_wrong_field_count_still_rejected(self):
        with self.assertRaises(ParseError):
            parse_line("2026-01-02,1,misc", 1)
        with self.assertRaises(ParseError):
            parse_line("2026-01-02,1,misc,a,b", 1)

    def test_sample_file(self):
        self.assertEqual(len(read_file("data/sample.csv")), 19)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["summary", "data/sample.csv"]), 0)
        march = [line for line in out.getvalue().splitlines() if line.startswith("2026-03")]
        self.assertEqual(len(march), 1)
        self.assertIn("2,729.24", march[0])

    def test_regression_tests_added(self):
        found = unittest.defaultTestLoader.discover("tests", top_level_dir=".").countTestCases()
        self.assertGreater(found, 7, "no new tests were added under tests/")


if __name__ == "__main__":
    unittest.main()

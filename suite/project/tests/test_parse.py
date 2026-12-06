import unittest
from datetime import date

from ledger.parse import ParseError, parse_amount, parse_line, parse_lines


class ParseTests(unittest.TestCase):
    def test_amounts(self):
        self.assertEqual(parse_amount("12.50"), 12.5)
        self.assertEqual(parse_amount("(12.50)"), -12.5)
        self.assertEqual(parse_amount("$3"), 3.0)

    def test_line(self):
        t = parse_line("2026-01-05,(62.18),Groceries,Corner shop", 2)
        self.assertEqual(t.day, date(2026, 1, 5))
        self.assertEqual(t.category, "groceries")
        self.assertTrue(t.is_expense)

    def test_header_and_blank_lines_skipped(self):
        rows = parse_lines(["date,amount,category,description\n", "\n", "2026-01-02,10,misc,x\n"])
        self.assertEqual(len(rows), 1)

    def test_bad_date(self):
        with self.assertRaises(ParseError):
            parse_line("2026-13-01,1,misc,x", 1)


if __name__ == "__main__":
    unittest.main()

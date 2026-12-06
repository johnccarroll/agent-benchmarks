import unittest
from datetime import date

from ledger.models import Transaction
from ledger.report import category_totals, format_money, monthly_totals


def t(day, amount, category="misc"):
    return Transaction(date.fromisoformat(day), amount, category, "")


class ReportTests(unittest.TestCase):
    def test_monthly(self):
        rows = monthly_totals([t("2026-01-02", 100.0), t("2026-01-03", -40.0), t("2026-02-01", -5.0)])
        self.assertEqual(rows, {"2026-01": (100.0, 40.0), "2026-02": (0.0, 5.0)})

    def test_categories_sorted(self):
        rows = category_totals([t("2026-01-02", -5.0, "b"), t("2026-01-02", -5.0, "a"), t("2026-01-02", -9.0, "c")])
        self.assertEqual(rows, [("c", 9.0), ("a", 5.0), ("b", 5.0)])

    def test_format(self):
        self.assertEqual(format_money(1234.5), "1,234.50")


if __name__ == "__main__":
    unittest.main()

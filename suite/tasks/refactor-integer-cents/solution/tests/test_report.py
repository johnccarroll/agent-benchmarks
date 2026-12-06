import unittest
from datetime import date

from ledger.models import Transaction
from ledger.report import category_totals, format_money, monthly_totals


def t(day, amount, category="misc"):
    return Transaction(date.fromisoformat(day), amount, category, "")


class ReportTests(unittest.TestCase):
    def test_monthly(self):
        rows = monthly_totals([t("2026-01-02", 10000), t("2026-01-03", -4000), t("2026-02-01", -500)])
        self.assertEqual(rows, {"2026-01": (10000, 4000), "2026-02": (0, 500)})

    def test_categories_sorted(self):
        rows = category_totals([t("2026-01-02", -500, "b"), t("2026-01-02", -500, "a"), t("2026-01-02", -900, "c")])
        self.assertEqual(rows, [("c", 900), ("a", 500), ("b", 500)])

    def test_format(self):
        self.assertEqual(format_money(123450), "1,234.50")


if __name__ == "__main__":
    unittest.main()

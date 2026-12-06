import unittest
from datetime import date

from ledger.budget import over_budget
from ledger.models import Transaction


class BudgetTests(unittest.TestCase):
    def test_over(self):
        rows = over_budget([Transaction(date(2026, 1, 1), -20.0, "food", "")], {"Food": 10})
        self.assertEqual(rows, [("2026-01", "food", 20.0, 10.0)])

import unittest

from ledger.parse import parse_line


class QuotedTests(unittest.TestCase):
    def test_quoted_fields(self):
        t = parse_line('2026-03-15,"(1,200.00)",travel,"Flights, Lisbon"', 1)
        self.assertEqual((t.amount, t.description), (-1200.0, "Flights, Lisbon"))

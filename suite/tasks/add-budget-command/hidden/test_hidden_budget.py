import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from ledger.cli import main
from ledger.models import Transaction

CSV = """date,amount,category,description
2026-01-03,(100.00),Groceries,a
2026-01-09,(80.50),groceries,b
2026-01-10,(30.00),dining,c
2026-01-11,(500.00),travel,d
2026-02-03,(90.00),groceries,e
2026-02-04,(150.25),dining,f
2026-02-05,2000.00,salary,g
"""


def t(day, amount, category):
    return Transaction(date.fromisoformat(day), amount, category, "")


class HiddenBudgetTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.csv = Path(self.dir.name, "t.csv")
        self.csv.write_text(CSV)

    def tearDown(self):
        self.dir.cleanup()

    def limits(self, data):
        path = Path(self.dir.name, "limits.json")
        path.write_text(json.dumps(data))
        return str(path)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_function(self):
        from ledger.budget import over_budget
        rows = over_budget(
            [t("2026-02-04", -150.25, "dining"), t("2026-01-03", -100.0, "groceries"),
             t("2026-01-09", -80.5, "groceries"), t("2026-01-10", -30.0, "dining"),
             t("2026-01-11", -500.0, "travel"), t("2026-02-03", -90.0, "groceries")],
            {"Groceries": 150, "dining": 100})
        self.assertEqual([tuple(r) for r in rows],
                         [("2026-01", "groceries", 180.5, 150.0), ("2026-02", "dining", 150.25, 100.0)])

    def test_command_over(self):
        code, out, _ = self.run_cli("budget", str(self.csv), self.limits({"groceries": 150, "DINING": 100}))
        self.assertEqual(code, 1)
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        for needle in ("2026-01", "groceries", "180.50", "150.00"):
            self.assertIn(needle, lines[0])
        for needle in ("2026-02", "dining", "150.25", "100.00"):
            self.assertIn(needle, lines[1])

    def test_command_within(self):
        code, out, _ = self.run_cli("budget", str(self.csv), self.limits({"groceries": 1000}))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "all within budget")

    def test_bad_limits(self):
        bad = Path(self.dir.name, "bad.json")
        bad.write_text("{not json")
        code, _, err = self.run_cli("budget", str(self.csv), str(bad))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))
        code, _, err = self.run_cli("budget", str(self.csv), str(Path(self.dir.name, "missing.json")))
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_tests_added(self):
        found = unittest.defaultTestLoader.discover("tests", top_level_dir=".").countTestCases()
        self.assertGreater(found, 7, "no new tests were added under tests/")


if __name__ == "__main__":
    unittest.main()

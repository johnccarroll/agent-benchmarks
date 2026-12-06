"""Command line: python3 -m ledger <command> FILE"""
import argparse
import sys
from typing import List, Optional

from ledger.parse import ParseError, read_file
from ledger.report import category_totals, format_money, monthly_totals


def cmd_summary(args: argparse.Namespace) -> int:
    rows = monthly_totals(read_file(args.file))
    print("{:<8} {:>12} {:>12} {:>12}".format("month", "income", "expenses", "net"))
    for month, (income, expenses) in rows.items():
        print("{:<8} {:>12} {:>12} {:>12}".format(
            month, format_money(income), format_money(expenses), format_money(income - expenses)))
    return 0


def cmd_categories(args: argparse.Namespace) -> int:
    for category, total in category_totals(read_file(args.file)):
        print("{:<16} {:>12}".format(category, format_money(total)))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="ledger")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("summary", cmd_summary), ("categories", cmd_categories)):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.set_defaults(func=func)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ParseError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2

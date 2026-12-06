"""Read the bank's CSV export: date,amount,category,description."""
from datetime import date
from typing import Iterable, List

from ledger.models import Transaction


class ParseError(ValueError):
    pass


def parse_amount(text: str) -> int:
    text = text.strip().replace("$", "")
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    whole, _, frac = text.partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()) or len(frac) > 2:
        raise ParseError("bad amount {!r}".format(text))
    value = int(whole) * 100 + int(frac.ljust(2, "0") or 0)
    return -value if negative else value


def parse_line(line: str, number: int) -> Transaction:
    fields = line.rstrip("\n").split(",")
    if len(fields) != 4:
        raise ParseError("line {}: expected 4 fields, got {}".format(number, len(fields)))
    day, amount, category, description = fields
    try:
        parsed_day = date.fromisoformat(day.strip())
    except ValueError:
        raise ParseError("line {}: bad date {!r}".format(number, day))
    try:
        parsed_amount = parse_amount(amount)
    except ValueError:
        raise ParseError("line {}: bad amount {!r}".format(number, amount))
    return Transaction(parsed_day, parsed_amount, category.strip().lower(), description.strip())


def parse_lines(lines: Iterable[str]) -> List[Transaction]:
    rows = []
    for number, line in enumerate(lines, 1):
        if number == 1 and line.lower().startswith("date,"):
            continue
        if not line.strip():
            continue
        rows.append(parse_line(line, number))
    return rows


def read_file(path: str) -> List[Transaction]:
    with open(path, encoding="utf-8") as fh:
        return parse_lines(fh)

"""Totals by month and by category."""
from collections import defaultdict
from typing import Dict, List, Tuple

from ledger.models import Transaction


def monthly_totals(transactions: List[Transaction]) -> Dict[str, Tuple[int, int]]:
    """Return {month: (income, expenses)}; expenses are reported as a positive number."""
    totals: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
    for t in transactions:
        if t.is_expense:
            totals[t.month][1] += -t.amount_cents
        else:
            totals[t.month][0] += t.amount_cents
    return {month: (v[0], v[1]) for month, v in sorted(totals.items())}


def category_totals(transactions: List[Transaction]) -> List[Tuple[str, int]]:
    """Expense totals per category, largest first, ties by name."""
    totals: Dict[str, int] = defaultdict(int)
    for t in transactions:
        if t.is_expense:
            totals[t.category] += -t.amount_cents
    return sorted(((c, v) for c, v in totals.items()), key=lambda cv: (-cv[1], cv[0]))


def format_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return "{}{:,}.{:02d}".format(sign, whole, frac)

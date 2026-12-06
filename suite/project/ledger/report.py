"""Totals by month and by category."""
from collections import defaultdict
from typing import Dict, List, Tuple

from ledger.models import Transaction


def monthly_totals(transactions: List[Transaction]) -> Dict[str, Tuple[float, float]]:
    """Return {month: (income, expenses)}; expenses are reported as a positive number."""
    totals: Dict[str, List[float]] = defaultdict(lambda: [0.0, 0.0])
    for t in transactions:
        if t.is_expense:
            totals[t.month][1] += -t.amount
        else:
            totals[t.month][0] += t.amount
    return {month: (round(v[0], 2), round(v[1], 2)) for month, v in sorted(totals.items())}


def category_totals(transactions: List[Transaction]) -> List[Tuple[str, float]]:
    """Expense totals per category, largest first, ties by name."""
    totals: Dict[str, float] = defaultdict(float)
    for t in transactions:
        if t.is_expense:
            totals[t.category] += -t.amount
    return sorted(((c, round(v, 2)) for c, v in totals.items()), key=lambda cv: (-cv[1], cv[0]))


def format_money(value: float) -> str:
    return "{:,.2f}".format(value)

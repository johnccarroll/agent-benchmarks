from collections import defaultdict
from typing import Dict, List, Tuple

from ledger.models import Transaction


def over_budget(transactions: List[Transaction], limits: Dict[str, float]) -> List[Tuple[str, str, float, float]]:
    wanted = {k.lower(): float(v) for k, v in limits.items()}
    spent: Dict[Tuple[str, str], float] = defaultdict(float)
    for t in transactions:
        if t.is_expense and t.category.lower() in wanted:
            spent[(t.month, t.category.lower())] += -t.amount
    return [(m, c, round(v, 2), round(wanted[c], 2)) for (m, c), v in sorted(spent.items())
            if round(v, 2) > wanted[c]]

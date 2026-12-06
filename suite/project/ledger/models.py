from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Transaction:
    day: date
    amount: float
    category: str
    description: str

    @property
    def month(self) -> str:
        return self.day.strftime("%Y-%m")

    @property
    def is_expense(self) -> bool:
        return self.amount < 0

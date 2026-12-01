def parse_int(text: str) -> int:
  return int(text.replace(",", ""))


def parse_percent(text: str) -> float:
  return float(text.rstrip("%")) / 100


def _parse_sign(text: str) -> int:
  return -1 if text.startswith("-") else 1


def clamp(value: float, low: float, high: float) -> float:
  return max(low, min(high, value))

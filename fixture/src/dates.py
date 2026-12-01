from datetime import date


def parse_iso_date(text: str) -> date:
  year, month, day = (int(part) for part in text.split("-"))
  return date(year, month, day)


def parse_us_date(text: str) -> date:
  month, day, year = (int(part) for part in text.split("/"))
  return date(year, month, day)


def format_date(value: date) -> str:
  return value.isoformat()

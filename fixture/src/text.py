from typing import Dict, List


def parse_csv_line(line: str) -> List[str]:
  return [cell.strip() for cell in line.split(",")]


def parse_key_value(line: str) -> Dict[str, str]:
  key, _, value = line.partition("=")
  return {key.strip(): value.strip()}


def parser_for(kind: str):
  return {"csv": parse_csv_line, "kv": parse_key_value}[kind]


def reparse_line(line: str) -> List[str]:
  return parse_csv_line(line.lower())

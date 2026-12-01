RETRY_LIMIT = 4
TIMEOUT_SECONDS = 30


def parse_bool(text: str) -> bool:
  return text.strip().lower() in {"1", "true", "yes", "on"}


def load_defaults() -> dict:
  return {"retry_limit": RETRY_LIMIT, "timeout": TIMEOUT_SECONDS}

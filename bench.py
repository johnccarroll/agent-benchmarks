#!/usr/bin/env python3
"""bench: read-only latency analyser for Claude Code session transcripts.

Standard library only. Makes no network calls. Never writes prompt or response
text, paths, or identifiers: every output value is a number, a boolean, or a
string drawn from a fixed allow-list (see the SAFE_* tables). The one exception
is --internal, which adds request IDs and absolute timestamps and refuses to
write inside a git repository.

The transcript format is internal to Claude Code and undocumented. Everything
here guards on field presence, never on version strings.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import re
import statistics
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA_VERSION = 1
MIN_SESSIONS_FOR_INTERVAL = 5
CACHE_MISS, CACHE_HIT = 0.5, 0.8  # cache-read share thresholds used by diagnose()

# ---------------------------------------------------------------------------
# Output safety: the only ways a value read from a transcript can reach output.
# ---------------------------------------------------------------------------

SAFE_EFFORT = {"low", "medium", "high", "xhigh", "max"}
SAFE_SPEED = {"standard", "fast"}
SAFE_SERVICE_TIER = {"standard", "priority", "batch", "flex", "default", "auto"}
SAFE_ENTRYPOINT = {"claude-desktop", "cli", "sdk-cli", "sdk-ts", "sdk-py", "claude-vscode"}
SAFE_CACHE_TTL = {"5m", "1h", "none"}
SAFE_STOP_REASON = {"end_turn", "tool_use", "max_tokens", "stop_sequence", "pause_turn", "refusal"}
SAFE_PERMISSION_MODE = {"default", "acceptEdits", "plan", "auto", "bypassPermissions", "dontAsk"}
SAFE_PROMPT_SOURCE = {"sdk", "system", "user", "cli"}
SAFE_BLOCK = {"thinking", "redacted_thinking", "text", "tool_use", "server_tool_use"}
SAFE_GEO = {"global", "us", "eu", "not_available"}

_MODEL_RE = re.compile(r"^(claude|anthropic|(us|eu|apac|global)\.anthropic)[a-z0-9.:@\-]{0,60}$")
_VERSION_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,5}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")


def safe_enum(value: Any, allowed: set) -> Optional[str]:
  if value is None:
    return None
  return value if isinstance(value, str) and value in allowed else "other"


def safe_model(value: Any) -> Optional[str]:
  """Model IDs are emitted only when they look like a public Anthropic model ID.

  A gateway alias (which could reveal an internal name) becomes "other".
  """
  if value is None:
    return None
  return value if isinstance(value, str) and _MODEL_RE.match(value) else "other"


def safe_version(value: Any) -> Optional[str]:
  if value is None:
    return None
  return value if isinstance(value, str) and _VERSION_RE.match(value) else "other"


def safe_int(value: Any) -> Optional[int]:
  return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def safe_id(value: Any) -> Optional[str]:
  """Internal mode only."""
  return value if isinstance(value, str) and _ID_RE.match(value) else None


def r3(value: Optional[float]) -> Optional[float]:
  return None if value is None else round(value, 3)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def parse_ts(value: Any) -> Optional[float]:
  if not isinstance(value, str):
    return None
  try:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
  except ValueError:
    return None
  if dt.tzinfo is None:
    dt = dt.replace(tzinfo=timezone.utc)
  return dt.timestamp()


def load_entries(path: Path) -> List[Dict[str, Any]]:
  entries = []
  with path.open("r", encoding="utf-8", errors="replace") as fh:
    for line in fh:
      line = line.strip()
      if not line.startswith("{"):
        continue
      try:
        obj = json.loads(line)
      except ValueError:
        continue
      if isinstance(obj, dict):
        entries.append(obj)
  return entries


def _content_kinds(entry: Dict[str, Any]) -> List[str]:
  msg = entry.get("message")
  content = msg.get("content") if isinstance(msg, dict) else None
  if isinstance(content, list):
    return [c.get("type") for c in content if isinstance(c, dict) and isinstance(c.get("type"), str)]
  return ["string"] if isinstance(content, str) else []


def _text_of(entry: Dict[str, Any]) -> str:
  """In-memory only: used for hash and pattern checks, never emitted."""
  msg = entry.get("message")
  content = msg.get("content") if isinstance(msg, dict) else None
  if isinstance(content, str):
    return content
  if isinstance(content, list):
    return "\n".join(c.get("text", "") for c in content
                     if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str))
  return ""


def is_prompt(entry: Dict[str, Any]) -> bool:
  if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
    return False
  if "toolUseResult" in entry or "tool_result" in _content_kinds(entry):
    return False
  return True


def is_model_reply(entry: Dict[str, Any]) -> bool:
  """A main-thread reply that came from the API, not one Claude Code wrote locally."""
  if entry.get("type") != "assistant" or entry.get("isSidechain"):
    return False
  msg = entry.get("message")
  return not (isinstance(msg, dict) and msg.get("model") == "<synthetic>")


def is_tool_result(entry: Dict[str, Any]) -> bool:
  return (entry.get("type") == "user" and not entry.get("isSidechain")
          and ("toolUseResult" in entry or "tool_result" in _content_kinds(entry)))


# ---------------------------------------------------------------------------
# Capability probe
# ---------------------------------------------------------------------------

def capabilities(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
  assistants = [e for e in entries if is_model_reply(e)]
  api = [e for e in entries if e.get("type") == "api-request"]

  def share(pred) -> float:
    return round(sum(1 for e in assistants if pred(e)) / len(assistants), 3) if assistants else 0.0

  def usage(e: Dict[str, Any]) -> Dict[str, Any]:
    msg = e.get("message")
    u = msg.get("usage") if isinstance(msg, dict) else None
    return u if isinstance(u, dict) else {}

  caps = {
    "assistant_entries": len(assistants),
    "api_request_entries": len(api),
    "assistant_with_timestamp": share(lambda e: parse_ts(e.get("timestamp")) is not None),
    "assistant_with_usage": share(lambda e: bool(usage(e))),
    "assistant_with_request_ref": share(lambda e: isinstance(e.get("requestRef"), str)),
    "assistant_with_cache_ttl_requested": share(lambda e: e.get("promptCacheRequested") is not None),
    "assistant_with_cache_write_split": share(lambda e: isinstance(usage(e).get("cache_creation"), dict)),
    "assistant_with_stream_duration": share(
      lambda e: e.get("thinkingDurationMs") is not None or e.get("toolInputStreamMs") is not None),
    "assistant_with_effort": share(lambda e: e.get("effort") is not None),
    "assistant_with_request_id": share(lambda e: e.get("requestId") is not None),
  }
  if api and caps["assistant_with_request_ref"] >= 0.9 and caps["assistant_with_usage"] >= 0.9:
    tier = "A"
  elif assistants and caps["assistant_with_usage"] >= 0.9 and caps["assistant_with_timestamp"] >= 0.9:
    tier = "B"
  else:
    tier = "C"
  caps["metric_tier"] = tier
  return caps


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def _usage_tokens(usage: Dict[str, Any]) -> Dict[str, Optional[int]]:
  split = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
  details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
  out = safe_int(usage.get("output_tokens"))
  thinking = safe_int(details.get("thinking_tokens"))
  return {
    "input_uncached_tokens": safe_int(usage.get("input_tokens")),
    "cache_read_tokens": safe_int(usage.get("cache_read_input_tokens")),
    "cache_write_tokens": safe_int(usage.get("cache_creation_input_tokens")),
    "cache_write_5m_tokens": safe_int(split.get("ephemeral_5m_input_tokens")),
    "cache_write_1h_tokens": safe_int(split.get("ephemeral_1h_input_tokens")),
    "output_tokens": out,
    "output_thinking_tokens": thinking,
    "output_visible_tokens": (out - thinking) if out is not None and thinking is not None else None,
  }


def _cache_read_share(tok: Dict[str, Optional[int]]) -> Optional[float]:
  parts = [tok.get("input_uncached_tokens"), tok.get("cache_read_tokens"), tok.get("cache_write_tokens")]
  if any(p is None for p in parts):
    return None
  total = sum(parts)  # type: ignore[arg-type]
  return round(tok["cache_read_tokens"] / total, 4) if total else None  # type: ignore[operator]


def build_requests(entries: List[Dict[str, Any]], tier: str) -> List[Dict[str, Any]]:
  """One row per model response on the main thread, with private fields prefixed '_'."""
  assistants = [e for e in entries if is_model_reply(e) and parse_ts(e.get("timestamp")) is not None]
  triggers = sorted(
    (parse_ts(e.get("timestamp")), "prompt" if is_prompt(e) else "tool_result")
    for e in entries
    if (is_prompt(e) or is_tool_result(e)) and parse_ts(e.get("timestamp")) is not None)

  groups: Dict[str, List[Dict[str, Any]]] = {}
  send_ts: Dict[str, Optional[float]] = {}
  digest: Dict[str, Any] = {}
  unanswered = 0

  if tier == "A":
    for e in entries:
      if e.get("type") == "api-request" and isinstance(e.get("id"), str):
        groups[e["id"]] = []
        send_ts[e["id"]] = parse_ts(e.get("timestamp"))
        digest[e["id"]] = e.get("requestDigest")
    for a in assistants:
      ref = a.get("requestRef")
      if ref in groups:
        groups[ref].append(a)
    unanswered = sum(1 for blocks in groups.values() if not blocks)
  else:
    for a in assistants:
      msg = a.get("message") if isinstance(a.get("message"), dict) else {}
      key = msg.get("id") if isinstance(msg.get("id"), str) else a.get("uuid")
      groups.setdefault(key, []).append(a)

  rows = []
  for key, blocks in groups.items():
    if not blocks:
      continue
    blocks.sort(key=lambda b: parse_ts(b.get("timestamp")))
    first, last = blocks[0], blocks[-1]
    t_first, t_last = parse_ts(first["timestamp"]), parse_ts(last["timestamp"])
    prior = [t for t in triggers if t[0] <= t_first]
    trigger_ts, trigger_kind = prior[-1] if prior else (None, None)
    sent = send_ts.get(key) if tier == "A" else trigger_ts
    msg = last.get("message") if isinstance(last.get("message"), dict) else {}
    usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
    tok = _usage_tokens(usage)

    stream_ms = first.get("thinkingDurationMs")
    if stream_ms is None:
      stream_ms = first.get("toolInputStreamMs")
    pre_gen = None
    if sent is not None and isinstance(stream_ms, (int, float)):
      candidate = t_first - stream_ms / 1000.0 - sent
      pre_gen = candidate if candidate >= 0 else None
    duration = (t_last - sent) if sent is not None else None
    gen_time = (duration - pre_gen) if duration is not None and pre_gen is not None else None
    out_tokens = tok["output_tokens"]
    tps = (out_tokens / gen_time) if out_tokens and gen_time and gen_time > 0.05 else None

    rows.append({
      "_key": key, "_sent": sent, "_first": t_first, "_last": t_last,
      "_digest": digest.get(key), "_request_id": last.get("requestId"), "_message_id": msg.get("id"),
      "trigger": trigger_kind,
      "pre_send_s": r3(sent - trigger_ts) if tier == "A" and sent is not None and trigger_ts is not None else None,
      "pre_generation_proxy_s": r3(pre_gen),
      "time_to_first_block_s": r3(t_first - sent) if sent is not None else None,
      "duration_s": r3(duration),
      "output_tokens_per_s": r3(tps),
      "first_block": safe_enum((_content_kinds(first) or [None])[0], SAFE_BLOCK),
      "blocks": len(blocks),
      "stop_reason": safe_enum(msg.get("stop_reason"), SAFE_STOP_REASON),
      "model_requested": safe_model(last.get("requestedModel")),
      "model_responding": safe_model(msg.get("model")),
      "effort": safe_enum(last.get("effort"), SAFE_EFFORT),
      "speed": safe_enum(usage.get("speed"), SAFE_SPEED),
      "service_tier": safe_enum(usage.get("service_tier"), SAFE_SERVICE_TIER),
      "inference_geo": safe_enum(usage.get("inference_geo"), SAFE_GEO),
      "cache_ttl_requested": safe_enum(last.get("promptCacheRequested"), SAFE_CACHE_TTL),
      "cache_read_share": _cache_read_share(tok),
      **tok,
    })
  rows.sort(key=lambda r: r["_first"])
  if rows:
    rows[0]["_unanswered_total"] = unanswered
  return rows


def load_protocol(path: Optional[Path]) -> List[Dict[str, Any]]:
  if path is None:
    return []
  data = json.loads(path.read_text(encoding="utf-8"))
  base = path.parent
  turns = []
  for t in data.get("turns", []):
    prompt_file = base / t["prompt_file"]
    turns.append({
      "task_id": t["task_id"], "cell_id": t["cell_id"],
      "gap_min_s": t.get("gap_min_s"), "gap_max_s": t.get("gap_max_s"),
      "expect": re.compile(t["expect"]) if t.get("expect") else None,
      "prompt_sha": _norm_sha(prompt_file.read_text(encoding="utf-8")),
    })
  return turns


def _norm_sha(text: str) -> str:
  return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def build_turns(entries: List[Dict[str, Any]], requests: List[Dict[str, Any]],
                protocol: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
  timed = sorted((e for e in entries if parse_ts(e.get("timestamp")) is not None and not e.get("isSidechain")),
                 key=lambda e: parse_ts(e["timestamp"]))
  prompts = [e for e in timed if is_prompt(e)]
  turns = []
  prev_end: Optional[float] = None
  human_idx = 0
  for i, p in enumerate(prompts):
    start = parse_ts(p["timestamp"])
    nxt = parse_ts(prompts[i + 1]["timestamp"]) if i + 1 < len(prompts) else float("inf")
    reqs = [r for r in requests if start <= r["_first"] < nxt]
    span = [e for e in timed if start <= parse_ts(e["timestamp"]) < nxt
            and e.get("type") in ("user", "assistant", "api-request")]
    stamps = [parse_ts(e["timestamp"]) for e in span]
    end = reqs[-1]["_last"] if reqs else None
    stamps = [s for s in stamps if end is None or s <= end]
    longest_gap = max((b - a for a, b in zip(stamps, stamps[1:])), default=None)
    source = safe_enum(p.get("promptSource"), SAFE_PROMPT_SOURCE)
    is_human = source != "system"

    row: Dict[str, Any] = {
      "turn": i + 1,
      "prompt_source": source,
      "permission_mode": safe_enum(p.get("permissionMode"), SAFE_PERMISSION_MODE),
      "idle_gap_before_s": r3(start - prev_end) if prev_end is not None else None,
      "wall_s": r3(end - start) if end is not None else None,
      "time_to_first_block_s": r3(reqs[0]["_first"] - start) if reqs else None,
      "client_before_first_send_s": r3(reqs[0]["_sent"] - start) if reqs and reqs[0]["_sent"] is not None else None,
      "model_s": r3(sum(r["duration_s"] or 0 for r in reqs)) if reqs else None,
      "tool_gap_s": r3(sum(max(0.0, b["_sent"] - a["_last"]) for a, b in zip(reqs, reqs[1:])
                           if b["_sent"] is not None)) if reqs else None,
      "longest_gap_s": r3(longest_gap),
      "requests": len(reqs),
      "output_tokens": sum(r["output_tokens"] or 0 for r in reqs),
      "first_request_input_tokens": _total_input(reqs[0]) if reqs else None,
      "first_request_cache_read_share": reqs[0]["cache_read_share"] if reqs else None,
      "first_request_cache_write_5m_tokens": reqs[0]["cache_write_5m_tokens"] if reqs else None,
      "first_request_cache_write_1h_tokens": reqs[0]["cache_write_1h_tokens"] if reqs else None,
      "task_id": None, "cell_id": None, "gap_ok": None, "prompt_match": None, "passed": None,
    }
    if is_human and human_idx < len(protocol):
      spec = protocol[human_idx]
      gap = row["idle_gap_before_s"]
      row["task_id"], row["cell_id"] = spec["task_id"], spec["cell_id"]
      if spec["gap_min_s"] is not None or spec["gap_max_s"] is not None:
        row["gap_ok"] = gap is not None and (spec["gap_min_s"] or 0) <= gap <= (spec["gap_max_s"] or float("inf"))
      row["prompt_match"] = _norm_sha(_text_of(p)) == spec["prompt_sha"]
      if spec["expect"] is not None:
        final = [e for e in span if is_model_reply(e) and "text" in _content_kinds(e)]
        row["passed"] = bool(final) and bool(spec["expect"].search(_text_of(final[-1])))
    if is_human:
      human_idx += 1
    for r in reqs:
      r["turn"] = i + 1
    if end is not None:
      prev_end = end
    turns.append(row)
  return turns


def _total_input(req: Dict[str, Any]) -> Optional[int]:
  parts = [req.get("input_uncached_tokens"), req.get("cache_read_tokens"), req.get("cache_write_tokens")]
  return None if any(p is None for p in parts) else sum(parts)  # type: ignore[arg-type]


def _most_common(values: Iterable[Any]) -> Any:
  vals = [v for v in values if v is not None]
  return max(set(vals), key=vals.count) if vals else None


def analyse(path: Path, arm: str, config_label: str, block_id: str,
            protocol_path: Optional[Path], internal: bool) -> Dict[str, Any]:
  entries = load_entries(path)
  caps = capabilities(entries)
  tier = caps["metric_tier"]
  run_id = uuid.uuid4().hex[:12]
  requests = build_requests(entries, tier) if tier in ("A", "B") else []
  turns = build_turns(entries, requests, load_protocol(protocol_path)) if requests else []

  digests = [r["_digest"] for r in requests if r.get("_digest")]
  versioned = [e for e in entries if e.get("version") is not None]
  session = {
    "schema_version": SCHEMA_VERSION, "run_id": run_id,
    "arm": arm, "config_label": config_label, "block_id": block_id,
    "agent": "claude-code", "source_channel": "transcript", "metric_tier": tier,
    "entrypoint": safe_enum(_most_common(e.get("entrypoint") for e in entries), SAFE_ENTRYPOINT),
    "engine_version": safe_version(_most_common(e.get("version") for e in versioned)),
    "model_requested": _most_common(r["model_requested"] for r in requests),
    "model_responding": _most_common(r["model_responding"] for r in requests),
    "effort": _most_common(r["effort"] for r in requests),
    "speed": _most_common(r["speed"] for r in requests),
    "cache_ttl_requested": _most_common(r["cache_ttl_requested"] for r in requests),
    "turns": len(turns), "requests": len(requests),
    "requests_unanswered": requests[0].get("_unanswered_total", 0) if requests else 0,
    "request_digest_repeats": len(digests) - len(set(digests)),
    "api_error_messages": sum(1 for e in entries if e.get("type") == "assistant" and e.get("isApiErrorMessage")),
    "first_request_input_tokens": _total_input(requests[0]) if requests else None,
    "analyzer": {"os": platform.system(), "arch": platform.machine(), "cpus": os.cpu_count(),
                 "python": platform.python_version()},
    "capabilities": caps,
  }
  if tier == "B":
    session["note"] = "tier B: request send time approximated by the preceding user entry"

  req_rows = []
  for n, r in enumerate(requests, 1):
    row = {"run_id": run_id, "request": n}
    row.update({k: v for k, v in r.items() if not k.startswith("_")})
    if internal:
      row["request_id"] = safe_id(r.get("_request_id"))
      row["message_id"] = safe_id(r.get("_message_id"))
      row["sent_at_epoch_s"] = r3(r.get("_sent"))
    req_rows.append(row)
  turn_rows = [dict({"run_id": run_id}, **t) for t in turns]
  return {"session": session, "turns": turn_rows, "requests": req_rows}


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _in_git_tree(path: Path) -> bool:
  path = path.resolve()
  return any((p / ".git").exists() for p in [path, *path.parents])


def _append_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
  with path.open("a", encoding="utf-8") as fh:
    for row in rows:
      fh.write(json.dumps(row, sort_keys=True) + "\n")


def cmd_probe(args: argparse.Namespace) -> int:
  entries = load_entries(Path(args.transcript))
  caps = capabilities(entries)
  versioned = [e for e in entries if e.get("version") is not None]
  caps["entrypoint"] = safe_enum(_most_common(e.get("entrypoint") for e in entries), SAFE_ENTRYPOINT)
  caps["engine_version"] = safe_version(_most_common(e.get("version") for e in versioned))
  print(json.dumps(caps, indent=2, sort_keys=True))
  if caps["metric_tier"] in ("A", "B"):
    requests = build_requests(entries, caps["metric_tier"])
    print("\nturn  idle_gap_s  ttl   cache_read_share  write_5m  write_1h  first_block_s")
    for t in build_turns(entries, requests, []):
      first = next((r for r in requests if r.get("turn") == t["turn"]), {})
      print("{:>4}  {:>10}  {:<4}  {:>16}  {:>8}  {:>8}  {:>13}".format(
        t["turn"], _fmt(t["idle_gap_before_s"]), str(first.get("cache_ttl_requested")),
        _fmt(t["first_request_cache_read_share"]), _fmt(t["first_request_cache_write_5m_tokens"]),
        _fmt(t["first_request_cache_write_1h_tokens"]), _fmt(t["time_to_first_block_s"])))
  return 0


def cmd_analyze(args: argparse.Namespace) -> int:
  out = Path(args.out)
  if args.internal and _in_git_tree(out):
    print("refusing: --internal output must not be written inside a git repository", file=sys.stderr)
    return 2
  result = analyse(Path(args.transcript), args.arm, args.config_label, args.block,
                   Path(args.protocol) if args.protocol else None, args.internal)
  out.mkdir(parents=True, exist_ok=True)
  _append_jsonl(out / "sessions.jsonl", [result["session"]])
  _append_jsonl(out / "turns.jsonl", result["turns"])
  _append_jsonl(out / "requests.jsonl", result["requests"])
  s = result["session"]
  print("run {run_id}: arm={arm} tier={metric_tier} turns={turns} requests={requests}".format(**s))
  return 0


def cmd_find(args: argparse.Namespace) -> int:
  """Print the newest transcript for a working directory (the folder the session ran in)."""
  root = Path(args.projects_dir).expanduser()
  slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path(args.cwd).expanduser().resolve()))
  files = sorted((root / slug).glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
  if not files:
    print("no transcript found under {}".format(root / slug), file=sys.stderr)
    return 1
  print(files[0])
  return 0


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
  if not path.exists():
    return []
  return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _fmt(value: Any) -> str:
  if value is None:
    return "-"
  if isinstance(value, float):
    return "{:.2f}".format(value)
  return str(value)


def _median(values: Iterable[Optional[float]]) -> Optional[float]:
  vals = [v for v in values if v is not None]
  return statistics.median(vals) if vals else None


REPORT_ROWS: List[Tuple[str, str, str]] = [
  ("Client before first send (s)", "turns", "client_before_first_send_s"),
  ("Time before generation, proxy (s)", "requests", "pre_generation_proxy_s"),
  ("Output speed (tokens/s)", "requests", "output_tokens_per_s"),
  ("Request duration (s)", "requests", "duration_s"),
  ("Tool gap per turn (s)", "turns", "tool_gap_s"),
  ("Turn wall time (s)", "turns", "wall_s"),
  ("Longest silence in a turn (s)", "turns", "longest_gap_s"),
  ("First-request input tokens", "sessions", "first_request_input_tokens"),
]


def _bootstrap_ratio(base: Dict[str, List[float]], other: Dict[str, List[float]],
                     iterations: int = 2000) -> Optional[Tuple[float, float]]:
  """95% interval for median(other) / median(base), resampling whole sessions."""
  if len(base) < MIN_SESSIONS_FOR_INTERVAL or len(other) < MIN_SESSIONS_FOR_INTERVAL:
    return None
  rng = random.Random(0)
  base_runs, other_runs = list(base.values()), list(other.values())
  ratios = []
  for _ in range(iterations):
    b = [v for run in rng.choices(base_runs, k=len(base_runs)) for v in run]
    o = [v for run in rng.choices(other_runs, k=len(other_runs)) for v in run]
    if b and o and statistics.median(b):
      ratios.append(statistics.median(o) / statistics.median(b))
  if len(ratios) < iterations // 2:
    return None
  ratios.sort()
  return ratios[int(0.025 * len(ratios))], ratios[int(0.975 * len(ratios)) - 1]


def diagnose(turns: List[Dict[str, Any]], sessions: List[Dict[str, Any]]) -> List[str]:
  """Map cache-cell signatures to a likely cause. Messages are fixed text, never input."""
  def shares(prefix: str) -> List[float]:
    return [t["first_request_cache_read_share"] for t in turns
            if (t.get("cell_id") or "").startswith(prefix)
            and t.get("first_request_cache_read_share") is not None and t.get("gap_ok") is not False]

  b, c0, c = shares("B-"), shares("C0-"), shares("C-")
  ttl = _most_common(s.get("cache_ttl_requested") for s in sessions)
  out = []
  if ttl:
    out.append("Cache lifetime requested by the client: {}.".format(ttl))
  if b and statistics.median(b) < CACHE_MISS:
    out.append("Follow-ups within a minute mostly miss the cache. Caching is not effective on this path: "
               "cache markers may be stripped, the request prefix may be changing, or the backend "
               "may not cache this model.")
  elif len(b) >= 3 and min(b) < CACHE_MISS and max(b) > CACHE_HIT:
    out.append("Follow-ups within a minute sometimes hit and sometimes miss. This pattern suggests "
               "requests are not routed consistently to the same backend.")
  elif b:
    out.append("Follow-ups within a minute hit the cache: caching works on this path.")
  if b and statistics.median(b) >= CACHE_MISS:
    if c0 and statistics.median(c0) < CACHE_MISS:
      out.append("A 3 to 4 minute idle gap already misses. That is inside a five-minute lifetime, "
                 "so this is not expiry: suspect idle-connection resets or routing.")
    elif c and statistics.median(c) < CACHE_MISS:
      out.append("An 8 minute idle gap misses the cache: a five-minute lifetime is in effect. "
                 "A one-hour lifetime would avoid re-processing the context after short pauses.")
    elif c:
      out.append("An 8 minute idle gap still hits the cache: a lifetime longer than five minutes is in effect.")
  unanswered = sum(s.get("requests_unanswered") or 0 for s in sessions)
  if unanswered:
    out.append("{} request(s) were sent and never answered (failures or retries).".format(unanswered))
  errors = sum(s.get("api_error_messages") or 0 for s in sessions)
  if errors:
    out.append("{} API error(s) were shown to the user.".format(errors))
  off = sum(1 for t in turns if t.get("gap_ok") is False or t.get("prompt_match") is False)
  if off:
    out.append("{} turn(s) were off protocol (gap or prompt mismatch) and are excluded from the "
               "cache reading above where the gap was wrong.".format(off))
  return out


def cmd_report(args: argparse.Namespace) -> int:
  data = {name: [] for name in ("sessions", "turns", "requests")}  # type: Dict[str, List[Dict[str, Any]]]
  for d in args.results:
    for name in data:
      data[name].extend(_read_jsonl(Path(d) / (name + ".jsonl")))
  sessions = [s for s in data["sessions"] if args.arm is None or s["arm"] == args.arm]
  group_of = {s["run_id"]: s[args.by] for s in sessions}
  groups = sorted(set(group_of.values()), key=lambda g: (g != args.baseline, g))
  if not groups:
    print("no sessions found", file=sys.stderr)
    return 1
  rows_of = {name: [r for r in data[name] if r["run_id"] in group_of] for name in ("turns", "requests")}
  rows_of["sessions"] = sessions

  def per_session(table: str, field: str, group: str, cell: Optional[str] = None) -> Dict[str, List[float]]:
    runs = {}  # type: Dict[str, List[float]]
    for r in rows_of[table]:
      if group_of[r["run_id"]] == group and (cell is None or r.get("cell_id") == cell):
        runs.setdefault(r["run_id"], [])
        if r.get(field) is not None:
          runs[r["run_id"]].append(r[field])
    return runs

  def line(label: str, table: str, field: str, cell: Optional[str] = None) -> str:
    runs = [per_session(table, field, g, cell) for g in groups]
    meds = [_median(v for run in r.values() for v in run) for r in runs]
    tail = "-"
    if len(groups) > 1 and meds[0] and meds[-1] is not None:
      tail = "{:.2f}x".format(meds[-1] / meds[0])
      interval = _bootstrap_ratio(runs[0], runs[-1])
      if interval:
        tail += " ({:.2f} to {:.2f})".format(*interval)
    return "| {} | {} | {} |".format(label, " | ".join(_fmt(m) for m in meds), tail)

  n = {g: sum(1 for v in group_of.values() if v == g) for g in groups}
  print("Grouped by {}{}. Medians; sessions per group: {}".format(
    args.by, " within arm " + args.arm if args.arm else "",
    ", ".join("{}={}".format(g, n[g]) for g in groups)))
  if min(n.values()) < MIN_SESSIONS_FOR_INTERVAL:
    print("Fewer than {} sessions in a group: no confidence intervals shown.".format(MIN_SESSIONS_FOR_INTERVAL))
  print()
  ratio_head = "{} / {}".format(groups[-1], groups[0]) if len(groups) > 1 else "ratio"
  print("| Layer | {} | {} |".format(" | ".join(groups), ratio_head))
  print("|---|{}---|".format("---|" * len(groups)))
  for label, table, field in REPORT_ROWS:
    print(line(label, table, field))
  for cell in sorted({t["cell_id"] for t in rows_of["turns"] if t.get("cell_id")}):
    print(line("Cache-read share, cell {}".format(cell), "turns", "first_request_cache_read_share", cell))

  for g in groups:
    g_sessions = [s for s in sessions if s[args.by] == g]
    g_turns = [t for t in rows_of["turns"] if group_of[t["run_id"]] == g]
    print("\n## {}".format(g))
    fingerprint = [("tier", "metric_tier"), ("entrypoint", "entrypoint"), ("engine", "engine_version"),
                   ("model", "model_responding"), ("effort", "effort"), ("speed", "speed"),
                   ("cache lifetime", "cache_ttl_requested")]
    print("Settings observed: " + ", ".join(
      "{}={}".format(name, "/".join(sorted({str(s.get(key)) for s in g_sessions}))) for name, key in fingerprint))
    timed = [t for t in g_turns if t.get("time_to_first_block_s") is not None]
    if timed:
      checked = [t for t in timed if t.get("passed") is not None]
      print("First output after >1 s in {:.0%} of turns, >10 s in {:.0%}; tasks passed {}/{}.".format(
        sum(1 for t in timed if t["time_to_first_block_s"] > 1) / len(timed),
        sum(1 for t in timed if t["time_to_first_block_s"] > 10) / len(timed),
        sum(1 for t in checked if t["passed"]), len(checked)))
    for message in diagnose(g_turns, g_sessions):
      print("- " + message)
  return 0


def main(argv: Optional[List[str]] = None) -> int:
  parser = argparse.ArgumentParser(prog="bench", description=__doc__.split("\n\n")[0])
  sub = parser.add_subparsers(dest="command", required=True)

  p = sub.add_parser("probe", help="report which fields a transcript carries and a per-turn cache summary")
  p.add_argument("transcript")
  p.set_defaults(func=cmd_probe)

  p = sub.add_parser("find", help="print the newest transcript for a session's working directory")
  p.add_argument("cwd")
  p.add_argument("--projects-dir", default="~/.claude/projects")
  p.set_defaults(func=cmd_find)

  p = sub.add_parser("analyze", help="append one session's numbers to sessions/turns/requests.jsonl")
  p.add_argument("transcript")
  p.add_argument("--arm", required=True, help="environment label, e.g. personal-desktop")
  p.add_argument("--config-label", default="as-configured")
  p.add_argument("--block", default="", help="day and time-window label, e.g. d1-am")
  p.add_argument("--protocol", help="protocol JSON mapping turns to tasks and cache cells")
  p.add_argument("--out", required=True, help="results directory (keep outside any git repository)")
  p.add_argument("--internal", action="store_true",
                 help="also write request IDs and absolute timestamps for gateway-log correlation")
  p.set_defaults(func=cmd_analyze)

  p = sub.add_parser("report", help="print the comparison table across arms")
  p.add_argument("results", nargs="+", help="one or more results directories")
  p.add_argument("--by", choices=["arm", "config_label"], default="arm",
                 help="compare environments (arm) or before/after settings (config_label)")
  p.add_argument("--arm", help="only include sessions from this arm (use with --by config_label)")
  p.add_argument("--baseline", default="personal-desktop", help="group shown first and used as the ratio's base")
  p.set_defaults(func=cmd_report)

  args = parser.parse_args(argv)
  return args.func(args)


if __name__ == "__main__":
  sys.exit(main())

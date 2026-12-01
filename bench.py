#!/usr/bin/env python3
"""bench: read-only latency analyser for Claude Code session transcripts.

Standard library only. Makes no network calls and starts no processes. Values
read from a transcript reach the output files only as numbers, booleans, or
strings from a fixed allow-list (the SAFE_* tables). Labels you type on the
command line and IDs from the protocol file are written as given, restricted
to letters, digits, dot, dash and underscore. --internal additionally writes
request IDs and absolute timestamps to a separate file and refuses to write
inside a git repository.

The transcript format is internal to Claude Code and undocumented. Everything
here guards on field presence, never on version strings.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import platform
import random
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

SCHEMA_VERSION = 2
MIN_SESSIONS_FOR_INTERVAL = 5
CACHE_MISS, CACHE_HIT = 0.5, 0.8  # cache-reuse thresholds used by diagnose()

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

_MODEL_RE = re.compile(
  r"(?:(?:us|eu|apac|global)\.)?(?:anthropic\.)?claude-"
  r"(?:fable|mythos|opus|sonnet|haiku|instant|[0-9])[a-z0-9.:@\-]{0,40}")
_VERSION_RE = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,5}")
_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,80}")
_LABEL_RE = re.compile(r"[A-Za-z0-9._\-]{1,40}")
_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def safe_enum(value: Any, allowed: set) -> Optional[str]:
  if value is None:
    return None
  return value if isinstance(value, str) and value in allowed else "other"


def safe_model(value: Any) -> Optional[str]:
  """Emitted only when it has the shape of a public Anthropic model ID; a gateway alias becomes "other"."""
  if value is None:
    return None
  return value if isinstance(value, str) and _MODEL_RE.fullmatch(value) else "other"


def safe_version(value: Any) -> Optional[str]:
  if value is None:
    return None
  return value if isinstance(value, str) and _VERSION_RE.fullmatch(value) else "other"


def safe_int(value: Any) -> Optional[int]:
  if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
    return None
  return int(value)


def safe_id(value: Any) -> Optional[str]:
  """Internal mode only."""
  return value if isinstance(value, str) and _ID_RE.fullmatch(value) else None


def label(value: str) -> str:
  if not _LABEL_RE.fullmatch(value):
    raise argparse.ArgumentTypeError("use 1-40 letters, digits, dot, dash or underscore")
  return value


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
        obj["_ts"] = parse_ts(obj.get("timestamp"))
        entries.append(obj)
  return entries


def _content(entry: Dict[str, Any]) -> Any:
  msg = entry.get("message")
  return msg.get("content") if isinstance(msg, dict) else None


def _content_kinds(entry: Dict[str, Any]) -> List[str]:
  content = _content(entry)
  if isinstance(content, list):
    return [c.get("type") for c in content if isinstance(c, dict) and isinstance(c.get("type"), str)]
  return ["string"] if isinstance(content, str) else []


def _texts(entry: Dict[str, Any]) -> List[str]:
  """In-memory only: used for hash and pattern checks, never emitted."""
  content = _content(entry)
  if isinstance(content, str):
    return [content]
  if isinstance(content, list):
    return [c["text"] for c in content
            if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]
  return []


def _norm_sha(text: str) -> str:
  return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def prompt_hashes(entry: Dict[str, Any]) -> Set[str]:
  """Hashes of each text block, with and without injected reminder blocks."""
  texts = _texts(entry)
  candidates = texts + [_REMINDER_RE.sub("", t) for t in texts] + ["\n".join(texts)]
  return {_norm_sha(t) for t in candidates}


def is_prompt(entry: Dict[str, Any]) -> bool:
  if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
    return False
  return not ("toolUseResult" in entry or "tool_result" in _content_kinds(entry))


def is_tool_result(entry: Dict[str, Any]) -> bool:
  return (entry.get("type") == "user" and not entry.get("isSidechain")
          and ("toolUseResult" in entry or "tool_result" in _content_kinds(entry)))


def is_model_reply(entry: Dict[str, Any]) -> bool:
  """A main-thread reply that came from the API, not one Claude Code wrote locally."""
  if entry.get("type") != "assistant" or entry.get("isSidechain"):
    return False
  msg = entry.get("message")
  return not (isinstance(msg, dict) and msg.get("model") == "<synthetic>")


def _usage(entry: Dict[str, Any]) -> Dict[str, Any]:
  msg = entry.get("message")
  usage = msg.get("usage") if isinstance(msg, dict) else None
  return usage if isinstance(usage, dict) else {}


def _most_common(values: Iterable[Any]) -> Any:
  vals = [v for v in values if isinstance(v, str)]
  return max(set(vals), key=vals.count) if vals else None


# ---------------------------------------------------------------------------
# Capability probe
# ---------------------------------------------------------------------------

def capabilities(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
  replies = [e for e in entries if is_model_reply(e)]
  api = [e for e in entries if e.get("type") == "api-request"]

  def share(pred) -> float:
    return round(sum(1 for e in replies if pred(e)) / len(replies), 3) if replies else 0.0

  caps = {
    "assistant_entries": len(replies),
    "api_request_entries": len(api),
    "assistant_with_timestamp": share(lambda e: e["_ts"] is not None),
    "assistant_with_usage": share(lambda e: bool(_usage(e))),
    "assistant_with_request_ref": share(lambda e: isinstance(e.get("requestRef"), str)),
    "assistant_with_cache_ttl_requested": share(lambda e: e.get("promptCacheRequested") is not None),
    "assistant_with_cache_write_split": share(lambda e: isinstance(_usage(e).get("cache_creation"), dict)),
    "assistant_with_stream_duration": share(
      lambda e: e.get("thinkingDurationMs") is not None or e.get("toolInputStreamMs") is not None),
    "assistant_with_effort": share(lambda e: e.get("effort") is not None),
    "assistant_with_request_id": share(lambda e: e.get("requestId") is not None),
  }
  if api and caps["assistant_with_request_ref"] >= 0.9 and caps["assistant_with_usage"] >= 0.9:
    tier = "A"
  elif replies and caps["assistant_with_usage"] >= 0.9 and caps["assistant_with_timestamp"] >= 0.9:
    tier = "B"
  else:
    tier = "C"
  caps["metric_tier"] = tier
  return caps


# ---------------------------------------------------------------------------
# Requests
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


def _total_input(row: Dict[str, Any]) -> Optional[int]:
  parts = [row.get("input_uncached_tokens"), row.get("cache_read_tokens"), row.get("cache_write_tokens")]
  return None if any(p is None for p in parts) else sum(parts)  # type: ignore[arg-type]


def _cache_read_share(row: Dict[str, Any]) -> Optional[float]:
  total = _total_input(row)
  return round(row["cache_read_tokens"] / total, 4) if total else None


def build_requests(entries: List[Dict[str, Any]], tier: str) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
  """One row per answered model request on the main thread. Private fields are prefixed '_'."""
  replies = [e for e in entries if is_model_reply(e) and e["_ts"] is not None]
  triggers = sorted((e["_ts"], "prompt" if is_prompt(e) else "tool_result") for e in entries
                    if e["_ts"] is not None and (is_prompt(e) or is_tool_result(e)))
  trigger_times = [t[0] for t in triggers]

  def trigger_before(when: float) -> Tuple[Optional[float], Optional[str]]:
    i = bisect.bisect_right(trigger_times, when)
    return triggers[i - 1] if i else (None, None)

  api = {e["id"]: e for e in entries
         if e.get("type") == "api-request" and isinstance(e.get("id"), str) and e["_ts"] is not None}
  first_attempt: Dict[str, float] = {}
  attempts: Dict[str, int] = {}
  for e in api.values():
    d = e.get("requestDigest")
    if isinstance(d, str):
      first_attempt[d] = min(first_attempt.get(d, e["_ts"]), e["_ts"])
      attempts[d] = attempts.get(d, 0) + 1

  groups: Dict[str, List[Dict[str, Any]]] = {}
  for a in replies:
    ref = a.get("requestRef")
    if tier == "A" and ref in api:
      key = "req:" + ref
    else:
      msg = a.get("message") if isinstance(a.get("message"), dict) else {}
      key = "msg:" + str(msg.get("id") if isinstance(msg.get("id"), str) else a.get("uuid"))
    groups.setdefault(key, []).append(a)

  rows = []
  for key, blocks in groups.items():
    blocks.sort(key=lambda b: b["_ts"])
    first, last = blocks[0], blocks[-1]
    t_first, t_last = first["_ts"], last["_ts"]
    msg = last.get("message") if isinstance(last.get("message"), dict) else {}
    usage = _usage(last)
    tok = _usage_tokens(usage)

    req = api.get(key[4:]) if key.startswith("req:") else None
    if req is not None:
      sent = req["_ts"]
      digest = req.get("requestDigest")
      started = first_attempt.get(digest, sent) if isinstance(digest, str) else sent
      n_attempts = attempts.get(digest, 1) if isinstance(digest, str) else 1
      trigger_ts, trigger_kind = trigger_before(started)
      pre_send = started - trigger_ts if trigger_ts is not None else None
      source = "api-request"
    else:
      trigger_ts, trigger_kind = trigger_before(t_first)
      sent = started = trigger_ts
      n_attempts, pre_send, source = 1, None, "trigger"

    stream_ms = first.get("thinkingDurationMs")
    if stream_ms is None:
      stream_ms = first.get("toolInputStreamMs")
    pre_gen = None
    if sent is not None and safe_int(stream_ms) is not None:
      candidate = t_first - stream_ms / 1000.0 - sent
      pre_gen = candidate if candidate >= 0 else None
    duration = (t_last - sent) if sent is not None else None
    gen_time = (duration - pre_gen) if duration is not None and pre_gen is not None else None
    out_tokens = tok["output_tokens"]
    tps = (out_tokens / gen_time) if out_tokens and gen_time and gen_time > 0.05 else None

    row = {
      "_started": started, "_first": t_first, "_last": t_last,
      "_request_id": last.get("requestId"), "_message_id": msg.get("id"),
      "trigger": trigger_kind,
      "send_time_source": source,
      "attempts": n_attempts,
      "retry_wait_s": r3(sent - started) if sent is not None and started is not None else None,
      "pre_send_s": r3(pre_send),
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
    }
    row.update(tok)
    row["cache_read_share"] = _cache_read_share(row)
    rows.append(row)
  rows.sort(key=lambda r: r["_first"])

  # Cache reuse: of the context the previous request left behind, how much was read back,
  # after removing the floor that is read even at session start (a prefix shared across sessions).
  floor = rows[0]["cache_read_tokens"] if rows and rows[0]["cache_read_tokens"] is not None else 0
  for prev, row in zip([None] + rows[:-1], rows):
    row["cache_reuse"] = None
    prev_total = _total_input(prev) if prev else None
    if prev_total is not None and row["cache_read_tokens"] is not None and prev_total > floor:
      row["cache_reuse"] = round(min(1.0, max(0.0, (row["cache_read_tokens"] - floor) / (prev_total - floor))), 4)

  answered = {key[4:] for key in groups if key.startswith("req:")}
  counts = {
    "requests_unanswered": sum(1 for rid in api if rid not in answered) if tier == "A" else 0,
    "requests_retried": sum(1 for r in rows if r["attempts"] > 1),
    "requests_without_send_time": sum(1 for r in rows if r["send_time_source"] == "trigger"),
  }
  return rows, counts


# ---------------------------------------------------------------------------
# Protocol and turns
# ---------------------------------------------------------------------------

def load_protocol(path: Optional[Path]) -> List[Dict[str, Any]]:
  if path is None:
    return []
  data = json.loads(path.read_text(encoding="utf-8"))
  turns = []
  for t in data.get("turns", []):
    for key in ("task_id", "cell_id"):
      if not _LABEL_RE.fullmatch(str(t.get(key, ""))):
        raise SystemExit("protocol: {} must be 1-40 letters, digits, dot, dash or underscore".format(key))
    turns.append({
      "task_id": t["task_id"], "cell_id": t["cell_id"],
      "gap_min_s": t.get("gap_min_s"), "gap_max_s": t.get("gap_max_s"),
      "expect": re.compile(t["expect"]) if t.get("expect") else None,
      "prompt_sha": _norm_sha((path.parent / t["prompt_file"]).read_text(encoding="utf-8")),
    })
  return turns


def build_turns(entries: List[Dict[str, Any]], requests: List[Dict[str, Any]],
                protocol: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
  timed = sorted((e for e in entries if e["_ts"] is not None and not e.get("isSidechain")
                  and e.get("type") in ("user", "assistant", "api-request")), key=lambda e: e["_ts"])
  times = [e["_ts"] for e in timed]
  prompts = [e for e in timed if is_prompt(e)]
  req_first = [r["_first"] for r in requests]
  turns = []
  prev_end: Optional[float] = None
  next_spec = 0
  for i, p in enumerate(prompts):
    start = p["_ts"]
    nxt = prompts[i + 1]["_ts"] if i + 1 < len(prompts) else float("inf")
    reqs = requests[bisect.bisect_left(req_first, start):bisect.bisect_left(req_first, nxt)]
    end = reqs[-1]["_last"] if reqs else None
    span = timed[bisect.bisect_left(times, start):bisect.bisect_left(times, nxt)]
    stamps = [e["_ts"] for e in span if end is None or e["_ts"] <= end]
    source = safe_enum(p.get("promptSource"), SAFE_PROMPT_SOURCE)

    row: Dict[str, Any] = {
      "turn": i + 1,
      "prompt_source": source,
      "permission_mode": safe_enum(p.get("permissionMode"), SAFE_PERMISSION_MODE),
      "idle_gap_before_s": r3(start - prev_end) if prev_end is not None else None,
      "wall_s": r3(end - start) if end is not None else None,
      "time_to_first_block_s": r3(reqs[0]["_first"] - start) if reqs else None,
      "client_before_first_send_s": (
        r3(reqs[0]["_started"] - start) if reqs and reqs[0]["send_time_source"] == "api-request" else None),
      "model_s": r3(sum(r["duration_s"] or 0 for r in reqs)) if reqs else None,
      "tool_gap_s": r3(sum(max(0.0, b["_started"] - a["_last"]) for a, b in zip(reqs, reqs[1:])
                           if b["_started"] is not None)) if reqs else None,
      "retry_wait_s": r3(sum(r["retry_wait_s"] or 0 for r in reqs)) if reqs else None,
      "longest_gap_s": r3(max((b - a for a, b in zip(stamps, stamps[1:])), default=None)),
      "requests": len(reqs),
      "output_tokens": sum(r["output_tokens"] or 0 for r in reqs),
      "ended_on_tool_use": bool(reqs) and reqs[-1]["stop_reason"] == "tool_use",
      "first_request_input_tokens": _total_input(reqs[0]) if reqs else None,
      "first_request_cache_read_share": reqs[0]["cache_read_share"] if reqs else None,
      "first_request_cache_reuse": reqs[0]["cache_reuse"] if reqs else None,
      "first_request_cache_write_5m_tokens": reqs[0]["cache_write_5m_tokens"] if reqs else None,
      "first_request_cache_write_1h_tokens": reqs[0]["cache_write_1h_tokens"] if reqs else None,
      "task_id": None, "cell_id": None, "gap_ok": None, "passed": None,
    }
    # A turn belongs to the protocol when its prompt is the next expected one, by content hash.
    if next_spec < len(protocol) and source != "system" and protocol[next_spec]["prompt_sha"] in prompt_hashes(p):
      spec = protocol[next_spec]
      next_spec += 1
      row["task_id"], row["cell_id"] = spec["task_id"], spec["cell_id"]
      gap = row["idle_gap_before_s"]
      if spec["gap_min_s"] is not None or spec["gap_max_s"] is not None:
        low = spec["gap_min_s"] if spec["gap_min_s"] is not None else 0
        high = spec["gap_max_s"] if spec["gap_max_s"] is not None else float("inf")
        row["gap_ok"] = gap is not None and low <= gap <= high
      if spec["expect"] is not None:
        final = [e for e in span if is_model_reply(e) and _texts(e)]
        row["passed"] = bool(final) and bool(spec["expect"].fullmatch(_texts(final[-1])[-1].strip()))
    for r in reqs:
      r["turn"] = i + 1
    if end is not None:
      prev_end = end
    turns.append(row)
  return turns


def analyse(path: Path, arm: str, config_label: str, block_id: str,
            protocol_path: Optional[Path], internal: bool) -> Dict[str, Any]:
  entries = load_entries(path)
  caps = capabilities(entries)
  tier = caps["metric_tier"]
  run_id = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
  protocol = load_protocol(protocol_path)
  requests, counts = build_requests(entries, tier) if tier in ("A", "B") else ([], {})
  turns = build_turns(entries, requests, protocol) if requests else []

  session = {
    "schema_version": SCHEMA_VERSION, "run_id": run_id,
    "arm": arm, "config_label": config_label, "block_id": block_id,
    "agent": "claude-code", "source_channel": "transcript", "metric_tier": tier,
    "entrypoint": safe_enum(_most_common(e.get("entrypoint") for e in entries), SAFE_ENTRYPOINT),
    "engine_version": safe_version(_most_common(e.get("version") for e in entries)),
    "model_requested": _most_common(r["model_requested"] for r in requests),
    "model_responding": _most_common(r["model_responding"] for r in requests),
    "effort": _most_common(r["effort"] for r in requests),
    "speed": _most_common(r["speed"] for r in requests),
    "cache_ttl_requested": _most_common(r["cache_ttl_requested"] for r in requests),
    "turns": len(turns), "requests": len(requests),
    "protocol_turns_expected": len(protocol),
    "protocol_turns_matched": sum(1 for t in turns if t["cell_id"]),
    "api_error_messages": sum(1 for e in entries if e.get("type") == "assistant" and e.get("isApiErrorMessage")),
    "first_request_input_tokens": _total_input(requests[0]) if requests else None,
    "analyzer": {"os": platform.system(), "arch": platform.machine(), "cpus": os.cpu_count(),
                 "python": platform.python_version()},
    "capabilities": caps,
  }
  session.update(counts)

  req_rows, internal_rows = [], []
  for n, r in enumerate(requests, 1):
    row = {"run_id": run_id, "request": n}
    row.update({k: v for k, v in r.items() if not k.startswith("_")})
    req_rows.append(row)
    if internal:
      internal_rows.append({"run_id": run_id, "request": n, "request_id": safe_id(r["_request_id"]),
                            "message_id": safe_id(r["_message_id"]), "first_block_epoch_s": r3(r["_first"])})
  return {"session": session, "turns": [dict({"run_id": run_id}, **t) for t in turns],
          "requests": req_rows, "internal": internal_rows}


# ---------------------------------------------------------------------------
# Report helpers
# ---------------------------------------------------------------------------

def _fmt(value: Any) -> str:
  if value is None:
    return "-"
  if isinstance(value, float):
    return "{:.2f}".format(value)
  return str(value)


def _median(values: Iterable[Optional[float]]) -> Optional[float]:
  vals = [v for v in values if v is not None]
  return statistics.median(vals) if vals else None


def _bootstrap_ratio(base: Dict[str, List[float]], other: Dict[str, List[float]],
                     iterations: int = 2000) -> Optional[Tuple[float, float]]:
  """Approximate 95% interval for median(other) / median(base), resampling whole sessions."""
  base_runs = [v for v in base.values() if v]
  other_runs = [v for v in other.values() if v]
  if len(base_runs) < MIN_SESSIONS_FOR_INTERVAL or len(other_runs) < MIN_SESSIONS_FOR_INTERVAL:
    return None
  rng = random.Random(0)
  ratios = []
  for _ in range(iterations):
    b = [v for run in rng.choices(base_runs, k=len(base_runs)) for v in run]
    o = [v for run in rng.choices(other_runs, k=len(other_runs)) for v in run]
    if statistics.median(b):
      ratios.append(statistics.median(o) / statistics.median(b))
  if len(ratios) < iterations // 2:
    return None
  ratios.sort()
  return ratios[int(0.025 * len(ratios))], ratios[int(0.975 * len(ratios)) - 1]


def diagnose(turns: List[Dict[str, Any]], sessions: List[Dict[str, Any]]) -> List[str]:
  """Map cache-cell signatures to a likely cause. Messages are fixed text, never input."""
  def reuse(prefix: str) -> List[float]:
    return [t["first_request_cache_reuse"] for t in turns
            if (t.get("cell_id") or "").startswith(prefix)
            and t.get("first_request_cache_reuse") is not None and t.get("gap_ok") is not False]

  b, c0, c = reuse("B-"), reuse("C0-"), reuse("C-")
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
  elif b and statistics.median(b) >= CACHE_HIT:
    out.append("Follow-ups within a minute hit the cache: caching works on this path.")
  elif b:
    out.append("Follow-ups within a minute only partly hit the cache: inconclusive.")
  if b and statistics.median(b) >= CACHE_MISS:
    if c0 and statistics.median(c0) < CACHE_MISS:
      out.append("A 3 to 4 minute idle gap already misses. That is inside a five-minute lifetime, "
                 "so this is not expiry: suspect idle-connection resets or routing.")
    elif c and statistics.median(c) < CACHE_MISS:
      out.append("An 8 minute idle gap misses the cache: a five-minute lifetime is in effect. "
                 "A one-hour lifetime would avoid re-processing the context after short pauses.")
    elif c and statistics.median(c) >= CACHE_HIT:
      out.append("An 8 minute idle gap still hits the cache: a lifetime longer than five minutes is in effect.")
  for key, text in (("requests_unanswered", "{} request(s) were sent and never answered."),
                    ("requests_retried", "{} request(s) needed more than one attempt."),
                    ("api_error_messages", "{} API error(s) were shown to the user.")):
    total = sum(s.get(key) or 0 for s in sessions)
    if total:
      out.append(text.format(total))
  wrong_gap = sum(1 for t in turns if t.get("gap_ok") is False)
  if wrong_gap:
    out.append("{} protocol turn(s) had the wrong idle gap and are left out of the cache rows.".format(wrong_gap))
  missing = sum((s.get("protocol_turns_expected") or 0) - (s.get("protocol_turns_matched") or 0) for s in sessions)
  if missing:
    out.append("{} protocol prompt(s) were not found in the sessions (not pasted, edited, or out of order)."
               .format(missing))
  return out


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


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
  if not path.exists():
    return []
  return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _transcript(arg: str) -> Optional[Path]:
  path = Path(arg).expanduser() if arg else None
  if path is None or not path.is_file():
    print("no transcript file given (did `find` come back empty?)", file=sys.stderr)
    return None
  return path


def cmd_probe(args: argparse.Namespace) -> int:
  path = _transcript(args.transcript)
  if path is None:
    return 2
  entries = load_entries(path)
  caps = capabilities(entries)
  caps["entrypoint"] = safe_enum(_most_common(e.get("entrypoint") for e in entries), SAFE_ENTRYPOINT)
  caps["engine_version"] = safe_version(_most_common(e.get("version") for e in entries))
  print(json.dumps(caps, indent=2, sort_keys=True))
  if caps["metric_tier"] in ("A", "B"):
    requests, _ = build_requests(entries, caps["metric_tier"])
    turns = build_turns(entries, requests, load_protocol(Path(args.protocol) if args.protocol else None))
    print("\nturn  cell              idle_gap_s  ttl   read_share  reuse  pre_gen_s  first_block_s  wall_s  gap_ok  passed")
    for t in turns:
      first = next((r for r in requests if r.get("turn") == t["turn"]), {})
      print("{:>4}  {:<16}  {:>10}  {:<4}  {:>10}  {:>5}  {:>9}  {:>13}  {:>6}  {:<6}  {}".format(
        t["turn"], t["cell_id"] or "-", _fmt(t["idle_gap_before_s"]), str(first.get("cache_ttl_requested")),
        _fmt(t["first_request_cache_read_share"]), _fmt(t["first_request_cache_reuse"]),
        _fmt(first.get("pre_generation_proxy_s")), _fmt(t["time_to_first_block_s"]), _fmt(t["wall_s"]),
        _fmt(t["gap_ok"]), _fmt(t["passed"])))
  return 0


def cmd_analyze(args: argparse.Namespace) -> int:
  path = _transcript(args.transcript)
  if path is None:
    return 2
  out = Path(args.out).expanduser()
  if args.internal and _in_git_tree(out):
    print("refusing: --internal output must not be written inside a git repository", file=sys.stderr)
    return 2
  result = analyse(path, args.arm, args.config_label, args.block,
                   Path(args.protocol) if args.protocol else None, args.internal)
  s = result["session"]
  if any(row.get("run_id") == s["run_id"] for row in _read_jsonl(out / "sessions.jsonl")):
    print("run {}: this transcript is already recorded in the results folder; nothing written".format(s["run_id"]))
    return 0
  out.mkdir(parents=True, exist_ok=True)
  _append_jsonl(out / "sessions.jsonl", [s])
  _append_jsonl(out / "turns.jsonl", result["turns"])
  _append_jsonl(out / "requests.jsonl", result["requests"])
  if result["internal"]:
    _append_jsonl(out / "requests.internal.jsonl", result["internal"])
  print("run {run_id}: arm={arm} tier={metric_tier} turns={turns} requests={requests} "
        "protocol turns matched {protocol_turns_matched}/{protocol_turns_expected}".format(**s))
  return 0


def cmd_find(args: argparse.Namespace) -> int:
  """Print the path of the newest matching transcript. The path goes to stdout only."""
  root = Path(args.projects_dir).expanduser()
  if args.protocol:
    protocol = load_protocol(Path(args.protocol))
    cutoff = time.time() - args.since_hours * 3600
    files = sorted((p for p in root.glob("*/*.jsonl") if p.stat().st_mtime >= cutoff),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files:
      entries = load_entries(path)
      if any(is_prompt(e) and protocol[0]["prompt_sha"] in prompt_hashes(e) for e in entries):
        requests, _ = build_requests(entries, capabilities(entries)["metric_tier"])
        matched = sum(1 for t in build_turns(entries, requests, protocol) if t["cell_id"])
        print("newest session that starts this protocol: {} of {} prompts found, last written {:.0f} min ago".format(
          matched, len(protocol), (time.time() - path.stat().st_mtime) / 60), file=sys.stderr)
        print(path)
        return 0
    print("no session from the last {} hours contains this protocol's first prompt".format(args.since_hours),
          file=sys.stderr)
    return 1
  if not args.cwd:
    print("give a session folder or --protocol", file=sys.stderr)
    return 2
  slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path(args.cwd).expanduser().resolve()))
  files = sorted((root / slug).glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
  if not files:
    print("no transcript recorded for that folder (the app may have run the session in a worktree; "
          "use --protocol instead)", file=sys.stderr)
    return 1
  print(files[0])
  return 0


def cmd_report(args: argparse.Namespace) -> int:
  data = {name: [] for name in ("sessions", "turns", "requests")}  # type: Dict[str, List[Dict[str, Any]]]
  for d in args.results:
    for name in data:
      data[name].extend(_read_jsonl(Path(d).expanduser() / (name + ".jsonl")))
  sessions = [s for s in data["sessions"] if args.arm is None or s["arm"] == args.arm]
  group_of = {s["run_id"]: s[args.by] for s in sessions}
  if not group_of:
    print("no sessions found", file=sys.stderr)
    return 1
  if args.baseline is None or args.baseline not in set(group_of.values()):
    print("--baseline must name one of: {}".format(", ".join(sorted(set(group_of.values())))), file=sys.stderr)
    return 2
  groups = sorted(set(group_of.values()), key=lambda g: (g != args.baseline, g))

  # Only what a person asked for: protocol turns when a protocol was used, else non-system turns.
  turns = [t for t in data["turns"] if t["run_id"] in group_of]
  used_protocol = any(t.get("cell_id") for t in turns)
  turns = [t for t in turns if (t.get("cell_id") if used_protocol else t.get("prompt_source") != "system")]
  kept = {(t["run_id"], t["turn"]) for t in turns}
  rows_of = {"sessions": sessions, "turns": turns,
             "requests": [r for r in data["requests"] if (r["run_id"], r.get("turn")) in kept]}

  def per_session(table: str, field: str, group: str, **where: Any) -> Dict[str, List[float]]:
    runs = {}  # type: Dict[str, List[float]]
    for r in rows_of[table]:
      if group_of[r["run_id"]] == group and all(r.get(k) == v for k, v in where.items()):
        if r.get(field) is not None:
          runs.setdefault(r["run_id"], []).append(r[field])
    return runs

  def line(label_text: str, table: str, field: str, **where: Any) -> str:
    cells = []
    for other in groups:
      runs = per_session(table, field, other, **where)
      med = _median(v for run in runs.values() for v in run)
      cell = _fmt(med)
      if other != groups[0] and med is not None:
        base_runs = per_session(table, field, groups[0], **where)
        base = _median(v for run in base_runs.values() for v in run)
        if base:
          cell += " ({:.2f}x".format(med / base)
          interval = _bootstrap_ratio(base_runs, runs)
          cell += ", {:.2f} to {:.2f})".format(*interval) if interval else ")"
      cells.append(cell)
    return "| {} | {} |".format(label_text, " | ".join(cells))

  n = {g: sum(1 for v in group_of.values() if v == g) for g in groups}
  print("Grouped by {}{}. Medians; in brackets, the ratio to {}. Sessions per group: {}".format(
    args.by, " within arm " + args.arm if args.arm else "", groups[0],
    ", ".join("{}={}".format(g, n[g]) for g in groups)))
  print("Counting {}.".format("protocol turns only" if used_protocol else "all turns a person started"))
  if min(n.values()) < MIN_SESSIONS_FOR_INTERVAL:
    print("Fewer than {} sessions in a group: no intervals shown, and small differences mean little."
          .format(MIN_SESSIONS_FOR_INTERVAL))
  if len({s["metric_tier"] for s in sessions}) > 1:
    print("WARNING: groups have different metric tiers. Timing rows start from different clocks and "
          "are not comparable; cache rows and output speed still are.")
  print()
  print("| Layer | {} |".format(" | ".join(groups)))
  print("|---|{}".format("---|" * len(groups)))
  for label_text, table, field in REPORT_ROWS:
    print(line(label_text, table, field))
  for task in sorted({t["task_id"] for t in turns if t.get("task_id")}):
    print(line("Turn wall time, task {} (s)".format(task), "turns", "wall_s", task_id=task))
  cells = sorted({t["cell_id"] for t in turns if t.get("cell_id")})
  rows_of["turns"] = [t for t in turns if t.get("gap_ok") is not False]
  for cell in cells:
    print(line("Cache reuse, cell {}".format(cell), "turns", "first_request_cache_reuse", cell_id=cell))
  rows_of["turns"] = turns

  for g in groups:
    g_sessions = [s for s in sessions if s[args.by] == g]
    g_turns = [t for t in turns if group_of[t["run_id"]] == g]
    print("\n## {}".format(g))
    fingerprint = [("tier", "metric_tier"), ("entrypoint", "entrypoint"), ("engine", "engine_version"),
                   ("model", "model_responding"), ("effort", "effort"), ("speed", "speed"),
                   ("cache lifetime", "cache_ttl_requested")]
    print("Settings observed: " + ", ".join(
      "{}={}".format(name, "/".join(sorted({str(s.get(key)) for s in g_sessions}))) for name, key in fingerprint))
    timed = [t for t in g_turns if t.get("time_to_first_block_s") is not None]
    if timed:
      checked = [t for t in timed if t.get("passed") is not None]
      print("First reply block finished after >10 s in {:.0%} of turns; tasks passed {}/{}.".format(
        sum(1 for t in timed if t["time_to_first_block_s"] > 10) / len(timed),
        sum(1 for t in checked if t["passed"]), len(checked)))
    for message in diagnose(g_turns, g_sessions):
      print("- " + message)
  return 0


def main(argv: Optional[List[str]] = None) -> int:
  parser = argparse.ArgumentParser(prog="bench", description=__doc__.split("\n\n")[0])
  sub = parser.add_subparsers(dest="command", required=True)

  p = sub.add_parser("find", help="print the path of the newest matching session transcript")
  p.add_argument("cwd", nargs="?", help="the folder the session ran in")
  p.add_argument("--protocol", help="find the newest session whose prompts start this protocol (works "
                 "wherever the app ran the session)")
  p.add_argument("--since-hours", type=float, default=24)
  p.add_argument("--projects-dir", default="~/.claude/projects")
  p.set_defaults(func=cmd_find)

  p = sub.add_parser("probe", help="report which fields a transcript carries and a per-turn summary")
  p.add_argument("transcript")
  p.add_argument("--protocol", help="protocol JSON, to label turns and check gaps and answers")
  p.set_defaults(func=cmd_probe)

  p = sub.add_parser("analyze", help="append one session's numbers to sessions/turns/requests.jsonl")
  p.add_argument("transcript")
  p.add_argument("--arm", required=True, type=label, help="environment label, e.g. personal-desktop")
  p.add_argument("--config-label", default="as-configured", type=label)
  p.add_argument("--block", default="none", type=label, help="day and time-window label, e.g. d1-am")
  p.add_argument("--protocol", help="protocol JSON mapping turns to tasks and cache cells")
  p.add_argument("--out", required=True, help="results directory (keep outside any git repository)")
  p.add_argument("--internal", action="store_true",
                 help="also write request IDs and times to requests.internal.jsonl for gateway-log correlation")
  p.set_defaults(func=cmd_analyze)

  p = sub.add_parser("report", help="print the comparison table across groups")
  p.add_argument("results", nargs="+", help="one or more results directories")
  p.add_argument("--by", choices=["arm", "config_label"], default="arm",
                 help="compare environments (arm) or before/after settings (config_label)")
  p.add_argument("--arm", help="only include sessions from this arm (use with --by config_label)")
  p.add_argument("--baseline", help="group the others are compared to (default with --by arm: personal-desktop)")
  p.set_defaults(func=cmd_report)

  args = parser.parse_args(argv)
  if args.command == "report" and args.baseline is None and args.by == "arm":
    args.baseline = "personal-desktop"
  return args.func(args)


if __name__ == "__main__":
  sys.exit(main())

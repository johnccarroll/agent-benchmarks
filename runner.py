#!/usr/bin/env python3
"""runner: drive Claude Code headless through the benchmark, unattended.

Unlike bench.py, this file starts processes: `claude -p` for each task, and
`python3 -m unittest` to grade the result. It makes no network calls of its
own, and it writes only numbers and fixed labels, using bench.py's
allow-lists for anything read from Claude Code's output.

  python3 runner.py all   --arm personal-cli          # cache protocol, then every task
  python3 runner.py tasks --arm personal-cli --repeat 3
  python3 runner.py cache --arm personal-cli --protocol protocol/stage2.json
  python3 runner.py harbor-import jobs/<job> --arm personal-cli   # Terminal-Bench via Harbor
  python3 runner.py desktop-prepare                    # then Run now in the app,
  python3 runner.py desktop-grade --arm personal-desktop   # and grade
  python3 runner.py report ~/bench-results
  python3 runner.py selftest                          # grade the reference solutions; no model
"""

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import bench
from bench import r3, safe_enum, safe_int, safe_model, safe_version

ROOT = Path(__file__).resolve().parent
SUITE = ROOT / "suite"
TRIAL_SCHEMA = 1
DEFAULT_OUT = "~/bench-results"

# Tools a task may use without asking. Anything else is denied (headless runs
# cannot ask), and the denial is counted.
ALLOWED_TOOLS = ["Read", "Edit", "Write", "Glob", "Grep"] + ["Bash({}:*)".format(c) for c in (
  "python3", "python", "ls", "cat", "grep", "diff", "find", "head", "tail", "wc", "sort", "echo",
  "printf", "mkdir", "pwd")]
SAFE_KEY_SOURCE = {"none", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "apiKeyHelper", "/login managed key"}
SAFE_TERMINAL = {"completed", "max_turns", "aborted", "error", "budget", "timeout"}
SAFE_RESULT = {"success", "error_max_turns", "error_during_execution", "error_max_budget_usd"}
_RAN_RE = re.compile(r"^Ran (\d+) tests?", re.M)
_FAILED_RE = re.compile(r"^FAILED \((.*)\)", re.M)


# ---------------------------------------------------------------------------
# Starting claude
# ---------------------------------------------------------------------------

def child_env(auth: str, extra: List[str]) -> Dict[str, str]:
  """Your environment, minus the variables of any Claude Code session this runs inside."""
  env = {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDE_CODE_") or k == "CLAUDECODE")}
  if auth == "login":
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
      env.pop(key, None)
  for item in extra:
    key, _, value = item.partition("=")
    env[key] = value
  return env


def claude_cmd(args: argparse.Namespace) -> List[str]:
  cmd = [args.claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
         "--include-partial-messages", "--permission-mode", "acceptEdits", "--allowedTools", *ALLOWED_TOOLS]
  if args.model:
    cmd += ["--model", args.model]
  if args.effort:
    cmd += ["--effort", args.effort]
  if args.isolated:
    cmd += ["--strict-mcp-config"]
  return cmd


def run_session(args: argparse.Namespace, turns: List[Tuple[str, float]], cwd: Path,
                timeout_s: float) -> List[Dict[str, Any]]:
  """Run one headless session in a single process, like the desktop app does.

  turns: (prompt, seconds to wait after the previous reply). Each event is timed
  as it arrives; no text is kept. Returns one metrics dict per turn sent.
  """
  t0 = time.monotonic()
  proc = subprocess.Popen(claude_cmd(args), cwd=str(cwd), env=child_env(args.auth, args.env),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, bufsize=1)
  timer = threading.Timer(timeout_s, proc.kill)
  timer.start()
  assert proc.stdin is not None and proc.stdout is not None
  out: List[Dict[str, Any]] = []
  hooks, init_s, session_id = 0, None, None
  try:
    for n, (prompt, wait) in enumerate(turns):
      if n:
        time.sleep(wait)
      m: Dict[str, Any] = {"api_retries": 0, "rate_limit_events": 0}
      init: Dict[str, Any] = {}
      result: Dict[str, Any] = {}
      sent = time.monotonic()
      try:
        proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}) + "\n")
        proc.stdin.flush()
      except OSError:
        break
      for line in proc.stdout:
        now = time.monotonic() - sent
        try:
          ev = json.loads(line)
        except ValueError:
          continue
        kind, sub = ev.get("type"), ev.get("subtype")
        if kind == "system" and sub == "hook_started" and init_s is None:
          hooks += 1
        elif kind == "system" and sub == "init":
          init = init or ev
          if init_s is None:
            init_s = r3(time.monotonic() - t0)
        elif kind == "system" and sub == "api_retry":
          m["api_retries"] += 1
        elif kind == "rate_limit_event":
          m["rate_limit_events"] += 1
        elif kind == "stream_event":
          etype = (ev.get("event") or {}).get("type")
          if etype == "message_start" and "first_message_start_s" not in m:
            m["first_message_start_s"] = r3(now)
          elif etype == "content_block_delta" and "first_delta_s" not in m:
            m["first_delta_s"] = r3(now)
        elif kind == "result":
          result = ev
          m["turn_s"] = r3(now)
          break
      m.update(_from_init(init))
      m.update(_from_result(result))
      session_id = session_id or bench.safe_id(result.get("session_id") or init.get("session_id"))
      out.append(m)
      if not result:
        break
    proc.stdin.close()
    try:
      proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
      proc.kill()
      proc.wait()
  finally:
    timed_out = not timer.is_alive() and proc.returncode is not None and proc.returncode < 0
    timer.cancel()
  if not out:
    out.append(dict(_from_init({}), **_from_result({})))
  out[0].update({"launch_to_init_s": init_s, "hooks_before_init": hooks})
  out[-1].update({"launch_to_exit_s": r3(time.monotonic() - t0), "exit_code": proc.returncode})
  for m in out:
    m["timed_out"] = timed_out
    m["_session_id"] = session_id
  return out


def _from_init(init: Dict[str, Any]) -> Dict[str, Any]:
  return {
    "key_source": safe_enum(init.get("apiKeySource"), SAFE_KEY_SOURCE) if init else None,
    "engine_version": safe_version(init.get("claude_code_version")),
    "model_requested": safe_model(init.get("model")),
    "permission_mode": safe_enum(init.get("permissionMode"), bench.SAFE_PERMISSION_MODE),
    "mcp_servers": len(init["mcp_servers"]) if isinstance(init.get("mcp_servers"), list) else None,
    "tools": len(init["tools"]) if isinstance(init.get("tools"), list) else None,
  }


def _from_result(res: Dict[str, Any]) -> Dict[str, Any]:
  usage = res.get("usage") or {}
  cache = usage.get("cache_creation") or {}
  models = res.get("modelUsage") or res.get("model_usage_since_last_result") or {}
  ms = lambda key: r3(safe_int(res.get(key)) / 1000) if safe_int(res.get(key)) is not None else None
  cost = res.get("total_cost_usd")
  return {
    "result_subtype": safe_enum(res.get("subtype"), SAFE_RESULT),
    "is_error": res.get("is_error") if isinstance(res.get("is_error"), bool) else None,
    "terminal_reason": safe_enum(res.get("terminal_reason"), SAFE_TERMINAL),
    "stop_reason": safe_enum(res.get("stop_reason"), bench.SAFE_STOP_REASON),
    "api_error_status": safe_int(res.get("api_error_status")),
    "duration_s": ms("duration_ms"), "duration_api_s": ms("duration_api_ms"),
    "ttft_s": ms("ttft_ms"), "ttft_stream_s": ms("ttft_stream_ms"),
    "time_to_request_s": ms("time_to_request_ms"), "first_content_frame_s": ms("first_content_frame_ms"),
    "num_turns": safe_int(res.get("num_turns")),
    "permission_denials": len(res["permission_denials"]) if isinstance(res.get("permission_denials"), list) else None,
    "cost_usd": round(cost, 6) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
    "input_tokens": safe_int(usage.get("input_tokens")),
    "output_tokens": safe_int(usage.get("output_tokens")),
    "cache_read_tokens": safe_int(usage.get("cache_read_input_tokens")),
    "cache_write_tokens": safe_int(usage.get("cache_creation_input_tokens")),
    "cache_write_5m_tokens": safe_int(cache.get("ephemeral_5m_input_tokens")),
    "cache_write_1h_tokens": safe_int(cache.get("ephemeral_1h_input_tokens")),
    "service_tier": safe_enum(usage.get("service_tier"), bench.SAFE_SERVICE_TIER),
    "speed": safe_enum(usage.get("speed"), bench.SAFE_SPEED),
    "inference_geo": safe_enum(usage.get("inference_geo"), bench.SAFE_GEO),
    "models_used": sorted(filter(None, (safe_model(k) for k in models))) if isinstance(models, dict) else [],
  }


def check_auth(args: argparse.Namespace, m: Dict[str, Any]) -> Optional[str]:
  """The arm's auth must be the one actually used, or the comparison is meaningless."""
  source = m.get("key_source")
  if args.auth == "login" and source not in (None, "none"):
    return "asked for --auth login but Claude Code used {}".format(source)
  if args.auth == "api-key" and source in (None, "none"):
    return "asked for --auth api-key but Claude Code used no key (subscription login)"
  return None


# ---------------------------------------------------------------------------
# Grading and recording
# ---------------------------------------------------------------------------

def run_unittest(cwd: Path, start: Path, top: Path) -> Dict[str, Any]:
  env = dict(os.environ, PYTHONPATH=str(cwd), PYTHONDONTWRITEBYTECODE="1")
  t0 = time.monotonic()
  try:
    out = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(start), "-t", str(top)],
                         cwd=str(cwd), env=env, capture_output=True, text=True, timeout=300).stderr
  except subprocess.TimeoutExpired:
    return {"ran": None, "failed": None, "ok": False, "seconds": r3(time.monotonic() - t0)}
  ran = _RAN_RE.search(out)
  failed = _FAILED_RE.search(out)
  bad = sum(int(n) for n in re.findall(r"(?:failures|errors)=(\d+)", failed.group(1))) if failed else 0
  ok = bool(ran) and not failed and "\nOK" in out
  return {"ran": int(ran.group(1)) if ran else 0, "failed": bad if ran else None, "ok": ok,
          "seconds": r3(time.monotonic() - t0)}


def diff_stats(before: Path, after: Path) -> Dict[str, int]:
  files = added = removed = 0
  paths = {p.relative_to(before) for p in before.rglob("*") if p.is_file()}
  paths |= {p.relative_to(after) for p in after.rglob("*") if p.is_file()}
  for rel in sorted(paths):
    if "__pycache__" in rel.parts or rel.parts[0] == ".claude":
      continue
    a = (before / rel).read_text(errors="replace").splitlines() if (before / rel).exists() else []
    b = (after / rel).read_text(errors="replace").splitlines() if (after / rel).exists() else []
    if a == b:
      continue
    files += 1
    for line in difflib.unified_diff(a, b, lineterm="", n=0):
      if line.startswith("+") and not line.startswith("+++"):
        added += 1
      elif line.startswith("-") and not line.startswith("---"):
        removed += 1
  return {"files_changed": files, "lines_added": added, "lines_removed": removed}


def transcript_for(session_id: Optional[str]) -> Optional[Path]:
  if not session_id:
    return None
  base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects"
  found = sorted(base.glob("*/{}.jsonl".format(session_id)))
  return found[0] if found else None


def record(args: argparse.Namespace, rows: List[Dict[str, Any]], session_id: Optional[str],
           protocol: Optional[Path] = None, path: Optional[Path] = None) -> None:
  out = Path(args.out).expanduser()
  out.mkdir(parents=True, exist_ok=True)
  path = path or transcript_for(session_id)
  run_id = None
  if path:
    argv = ["analyze", str(path), "--arm", args.arm, "--config-label", args.config_label,
            "--block", args.block, "--out", str(out)]
    if protocol:
      argv += ["--protocol", str(protocol)]
    bench.main(argv)
    run_id = bench.analyse(path, args.arm, args.config_label, args.block, protocol, False)["session"]["run_id"]
  for row in rows:
    row["run_id"] = run_id
  bench._append_jsonl(out / "trials.jsonl", rows)


def base_row(args: argparse.Namespace, kind: str, task_id: str, trial: int) -> Dict[str, Any]:
  return {"schema_version": TRIAL_SCHEMA, "kind": kind, "arm": args.arm, "config_label": args.config_label,
          "block_id": args.block, "task_id": task_id, "trial": trial, "auth": args.auth,
          "effort_flag": args.effort}


def say(text: str) -> None:
  print("[{}] {}".format(time.strftime("%H:%M:%S"), text), flush=True)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def load_tasks(names: Optional[str]) -> List[Dict[str, Any]]:
  tasks = []
  for task_json in sorted((SUITE / "tasks").glob("*/task.json")):
    spec = json.loads(task_json.read_text(encoding="utf-8"))
    spec["dir"] = task_json.parent
    tasks.append(spec)
  if names:
    wanted = names.split(",")
    unknown = set(wanted) - {t["id"] for t in tasks}
    if unknown:
      raise SystemExit("unknown task: {}".format(", ".join(sorted(unknown))))
    tasks = [t for t in tasks if t["id"] in wanted]
  return tasks


def run_task(args: argparse.Namespace, task: Dict[str, Any], trial: int) -> bool:
  work = Path(tempfile.mkdtemp(prefix="bench-{}-".format(task["id"])))
  try:
    shutil.copytree(str(SUITE / "project"), str(work), dirs_exist_ok=True)
    prompt = (task["dir"] / task["prompt"]).read_text(encoding="utf-8")
    say("task {} (trial {}): running".format(task["id"], trial))
    m = run_session(args, [(prompt, 0)], work, task["timeout_s"])[0]
    problem = check_auth(args, m)
    if problem:
      raise SystemExit("stopping: " + problem)
    hidden = run_unittest(work, task["dir"] / "hidden", task["dir"] / "hidden")
    visible = run_unittest(work, work / "tests", work)
    row = base_row(args, "task", task["id"], trial)
    row.update({k: v for k, v in m.items() if not k.startswith("_")})
    row.update({"size": safe_enum(task.get("size"), {"small", "medium", "large"}),
                "hidden_tests": hidden["ran"], "hidden_failed": hidden["failed"],
                "visible_tests": visible["ran"], "visible_failed": visible["failed"],
                "wall_s": m["launch_to_exit_s"],
                "passed": hidden["ok"] and visible["ok"] and not m["timed_out"]})
    row.update(diff_stats(SUITE / "project", work))
    record(args, [row], m["_session_id"])
    say("task {} (trial {}): {} in {}s, {} turns, ${}".format(
      task["id"], trial, "PASS" if row["passed"] else "FAIL", row["launch_to_exit_s"], row["num_turns"],
      row["cost_usd"]))
    return bool(row["passed"])
  finally:
    if args.keep:
      say("kept {}".format(work))
    else:
      shutil.rmtree(str(work), ignore_errors=True)


def cmd_tasks(args: argparse.Namespace) -> int:
  tasks = load_tasks(args.tasks)
  passed = total = 0
  for trial in range(1, args.repeat + 1):
    for task in tasks:
      total += 1
      passed += run_task(args, task, trial)
  say("tasks passed {}/{}; results in {}".format(passed, total, args.out))
  return 0


def _target_gap(spec: Dict[str, Any]) -> float:
  low = spec.get("gap_min_s") or 0
  high = spec.get("gap_max_s")
  margin = 30 if high is None else min(30, (high - low) / 2)
  return low + margin


def cmd_cache(args: argparse.Namespace) -> int:
  protocol = Path(args.protocol).resolve()
  spec = json.loads(protocol.read_text(encoding="utf-8"))
  work = Path(tempfile.mkdtemp(prefix="bench-cache-"))
  try:
    shutil.copytree(str(ROOT / "fixture"), str(work), dirs_exist_ok=True)
    turns = [((protocol.parent / t["prompt_file"]).read_text(encoding="utf-8"), _target_gap(t))
             for t in spec["turns"]]
    waits = sum(w for _, w in turns[1:])
    say("cache {}: {} turns in one session, about {:.0f} minutes of idle gaps".format(
      spec["name"], len(turns), waits / 60))
    metrics = run_session(args, turns, work, waits + 600 * len(turns))
    rows = []
    for turn, m in zip(spec["turns"], metrics):
      problem = check_auth(args, m)
      if problem:
        raise SystemExit("stopping: " + problem)
      row = base_row(args, "cache", bench.label(turn["task_id"]), 1)
      row["cell_id"] = bench.label(turn["cell_id"])
      row.update({k: v for k, v in m.items() if not k.startswith("_")})
      rows.append(row)
    session_id = metrics[0]["_session_id"]
    say("cache {}: {} of {} turns answered".format(spec["name"], len(metrics), len(turns)))
    record(args, rows, session_id, protocol)
    path = transcript_for(session_id)
    if path:
      bench.main(["probe", str(path), "--protocol", str(protocol)])
    return 0
  finally:
    shutil.rmtree(str(work), ignore_errors=True)


def cmd_all(args: argparse.Namespace) -> int:
  started = time.monotonic()
  cmd_cache(args)
  cmd_tasks(args)
  say("all done in {:.0f} minutes; next: python3 runner.py report {}".format(
    (time.monotonic() - started) / 60, args.out))
  return 0


def cmd_selftest(args: argparse.Namespace) -> int:
  """Check every task fails on the starting project and passes with its reference solution."""
  bad = 0
  for task in load_tasks(args.tasks):
    for label_, overlay in (("start", None), ("solution", task["dir"] / "solution")):
      work = Path(tempfile.mkdtemp(prefix="bench-selftest-"))
      try:
        shutil.copytree(str(SUITE / "project"), str(work), dirs_exist_ok=True)
        if overlay:
          shutil.copytree(str(overlay), str(work), dirs_exist_ok=True)
        hidden = run_unittest(work, task["dir"] / "hidden", task["dir"] / "hidden")
        visible = run_unittest(work, work / "tests", work)
        ok = hidden["ok"] and visible["ok"]
        expected = overlay is not None
        bad += ok != expected
        print("{:<24} {:<9} hidden {}/{} visible {}  {}".format(
          task["id"], label_, (hidden["ran"] or 0) - (hidden["failed"] or 0), hidden["ran"],
          "ok" if visible["ok"] else "FAIL", "as expected" if ok == expected else "UNEXPECTED"))
      finally:
        shutil.rmtree(str(work), ignore_errors=True)
  return 1 if bad else 0


# ---------------------------------------------------------------------------
# Desktop app: prepared folders, scheduled tasks started with Run now
# ---------------------------------------------------------------------------

DEFAULT_WORK = "~/bench-work"


def _stamp(work: Path, task_id: str) -> Path:
  return work / ".prepared" / task_id


def prepare_folder(work: Path, task: Dict[str, Any]) -> Path:
  """A fresh copy of the project, allowing the same tools as headless runs. No tests or solutions."""
  folder = work / task["id"]
  shutil.rmtree(str(folder), ignore_errors=True)
  shutil.copytree(str(SUITE / "project"), str(folder))
  (folder / ".claude").mkdir()
  (folder / ".claude" / "settings.json").write_text(
    json.dumps({"permissions": {"allow": ALLOWED_TOOLS}}, indent=2) + "\n", encoding="utf-8")
  _stamp(work, task["id"]).parent.mkdir(parents=True, exist_ok=True)
  _stamp(work, task["id"]).write_text(str(time.time()), encoding="utf-8")
  return folder


def cmd_desktop_prepare(args: argparse.Namespace) -> int:
  work = Path(args.work_dir).expanduser().resolve()
  if bench._in_git_tree(work):
    print("refusing: the work folder must not be inside a git repository", file=sys.stderr)
    return 2
  for task in load_tasks(args.tasks):
    folder = prepare_folder(work, task)
    print("{:<24} folder {}\n{:<24} prompt {}".format(task["id"], folder, "", task["dir"] / task["prompt"]))
  print("\nOnce per machine: create a scheduled task per folder (docs/desktop.md). Then press Run now on each\n"
        "and, when the runs have finished: python3 runner.py desktop-grade --arm <label>")
  return 0


def _slug(path: Path) -> str:
  return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def desktop_transcript(folder: Path, since: float) -> Optional[Path]:
  """The newest session file for this folder written after it was prepared."""
  base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects"
  candidates = [p for p in (base / _slug(folder)).glob("*.jsonl") if p.stat().st_mtime > since]
  if not candidates:  # long paths are shortened in the folder name; match on the recorded cwd instead
    for p in base.glob("*/*.jsonl"):
      if p.stat().st_mtime > since and any(e.get("cwd") == str(folder) for e in bench.load_entries(p)[:20]):
        candidates.append(p)
  return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def cmd_desktop_grade(args: argparse.Namespace) -> int:
  work = Path(args.work_dir).expanduser().resolve()
  graded = 0
  for task in load_tasks(args.tasks):
    folder, stamp = work / task["id"], _stamp(work, task["id"])
    if not folder.is_dir() or not stamp.exists():
      print("{}: not prepared; run desktop-prepare first".format(task["id"]))
      continue
    path = desktop_transcript(folder, float(stamp.read_text()))
    if path is None:
      print("{}: no desktop session in {} since it was prepared; press Run now first".format(task["id"], folder))
      continue
    if time.time() - path.stat().st_mtime < args.settle_s:
      print("{}: the session was written to in the last {}s; is it still running? Grade again shortly".format(
        task["id"], args.settle_s))
      continue
    analysed = bench.analyse(path, args.arm, args.config_label, args.block, None, False)
    session, turns, requests = analysed["session"], analysed["turns"], analysed["requests"]
    hidden = run_unittest(folder, task["dir"] / "hidden", task["dir"] / "hidden")
    visible = run_unittest(folder, folder / "tests", folder)
    row = base_row(args, "desktop", task["id"], 1)
    row.update({k: session.get(k) for k in ("entrypoint", "engine_version", "model_requested", "effort",
                                             "requests", "api_error_messages", "requests_retried")})
    row.update({
      "size": safe_enum(task.get("size"), {"small", "medium", "large"}),
      "permission_mode": bench._most_common(t.get("permission_mode") for t in turns),
      "prompts": len(turns),
      "wall_s": r3(sum(t["wall_s"] for t in turns if t.get("wall_s") is not None)) if turns else None,
      "first_delta_s": turns[0].get("time_to_first_block_s") if turns else None,
      "output_tokens": sum(r.get("output_tokens") or 0 for r in requests),
      "cache_read_tokens": sum(r.get("cache_read_tokens") or 0 for r in requests),
      "hidden_tests": hidden["ran"], "hidden_failed": hidden["failed"],
      "visible_tests": visible["ran"], "visible_failed": visible["failed"],
      "passed": hidden["ok"] and visible["ok"],
    })
    row.update(diff_stats(SUITE / "project", folder))
    out = Path(args.out).expanduser()
    if any(r.get("run_id") == session["run_id"] for r in bench._read_jsonl(out / "trials.jsonl")):
      print("{}: this session is already recorded".format(task["id"]))
    else:
      record(args, [row], None, path=path)
      graded += 1
      print("{}: {} in {}s over {} prompt(s), {} requests, mode {}".format(
        task["id"], "PASS" if row["passed"] else "FAIL", row["wall_s"], row["prompts"], row["requests"],
        row["permission_mode"]))
    if not args.no_reset:
      prepare_folder(work, task)
  print("graded {}; folders reset for the next Run now".format(graded) if not args.no_reset else
        "graded {}".format(graded))
  return 0


HARBOR_PHASES = ("environment_setup", "agent_setup", "agent_execution", "verifier")
_EXC_RE = re.compile(r"[A-Za-z]{1,60}")


def _span(d: Dict[str, Any], phase: str) -> Optional[float]:
  part = d.get(phase) or {}
  start, end = bench.parse_ts(part.get("started_at")), bench.parse_ts(part.get("finished_at"))
  return r3(end - start) if start is not None and end is not None and end >= start else None


def cmd_harbor_import(args: argparse.Namespace) -> int:
  """Record a finished Harbor job: one row per trial, plus each Claude Code transcript it saved."""
  job = Path(args.job).expanduser()
  out = Path(args.out).expanduser()
  out.mkdir(parents=True, exist_ok=True)
  seen = {r.get("harbor_trial") for r in bench._read_jsonl(out / "trials.jsonl")}
  added = 0
  for res in sorted(job.glob("*/result.json")):
    d = json.loads(res.read_text(encoding="utf-8"))
    if "trial_name" not in d:
      continue
    trial_key = bench.hashlib.sha256(str(d.get("id")).encode()).hexdigest()[:12]
    if trial_key in seen:
      continue
    name = d.get("task_name")
    reward = ((d.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    reward = reward if isinstance(reward, (int, float)) and not isinstance(reward, bool) else None
    exc = (d.get("exception_info") or {}).get("exception_type")
    agent = d.get("agent_info") or {}
    result = d.get("agent_result") or {}
    model = ((d.get("config") or {}).get("agent") or {}).get("model_name") or ""
    row = base_row(args, "harbor", name if bench._LABEL_RE.fullmatch(str(name)) else "other", 1)
    row.update({
      "harbor_trial": trial_key, "agent": safe_enum(agent.get("name"), {"claude-code", "oracle", "nop"}),
      "engine_version": safe_version(agent.get("version")), "model_requested": safe_model(model.split("/")[-1]),
      "reward": reward, "passed": reward == 1 if reward is not None else False,
      "exception": exc if isinstance(exc, str) and _EXC_RE.fullmatch(exc) else ("other" if exc else None),
      "input_tokens": safe_int(result.get("n_input_tokens")), "output_tokens": safe_int(result.get("n_output_tokens")),
      "cache_read_tokens": safe_int(result.get("n_cache_tokens")),
      "cost_usd": round(result["cost_usd"], 6) if isinstance(result.get("cost_usd"), (int, float)) else None,
    })
    for phase in HARBOR_PHASES:
      row[phase + "_s"] = _span(d, phase)
    row["wall_s"] = row["agent_execution_s"]
    transcripts = sorted(res.parent.glob("agent/sessions/projects/*/*.jsonl"))
    row["transcripts"] = len(transcripts)
    row["run_id"] = None
    for path in transcripts:
      bench.main(["analyze", str(path), "--arm", args.arm, "--config-label", args.config_label,
                  "--block", args.block, "--out", str(out)])
      if row["run_id"] is None:
        row["run_id"] = bench.analyse(path, args.arm, args.config_label, args.block, None, False)["session"]["run_id"]
    bench._append_jsonl(out / "trials.jsonl", [row])
    added += 1
  say("recorded {} new Harbor trials from {}".format(added, job))
  return 0


REPORT_COLS = [("passed", "pass rate"), ("wall_s", "wall s"), ("launch_to_init_s", "startup s"),
               ("first_delta_s", "first output s"), ("ttft_s", "engine ttft s"),
               ("duration_api_s", "api s"), ("num_turns", "turns"), ("output_tokens", "output tokens"),
               ("cost_usd", "cost usd"), ("permission_denials", "denials")]


def cmd_report(args: argparse.Namespace) -> int:
  rows = []
  for folder in args.results:
    rows += bench._read_jsonl(Path(folder).expanduser() / "trials.jsonl")
  rows = [r for r in rows if r.get("kind") in ("task", "harbor", "desktop") and (not args.arm or r["arm"] in args.arm)]
  if not rows:
    print("no task trials found")
    return 1
  arms = sorted({r["arm"] for r in rows})
  tasks = sorted({r["task_id"] for r in rows})
  print("Medians per task. Pass rate: the share of trials whose tests all passed (Harbor: reward 1).")
  for task in tasks + ["(all tasks)"]:
    print("\n{}".format(task))
    print("  {:<16}".format("") + "".join("{:>18}".format(a) for a in arms))
    sel = {a: [r for r in rows if r["arm"] == a and task in (r["task_id"], "(all tasks)")] for a in arms}
    print("  {:<16}".format("trials") + "".join("{:>18}".format(len(sel[a])) for a in arms))
    for key, name in REPORT_COLS:
      cells = []
      for a in arms:
        if key == "passed":
          vals = [r["passed"] for r in sel[a] if isinstance(r.get("passed"), bool)]
          cells.append("{:.0%}".format(sum(vals) / len(vals)) if vals else "-")
        else:
          cells.append(bench._fmt(bench._median(r.get(key) for r in sel[a])))
      print("  {:<16}".format(name) + "".join("{:>18}".format(c) for c in cells))
  print("\nSettings observed:")
  for a in arms:
    sel = [r for r in rows if r["arm"] == a]
    print("  {}: engine {}, model {}, key source {}, effort flag {}, permission {}".format(
      a, *(bench._most_common(r.get(k) for r in sel) for k in
           ("engine_version", "model_requested", "key_source", "effort_flag", "permission_mode"))))
  print("\nRequest-level timing and cache behaviour: python3 bench.py report {}".format(" ".join(args.results)))
  return 0


def main(argv: Optional[List[str]] = None) -> int:
  parser = argparse.ArgumentParser(prog="runner", description=__doc__.split("\n")[0])
  sub = parser.add_subparsers(dest="command", required=True)

  def common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--arm", type=bench.label, required=True, help="environment label, e.g. personal-cli")
    p.add_argument("--config-label", type=bench.label, default="default")
    p.add_argument("--block", type=bench.label, default="b1")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--auth", choices=["inherit", "login", "api-key"], default="inherit",
                   help="login: drop ANTHROPIC_* key and URL variables so the claude.ai login is used")
    p.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                   help="extra variable for claude, e.g. CLAUDE_CODE_PROMPT_CACHE_TTL=1h")
    p.add_argument("--model", type=bench.label)
    p.add_argument("--effort", choices=sorted(bench.SAFE_EFFORT))
    p.add_argument("--claude", default="claude", help="path to the claude executable")
    p.add_argument("--isolated", action="store_true",
                   help="start claude without your MCP servers, so machines differ only in environment")

  for name, func in (("tasks", cmd_tasks), ("all", cmd_all)):
    p = sub.add_parser(name)
    common(p)
    p.add_argument("--tasks", help="comma-separated task ids (default: all)")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--keep", action="store_true", help="keep each task's working folder")
    if name == "all":
      p.add_argument("--protocol", default=str(ROOT / "protocol" / "stage1.json"))
    p.set_defaults(func=func)

  p = sub.add_parser("cache")
  common(p)
  p.add_argument("--protocol", default=str(ROOT / "protocol" / "stage1.json"))
  p.set_defaults(func=cmd_cache)

  p = sub.add_parser("desktop-prepare")
  p.add_argument("--tasks")
  p.add_argument("--work-dir", default=DEFAULT_WORK)
  p.set_defaults(func=cmd_desktop_prepare)

  p = sub.add_parser("desktop-grade")
  p.add_argument("--tasks")
  p.add_argument("--work-dir", default=DEFAULT_WORK)
  p.add_argument("--arm", type=bench.label, required=True, help="e.g. personal-desktop")
  p.add_argument("--config-label", type=bench.label, default="default")
  p.add_argument("--block", type=bench.label, default="b1")
  p.add_argument("--out", default=DEFAULT_OUT)
  p.add_argument("--settle-s", type=int, default=20, help=argparse.SUPPRESS)
  p.add_argument("--no-reset", action="store_true", help="leave the folders as the agent left them")
  p.add_argument("--auth", default="desktop", help=argparse.SUPPRESS)
  p.add_argument("--effort", default=None, help=argparse.SUPPRESS)
  p.set_defaults(func=cmd_desktop_grade)

  p = sub.add_parser("harbor-import")
  p.add_argument("job", help="a Harbor job folder, e.g. jobs/2026-12-06__10-00-00")
  p.add_argument("--arm", type=bench.label, required=True)
  p.add_argument("--config-label", type=bench.label, default="default")
  p.add_argument("--block", type=bench.label, default="b1")
  p.add_argument("--out", default=DEFAULT_OUT)
  p.add_argument("--auth", default="harbor", help=argparse.SUPPRESS)
  p.add_argument("--effort", default=None, help=argparse.SUPPRESS)
  p.set_defaults(func=cmd_harbor_import)

  p = sub.add_parser("selftest")
  p.add_argument("--tasks")
  p.set_defaults(func=cmd_selftest)

  p = sub.add_parser("report")
  p.add_argument("results", nargs="+")
  p.add_argument("--arm", action="append")
  p.set_defaults(func=cmd_report)

  args = parser.parse_args(argv)
  if getattr(args, "isolated", False) and args.config_label == "default":
    args.config_label = "isolated"
  if getattr(args, "out", None) and bench._in_git_tree(Path(args.out).expanduser()):
    print("refusing: results must not be written inside a git repository", file=sys.stderr)
    return 2
  return args.func(args)


if __name__ == "__main__":
  sys.exit(main())

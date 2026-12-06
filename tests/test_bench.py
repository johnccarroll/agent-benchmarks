"""Run with: python3 -m unittest discover -s tests"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bench  # noqa: E402

CANARY = "canary7f3a"
T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
PROTO = ROOT / "protocol" / "stage1.json"


def ts(seconds: float) -> str:
  return (T0 + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def prompt(name: str) -> str:
  return (ROOT / "protocol" / "prompts" / name).read_text(encoding="utf-8")


def synthetic(prompts, tier_a=True, read=(0, 1000), tag="", leak=False):
  """prompts: [(at_s, text, reply_text)]. read: cache-read tokens for turn 1 and for later turns.

  With leak=True every string field that is not needed for structure carries CANARY.
  """
  c = CANARY if leak else "x"
  common = {"cwd": "/home/" + c, "gitBranch": c, "sessionId": c, "version": "2.1.331" if not leak else c,
            "entrypoint": "claude-desktop" if not leak else c, "isSidechain": False}
  rows = [{"type": "custom-title", "customTitle": c + tag}]
  for n, (at, text, reply) in enumerate(prompts):
    rid = "req-%d" % n
    rows.append(dict(common, type="user", timestamp=ts(at), promptSource="sdk" if not leak else c,
                     permissionMode="default" if not leak else c, uuid=c,
                     message={"role": "user", "content": text}))
    if tier_a:
      rows.append({"type": "api-request", "id": rid, "timestamp": ts(at + 0.1), "requestDigest": "d%d%s" % (n, c),
                   "querySource": c, "params": {"model": c}})
    cached = read[0] if n == 0 else read[1]
    usage = {"input_tokens": 10, "cache_read_input_tokens": cached,
             "cache_creation_input_tokens": 1000 - cached, "output_tokens": 200,
             "output_tokens_details": {"thinking_tokens": 50},
             "service_tier": "standard" if not leak else c, "speed": "standard" if not leak else c,
             "inference_geo": c,
             "cache_creation": {"ephemeral_5m_input_tokens": 1000 - cached, "ephemeral_1h_input_tokens": 0}}
    base = dict(common, type="assistant", requestId="req_" + CANARY,
                requestedModel="claude-opus-9" if not leak else "claude-" + c,
                effort="medium" if not leak else c, promptCacheRequested="5m" if not leak else c)
    if tier_a:
      base["requestRef"] = rid
    msg = {"id": "msg_%d_%s" % (n, c), "model": "claude-opus-9" if not leak else "claude" + c + "-internal-gw",
           "usage": usage, "stop_reason": "end_turn" if not leak else c}
    rows.append(dict(base, timestamp=ts(at + 1.6), thinkingDurationMs=500,
                     message=dict(msg, content=[{"type": "thinking", "thinking": c}])))
    rows.append(dict(base, timestamp=ts(at + 3.1),
                     message=dict(msg, content=[{"type": "text", "text": reply}])))
  return rows


def stage1(gap_c=500, answer="7", read=(0, 1000)):
  return synthetic([(0, prompt("t1-short-answer.txt"), "benchmark-ok"),
                    (10, prompt("t1w-short-answer.txt"), "benchmark-warm"),
                    (30, prompt("t3-tool-fanout.txt"), answer),
                    (33.1 + gap_c, prompt("t1b-short-answer.txt"), "benchmark-ok-2")], read=read)


class Base(unittest.TestCase):
  def setUp(self):
    self._tmp = tempfile.TemporaryDirectory()
    self.tmp = Path(self._tmp.name)
    self.addCleanup(self._tmp.cleanup)
    self.n = 0

  def write(self, rows) -> Path:
    self.n += 1
    path = self.tmp / ("session%d.jsonl" % self.n)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path

  def run_cli(self, *argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
      code = bench.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class RequestTests(Base):
  def test_tier_a_timings(self):
    result = bench.analyse(self.write(synthetic([(0, "hello", "hi")])), "arm", "cfg", "b", None, False)
    self.assertEqual(result["session"]["metric_tier"], "A")
    req = result["requests"][0]
    self.assertAlmostEqual(req["pre_send_s"], 0.1)
    self.assertAlmostEqual(req["pre_generation_proxy_s"], 1.0)  # 1.6 - 0.5 - 0.1
    self.assertAlmostEqual(req["duration_s"], 3.0)
    self.assertAlmostEqual(req["output_tokens_per_s"], 100.0)  # 200 tokens / (3.0 - 1.0)
    self.assertEqual(req["output_visible_tokens"], 150)
    self.assertEqual(req["cache_ttl_requested"], "5m")
    self.assertAlmostEqual(result["turns"][0]["wall_s"], 3.1)

  def test_retry_time_is_not_booked_as_client_time(self):
    rows = synthetic([(0, "hello", "hi")])
    api = next(r for r in rows if r["type"] == "api-request")
    rows.append(dict(api, id="failed-first", timestamp=ts(0.05)))  # same digest, never answered
    api["timestamp"] = ts(20.0)
    for r in rows:
      if r["type"] == "assistant":
        r["timestamp"] = ts(bench.parse_ts(r["timestamp"]) - T0.timestamp() + 20)
    result = bench.analyse(self.write(rows), "arm", "cfg", "b", None, False)
    req, session = result["requests"][0], result["session"]
    self.assertEqual(req["attempts"], 2)
    self.assertAlmostEqual(req["pre_send_s"], 0.05)
    self.assertAlmostEqual(req["retry_wait_s"], 19.95)
    self.assertEqual((session["requests_retried"], session["requests_unanswered"]), (1, 1))
    self.assertAlmostEqual(result["turns"][0]["client_before_first_send_s"], 0.05)

  def test_locally_written_replies_are_not_requests(self):
    rows = synthetic([(0, "hello", "hi")])
    rows.append({"type": "assistant", "timestamp": ts(0), "isSidechain": False, "isApiErrorMessage": True,
                 "message": {"id": "local", "model": "<synthetic>", "usage": {"output_tokens": 0},
                             "content": [{"type": "text", "text": "x"}]}})
    session = bench.analyse(self.write(rows), "arm", "cfg", "b", None, False)["session"]
    self.assertEqual((session["requests"], session["api_error_messages"], session["metric_tier"]), (1, 1, "A"))

  def test_reply_without_request_ref_is_kept(self):
    rows = synthetic([(0, "a", "b"), (60, "c", "d")])
    for r in rows:
      if r["type"] == "assistant" and r.get("requestRef") == "req-1":
        del r["requestRef"]
    rows += synthetic([(120 + 60 * i, "e", "f") for i in range(20)])[1:]  # keep the ref share above 90%
    result = bench.analyse(self.write(rows), "arm", "cfg", "b", None, False)
    self.assertEqual(result["session"]["metric_tier"], "A")
    self.assertEqual(result["session"]["requests_without_send_time"], 1)
    self.assertEqual(result["turns"][1]["requests"], 1)

  def test_tier_b_falls_back_to_user_entry(self):
    result = bench.analyse(self.write(synthetic([(0, "hello", "hi")], tier_a=False)), "arm", "cfg", "b", None, False)
    self.assertEqual(result["session"]["metric_tier"], "B")
    self.assertIsNone(result["requests"][0]["pre_send_s"])
    self.assertAlmostEqual(result["requests"][0]["duration_s"], 3.1)

  def test_cache_reuse_removes_the_session_start_floor(self):
    # 400 tokens are read even at session start; a later full miss reads the same 400.
    turns = bench.analyse(self.write(stage1(read=(400, 400))), "arm", "cfg", "b", PROTO, False)["turns"]
    self.assertAlmostEqual(turns[2]["first_request_cache_read_share"], 400 / 1010, places=3)
    self.assertEqual(turns[2]["first_request_cache_reuse"], 0.0)
    hit = bench.analyse(self.write(stage1(read=(400, 1000))), "arm", "cfg", "b", PROTO, False)["turns"]
    self.assertGreater(hit[2]["first_request_cache_reuse"], 0.95)


class ProtocolTests(Base):
  def test_cells_gaps_and_answers(self):
    turns = bench.analyse(self.write(stage1(gap_c=200, answer="I found 7 files")), "arm", "cfg", "b", PROTO, False)["turns"]
    self.assertEqual([t["cell_id"] for t in turns], ["A-session-start", "W-warm-up", "B-within-1min", "C-after-8min"])
    self.assertEqual([t["passed"] for t in turns], [True, True, False, True])  # a sentence containing 7 is not "7"
    self.assertEqual([t["gap_ok"] for t in turns], [None, True, True, False])

  def test_extra_turn_does_not_shift_later_cells(self):
    rows = stage1()
    stray = dict(next(r for r in rows if r["type"] == "user"), timestamp=ts(5),
                 message={"role": "user", "content": "[Request interrupted by user]"})
    stray.pop("promptSource")
    result = bench.analyse(self.write(rows + [stray]), "arm", "cfg", "b", PROTO, False)
    cells = [t["cell_id"] for t in result["turns"]]
    self.assertEqual(cells, ["A-session-start", None, "W-warm-up", "B-within-1min", "C-after-8min"])
    self.assertEqual(result["session"]["protocol_turns_matched"], 4)

  def test_prompt_with_injected_reminder_block_still_matches(self):
    rows = stage1()
    first = next(r for r in rows if r["type"] == "user")
    first["message"]["content"] = [
      {"type": "text", "text": "<system-reminder>context</system-reminder>"},
      {"type": "text", "text": "  " + prompt("t1-short-answer.txt")}]
    turns = bench.analyse(self.write(rows), "arm", "cfg", "b", PROTO, False)["turns"]
    self.assertEqual(turns[0]["cell_id"], "A-session-start")

  def test_fixture_answer_is_seven(self):
    count = sum(line.startswith("def parse_")
                for f in (ROOT / "fixture" / "src").glob("*.py")
                for line in f.read_text(encoding="utf-8").splitlines())
    self.assertEqual(count, 7)

  def test_find_by_protocol_wherever_the_session_ran(self):
    project = self.tmp / "projects" / "-some-worktree-slug"
    project.mkdir(parents=True)
    (project / "other.jsonl").write_text(json.dumps(synthetic([(0, "unrelated", "x")])[1]) + "\n")
    target = project / "target.jsonl"
    target.write_text("\n".join(json.dumps(r) for r in stage1()) + "\n", encoding="utf-8")
    os.utime(project / "other.jsonl", (target.stat().st_mtime + 5,) * 2)  # newer, but not the protocol
    code, out, err = self.run_cli("find", "--protocol", PROTO, "--projects-dir", self.tmp / "projects")
    self.assertEqual((code, out.strip()), (0, str(target)))
    self.assertIn("4 of 4 prompts found", err)

  def test_empty_transcript_argument_is_a_clean_error(self):
    code, _, err = self.run_cli("probe", "")
    self.assertEqual(code, 2)
    self.assertIn("no transcript file", err)


class PrivacyTests(Base):
  def test_no_transcript_string_reaches_files_or_terminal(self):
    path = self.write(synthetic([(0, CANARY, CANARY), (60, CANARY, CANARY)], leak=True))
    out_dir = self.tmp / "out"
    printed = ""
    for argv in (["analyze", path, "--arm", "a", "--out", out_dir], ["probe", path],
                 ["report", out_dir, "--baseline", "a"]):
      code, out, err = self.run_cli(*argv)
      self.assertEqual(code, 0, err)
      printed += out + err
    written = "".join(p.read_text(encoding="utf-8") for p in out_dir.iterdir())
    self.assertNotIn(CANARY, written + printed)
    self.assertIn('"model_responding": "other"', written)  # claude<x>-internal-gw is not a public model ID
    self.assertIn('"entrypoint": "other"', written)

  def test_model_allow_list(self):
    self.assertEqual(bench.safe_model("claude-fable-5-2"), "claude-fable-5-2")
    self.assertEqual(bench.safe_model("us.anthropic.claude-sonnet-5-5-v1:0"), "us.anthropic.claude-sonnet-5-5-v1:0")
    for alias in ("claude-acme-corp-internal-gw", "claudeinternalhostname01", "claude-opus-5\n", "gpt-x"):
      self.assertEqual(bench.safe_model(alias), "other")

  def test_labels_are_restricted(self):
    with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
      bench.main(["analyze", "x", "--arm", "has space/slash", "--out", str(self.tmp)])

  def test_internal_ids_go_to_a_separate_file_and_never_into_a_git_tree(self):
    path = self.write(synthetic([(0, "x", "y")]))
    out = self.tmp / "out"
    self.assertEqual(self.run_cli("analyze", path, "--arm", "a", "--out", out, "--internal")[0], 0)
    self.assertNotIn(CANARY, (out / "requests.jsonl").read_text(encoding="utf-8"))
    row = json.loads((out / "requests.internal.jsonl").read_text(encoding="utf-8").splitlines()[0])
    self.assertEqual(row["request_id"], "req_" + CANARY)
    repo = self.tmp / "repo"
    (repo / ".git").mkdir(parents=True)
    self.assertEqual(self.run_cli("analyze", path, "--arm", "a", "--out", repo / "results", "--internal")[0], 2)
    self.assertFalse((repo / "results").exists())


def turn(cell, reuse, gap_ok=True):
  return {"cell_id": cell, "first_request_cache_reuse": reuse, "gap_ok": gap_ok}


class DiagnoseTests(unittest.TestCase):
  def text(self, turns):
    return " ".join(bench.diagnose(turns, [{"cache_ttl_requested": "5m"}]))

  def test_five_minute_lifetime(self):
    self.assertIn("five-minute lifetime is in effect",
                  self.text([turn("B-within-1min", 0.97), turn("C-after-8min", 0.02)]))

  def test_longer_lifetime(self):
    self.assertIn("longer than five minutes", self.text([turn("B-within-1min", 0.97), turn("C-after-8min", 0.96)]))

  def test_caching_not_effective(self):
    out = self.text([turn("B-within-1min", 0.0), turn("C-after-8min", 0.0)])
    self.assertIn("not effective", out)
    self.assertNotIn("five-minute lifetime is in effect", out)

  def test_inconsistent_routing(self):
    self.assertIn("not routed consistently", self.text([turn("B-within-1min", s) for s in (0.98, 0.05, 0.97)]))

  def test_early_miss_is_not_called_expiry(self):
    out = self.text([turn("B-within-1min", 0.97), turn("C0-after-3min", 0.03), turn("C-after-8min", 0.03)])
    self.assertIn("not expiry", out)

  def test_wrong_gap_is_left_out(self):
    out = self.text([turn("B-within-1min", 0.97), turn("C-after-8min", 0.02, gap_ok=False)])
    self.assertNotIn("five-minute lifetime is in effect", out)
    self.assertIn("wrong idle gap", out)


class ReportTests(Base):
  def record(self, arm, label, slow, count, **kw):
    for _ in range(count):
      self.n += 1
      rows = synthetic([(0, "a", "b"), (30, "c", "d")], tag=str(self.n), **kw)
      if slow:  # every reply arrives 2 s later
        for r in rows:
          if r["type"] == "assistant":
            r["timestamp"] = ts(bench.parse_ts(r["timestamp"]) - T0.timestamp() + 2.0)
      self.run_cli("analyze", self.write(rows), "--arm", arm, "--config-label", label, "--out", self.tmp / "out")

  def test_by_arm_with_interval(self):
    self.record("personal-desktop", "as-configured", False, 5)
    self.record("work-desktop", "as-configured", True, 5)
    code, out, _ = self.run_cli("report", self.tmp / "out")
    self.assertEqual(code, 0)
    self.assertIn("| Time before generation, proxy (s) | 1.00 | 3.00 (3.00x, 3.00 to 3.00) |", out)
    self.assertIn("## work-desktop", out)

  def test_before_after_by_config_label(self):
    self.record("work-desktop", "before", True, 2)
    self.record("work-desktop", "after", False, 2)
    self.record("personal-desktop", "as-configured", False, 2)
    args = ("report", self.tmp / "out", "--by", "config_label", "--arm", "work-desktop")
    code, out, _ = self.run_cli(*args, "--baseline", "before")
    self.assertEqual(code, 0)
    self.assertIn("| Layer | before | after |", out)
    self.assertIn("no intervals", out)
    self.assertNotIn("as-configured", out)
    code, _, err = self.run_cli(*args)  # the baseline must be named, so the ratio cannot silently flip
    self.assertEqual(code, 2)
    self.assertIn("--baseline must name one of: after, before", err)

  def test_same_transcript_is_recorded_once(self):
    path = self.write(synthetic([(0, "a", "b")]))
    for _ in range(2):
      self.run_cli("analyze", path, "--arm", "personal-desktop", "--out", self.tmp / "out")
    self.assertEqual(len((self.tmp / "out" / "sessions.jsonl").read_text().splitlines()), 1)

  def test_mixed_tiers_are_flagged_and_system_turns_left_out(self):
    self.record("personal-desktop", "as-configured", False, 1)
    self.record("work-desktop", "as-configured", False, 1, tier_a=False)
    rows = synthetic([(0, "a", "b"), (30, "c", "d")], tag="sys")
    [r for r in rows if r["type"] == "user"][1]["promptSource"] = "system"
    self.run_cli("analyze", self.write(rows), "--arm", "personal-desktop", "--out", self.tmp / "out")
    _, out, _ = self.run_cli("report", self.tmp / "out")
    self.assertIn("different metric tiers", out)
    turns = [json.loads(l) for l in (self.tmp / "out" / "turns.jsonl").read_text().splitlines()]
    self.assertEqual(sum(t["prompt_source"] == "system" for t in turns), 1)


if __name__ == "__main__":
  unittest.main()

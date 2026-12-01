"""Run with: python3 -m unittest discover -s tests"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bench  # noqa: E402

CANARY = "CANARY7f3a"
T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def ts(seconds: float) -> str:
  return (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def synthetic(prompts, tier_a=True):
  """A transcript with CANARY in every free-text field. prompts: [(at_s, text, reply_text)]."""
  common = {"cwd": "/home/" + CANARY, "gitBranch": CANARY, "sessionId": CANARY, "version": "2.1.331",
            "entrypoint": "claude-desktop", "isSidechain": False}
  rows = [{"type": "custom-title", "customTitle": CANARY}]
  for n, (at, text, reply) in enumerate(prompts):
    rid = "req-%d" % n
    rows.append(dict(common, type="user", timestamp=ts(at), promptSource="sdk", permissionMode="default",
                     uuid=CANARY, message={"role": "user", "content": text}))
    if tier_a:
      rows.append({"type": "api-request", "id": rid, "timestamp": ts(at + 0.1), "requestDigest": "d%d" % n,
                   "querySource": CANARY, "params": {"model": CANARY}})
    usage = {"input_tokens": 10, "cache_read_input_tokens": 900 if n else 0,
             "cache_creation_input_tokens": 90 if n else 990, "output_tokens": 200,
             "output_tokens_details": {"thinking_tokens": 50}, "service_tier": "standard", "speed": "standard",
             "inference_geo": CANARY,
             "cache_creation": {"ephemeral_5m_input_tokens": 90 if n else 990, "ephemeral_1h_input_tokens": 0}}
    base = dict(common, type="assistant", requestId="req_" + CANARY, requestedModel="claude-test-1",
                effort="medium", promptCacheRequested="5m")
    if tier_a:
      base["requestRef"] = rid
    msg = {"id": "msg_%d_%s" % (n, CANARY), "model": "corp-alias-" + CANARY, "usage": usage,
           "stop_reason": "end_turn"}
    rows.append(dict(base, timestamp=ts(at + 1.6), thinkingDurationMs=500,
                     message=dict(msg, content=[{"type": "thinking", "thinking": CANARY}])))
    rows.append(dict(base, timestamp=ts(at + 3.1),
                     message=dict(msg, content=[{"type": "text", "text": reply}])))
  return rows


def write(tmp: Path, rows) -> Path:
  path = tmp / "session.jsonl"
  path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
  return path


class AnalyseTests(unittest.TestCase):
  def setUp(self):
    self._tmp = tempfile.TemporaryDirectory()
    self.tmp = Path(self._tmp.name)
    self.addCleanup(self._tmp.cleanup)

  def test_tier_a_timings(self):
    path = write(self.tmp, synthetic([(0, "hello " + CANARY, "hi " + CANARY)]))
    result = bench.analyse(path, "arm", "cfg", "", None, False)
    self.assertEqual(result["session"]["metric_tier"], "A")
    req = result["requests"][0]
    self.assertAlmostEqual(req["pre_send_s"], 0.1)
    self.assertAlmostEqual(req["pre_generation_proxy_s"], 1.0)  # 1.6 - 0.5 - 0.1
    self.assertAlmostEqual(req["duration_s"], 3.0)
    self.assertAlmostEqual(req["output_tokens_per_s"], 100.0)  # 200 tokens / (3.0 - 1.0)
    self.assertEqual(req["output_visible_tokens"], 150)
    self.assertEqual(req["cache_ttl_requested"], "5m")
    self.assertAlmostEqual(result["turns"][0]["wall_s"], 3.1)

  def test_locally_written_replies_are_not_requests(self):
    rows = synthetic([(0, "hello", "hi")])
    rows.append({"type": "assistant", "timestamp": ts(0), "isSidechain": False, "isApiErrorMessage": True,
                 "message": {"id": "local", "model": "<synthetic>", "usage": {"output_tokens": 0},
                             "content": [{"type": "text", "text": CANARY}]}})
    result = bench.analyse(write(self.tmp, rows), "arm", "cfg", "", None, False)
    self.assertEqual(result["session"]["requests"], 1)
    self.assertEqual(result["session"]["api_error_messages"], 1)
    self.assertEqual(result["session"]["metric_tier"], "A")

  def test_tier_b_falls_back_to_user_entry(self):
    path = write(self.tmp, synthetic([(0, "hello", "hi")], tier_a=False))
    result = bench.analyse(path, "arm", "cfg", "", None, False)
    self.assertEqual(result["session"]["metric_tier"], "B")
    self.assertIsNone(result["requests"][0]["pre_send_s"])
    self.assertAlmostEqual(result["requests"][0]["duration_s"], 3.1)

  def test_protocol_cells_gaps_and_pass(self):
    proto = ROOT / "protocol" / "stage1.json"
    prompt = lambda name: (ROOT / "protocol" / "prompts" / name).read_text(encoding="utf-8")
    rows = synthetic([
      (0, prompt("t1-short-answer.txt"), "benchmark-ok"),
      (30, "  " + prompt("t3-tool-fanout.txt"), "8"),  # wrong answer, extra whitespace
      (200, prompt("t1b-short-answer.txt"), "benchmark-ok-2"),  # gap far too short
    ])
    turns = bench.analyse(write(self.tmp, rows), "arm", "cfg", "", proto, False)["turns"]
    self.assertEqual([t["cell_id"] for t in turns], ["A-session-start", "B-within-1min", "C-after-8min"])
    self.assertEqual([t["prompt_match"] for t in turns], [True, True, True])
    self.assertEqual([t["passed"] for t in turns], [True, False, True])
    self.assertEqual([t["gap_ok"] for t in turns], [None, True, False])
    self.assertAlmostEqual(turns[1]["first_request_cache_read_share"], 0.9)

  def test_shareable_output_never_contains_input_strings(self):
    path = write(self.tmp, synthetic([(0, CANARY, CANARY), (60, CANARY, CANARY)]))
    out = self.tmp / "out"
    self.assertEqual(bench.main(["analyze", str(path), "--arm", "a", "--out", str(out)]), 0)
    written = "".join(p.read_text(encoding="utf-8") for p in out.iterdir())
    self.assertNotIn(CANARY, written)
    self.assertIn('"model_responding": "other"', written)
    self.assertIn('"inference_geo": "other"', written)

  def test_internal_mode_adds_ids_and_refuses_git_tree(self):
    path = write(self.tmp, synthetic([(0, "x", "y")]))
    out = self.tmp / "out"
    self.assertEqual(bench.main(["analyze", str(path), "--arm", "a", "--out", str(out), "--internal"]), 0)
    row = json.loads((out / "requests.jsonl").read_text(encoding="utf-8").splitlines()[0])
    self.assertEqual(row["request_id"], "req_" + CANARY)
    repo = self.tmp / "repo"
    (repo / ".git").mkdir(parents=True)
    code = bench.main(["analyze", str(path), "--arm", "a", "--out", str(repo / "results"), "--internal"])
    self.assertEqual(code, 2)
    self.assertFalse((repo / "results").exists())

  def test_fixture_answer_is_seven(self):
    count = sum(line.startswith("def parse_")
                for f in (ROOT / "fixture" / "src").glob("*.py")
                for line in f.read_text(encoding="utf-8").splitlines())
    self.assertEqual(count, 7)


def turn(cell, share, gap_ok=True):
  return {"cell_id": cell, "first_request_cache_read_share": share, "gap_ok": gap_ok, "prompt_match": True}


class DiagnoseTests(unittest.TestCase):
  def text(self, turns, sessions=({"cache_ttl_requested": "5m", "requests_unanswered": 0},)):
    return " ".join(bench.diagnose(turns, list(sessions)))

  def test_five_minute_lifetime(self):
    out = self.text([turn("B-within-1min", 0.97), turn("C-after-8min", 0.02)])
    self.assertIn("five-minute lifetime is in effect", out)

  def test_longer_lifetime(self):
    out = self.text([turn("B-within-1min", 0.97), turn("C-after-8min", 0.96)])
    self.assertIn("longer than five minutes", out)

  def test_caching_not_effective(self):
    out = self.text([turn("B-within-1min", 0.0), turn("C-after-8min", 0.0)])
    self.assertIn("not effective", out)
    self.assertNotIn("five-minute lifetime is in effect", out)

  def test_inconsistent_routing(self):
    out = self.text([turn("B-within-1min", s) for s in (0.98, 0.05, 0.97)])
    self.assertIn("not routed consistently", out)

  def test_early_miss_is_not_called_expiry(self):
    out = self.text([turn("B-within-1min", 0.97), turn("C0-after-3min", 0.03), turn("C-after-8min", 0.03)])
    self.assertIn("not expiry", out)

  def test_off_protocol_gap_is_excluded(self):
    out = self.text([turn("B-within-1min", 0.97), turn("C-after-8min", 0.02, gap_ok=False)])
    self.assertNotIn("five-minute lifetime is in effect", out)
    self.assertIn("off protocol", out)


class ReportTests(unittest.TestCase):
  def setUp(self):
    self._tmp = tempfile.TemporaryDirectory()
    self.tmp = Path(self._tmp.name)
    self.addCleanup(self._tmp.cleanup)

  def run_report(self, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
      code = bench.main(["report", str(self.tmp / "out"), *argv])
    return code, buf.getvalue()

  def record(self, arm, label, slow, count):
    for i in range(count):
      rows = synthetic([(0, "a", "b"), (30, "c", "d")])
      if slow:  # shift every reply 2 s later
        for r in rows:
          if r["type"] == "assistant":
            r["timestamp"] = ts((bench.parse_ts(r["timestamp"]) - T0.timestamp()) + 2.0)
      path = write(self.tmp, rows)
      with contextlib.redirect_stdout(io.StringIO()):
        bench.main(["analyze", str(path), "--arm", arm, "--config-label", label, "--out", str(self.tmp / "out")])

  def test_by_arm_with_interval(self):
    self.record("personal-desktop", "as-configured", False, 5)
    self.record("work-desktop", "as-configured", True, 5)
    code, out = self.run_report()
    self.assertEqual(code, 0)
    self.assertRegex(out, r"Time before generation, proxy \(s\) \| 1\.00 \| 3\.00 \| 3\.00x \(3\.00 to 3\.00\)")
    self.assertIn("## work-desktop", out)

  def test_before_after_by_config_label(self):
    self.record("work-desktop", "before", True, 2)
    self.record("work-desktop", "after", False, 2)
    self.record("personal-desktop", "as-configured", False, 2)
    code, out = self.run_report("--by", "config_label", "--arm", "work-desktop", "--baseline", "before")
    self.assertEqual(code, 0)
    self.assertIn("| Layer | before | after | after / before |", out)
    self.assertIn("no confidence intervals", out)
    self.assertNotIn("as-configured", out)


if __name__ == "__main__":
  unittest.main()

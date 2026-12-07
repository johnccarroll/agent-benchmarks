import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import runner  # noqa: E402
import test_bench  # noqa: E402

FAKE = str(ROOT / "tests" / "fake_claude.py")
CANARY = "canary7f3a"


class RunnerTests(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.out = Path(self.tmp.name, "results")
    self.saved = dict(os.environ)

  def tearDown(self):
    os.environ.clear()
    os.environ.update(self.saved)
    self.tmp.cleanup()

  def run_cli(self, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
      code = runner.main(list(argv))
    return code, buf.getvalue()

  def trials(self):
    return [json.loads(line) for line in (self.out / "trials.jsonl").read_text().splitlines()]

  def task(self, *extra):
    return self.run_cli("tasks", "--arm", "test-arm", "--tasks", "fix-quoted-csv", "--claude", FAKE,
                        "--out", str(self.out), *extra)

  def test_solved_task_passes_and_records_numbers_only(self):
    os.environ["FAKE_SOLVE"] = str(runner.SUITE / "tasks" / "fix-quoted-csv" / "solution")
    code, printed = self.task()
    self.assertEqual(code, 0)
    row = self.trials()[0]
    self.assertTrue(row["passed"])
    self.assertEqual((row["hidden_tests"], row["hidden_failed"]), (6, 0))
    self.assertEqual(row["key_source"], "none")
    self.assertEqual(row["models_used"], ["claude-opus-5-5", "other"])
    self.assertEqual(row["service_tier"], "other")
    self.assertEqual((row["permission_denials"], row["hooks_before_init"], row["mcp_servers"]), (1, 1, 1))
    self.assertEqual(row["ttft_s"], 0.4)
    self.assertGreater(row["files_changed"], 0)
    self.assertIsNotNone(row["first_delta_s"])
    self.assertNotIn(CANARY, (self.out / "trials.jsonl").read_text())
    self.assertNotIn(CANARY, printed)

  def test_unsolved_task_fails(self):
    self.task()
    row = self.trials()[0]
    self.assertFalse(row["passed"])
    self.assertEqual(row["files_changed"], 0)

  def test_auth_mismatch_stops(self):
    with self.assertRaises(SystemExit):
      self.task("--auth", "api-key")
    os.environ["FAKE_KEY_SOURCE"] = "ANTHROPIC_API_KEY"
    with self.assertRaises(SystemExit):
      self.task("--auth", "login")

  def test_child_env(self):
    os.environ.update({"CLAUDE_CODE_SESSION_ID": "x", "CLAUDECODE": "1", "ANTHROPIC_API_KEY": "k",
                       "ANTHROPIC_BASE_URL": "u"})
    env = runner.child_env("inherit", ["CLAUDE_CODE_PROMPT_CACHE_TTL=1h"])
    self.assertNotIn("CLAUDE_CODE_SESSION_ID", env)
    self.assertNotIn("CLAUDECODE", env)
    self.assertEqual((env["ANTHROPIC_API_KEY"], env["CLAUDE_CODE_PROMPT_CACHE_TTL"]), ("k", "1h"))
    env = runner.child_env("login", [])
    self.assertNotIn("ANTHROPIC_API_KEY", env)
    self.assertNotIn("ANTHROPIC_BASE_URL", env)

  def test_isolated_flag(self):
    args = argparse.Namespace(claude="claude", model=None, effort=None, isolated=True)
    self.assertIn("--strict-mcp-config", runner.claude_cmd(args))

  def test_session_keeps_one_process_across_turns(self):
    args = argparse.Namespace(claude=FAKE, model=None, effort=None, isolated=False, auth="inherit", env=[])
    turns = runner.run_session(args, [("one", 0), ("two", 0.1), ("three", 0)], Path(self.tmp.name), 60)
    self.assertEqual(len(turns), 3)
    self.assertEqual({t["_session_id"] for t in turns}, {"fake-session-0001"})
    self.assertIsNotNone(turns[0]["launch_to_init_s"])
    self.assertEqual(turns[-1]["exit_code"], 0)
    self.assertFalse(any(t["timed_out"] for t in turns))
    self.assertNotIn(CANARY, json.dumps([{k: v for k, v in t.items() if k != "_session_id"} for t in turns]))

  def test_results_in_git_tree_refused(self):
    code, _ = self.run_cli("tasks", "--arm", "a", "--claude", FAKE, "--out", str(ROOT / "results"))
    self.assertEqual(code, 2)

  def test_selftest(self):
    code, printed = self.run_cli("selftest")
    self.assertEqual(code, 0, printed)

  def test_desktop_prepare_and_grade(self):
    work = Path(self.tmp.name, "work")
    projects = Path(self.tmp.name, "config", "projects")
    os.environ["CLAUDE_CONFIG_DIR"] = str(projects.parent)
    grade = ("desktop-grade", "--arm", "personal-desktop", "--tasks", "fix-quoted-csv", "--work-dir", str(work),
             "--out", str(self.out), "--settle-s", "0")
    self.run_cli("desktop-prepare", "--tasks", "fix-quoted-csv", "--work-dir", str(work))
    folder = (work / "fix-quoted-csv").resolve()
    self.assertTrue((folder / ".claude" / "settings.json").exists())
    self.assertFalse(any(folder.rglob("test_hidden*")))
    _, printed = self.run_cli(*grade)
    self.assertIn("press Run now", printed)

    runner.shutil.copytree(str(runner.SUITE / "tasks" / "fix-quoted-csv" / "solution"), str(folder),
                           dirs_exist_ok=True)
    session = projects / runner._slug(folder)
    session.mkdir(parents=True)
    (session / "s.jsonl").write_text("\n".join(json.dumps(r) for r in test_bench.synthetic(
      [(0, "task prompt", "done " + CANARY), (40, "follow-up", "ok")], leak=False)) + "\n")
    code, printed = self.run_cli(*grade)
    self.assertEqual(code, 0, printed)
    row = self.trials()[0]
    self.assertEqual((row["kind"], row["passed"], row["prompts"]), ("desktop", True, 2))
    self.assertEqual(row["entrypoint"], "claude-desktop")
    self.assertGreater(row["wall_s"], 0)
    self.assertNotIn(CANARY, (self.out / "trials.jsonl").read_text())
    self.assertNotIn(CANARY, printed)
    self.assertFalse((folder / "tests" / "test_quoted.py").exists(), "folder was not reset")
    _, printed = self.run_cli(*grade)
    self.assertIn("press Run now", printed)
    self.assertEqual(len(self.trials()), 1)

  def test_harbor_import(self):
    job = Path(self.tmp.name, "job")
    for n, (task, reward, exc) in enumerate((("tb-task", 1.0, None), (CANARY + " bad name", 0.0, CANARY + "!"))):
      trial = job / "trial{}".format(n)
      trial.mkdir(parents=True)
      (trial / "result.json").write_text(json.dumps({
        "id": "trial-{}".format(n), "trial_name": CANARY, "task_name": task,
        "agent_info": {"name": "claude-code", "version": "2.1.337"},
        "config": {"agent": {"model_name": "anthropic/claude-opus-5-5"}},
        "agent_result": {"n_input_tokens": 10, "n_output_tokens": 20, "cost_usd": 0.5},
        "verifier_result": {"rewards": {"reward": reward}},
        "exception_info": {"exception_type": exc, "exception_message": CANARY} if exc else None,
        "agent_execution": {"started_at": "2026-12-06T10:00:00Z", "finished_at": "2026-12-06T10:01:30Z"}}))
    self.run_cli("harbor-import", str(job), "--arm", "tb", "--out", str(self.out))
    self.run_cli("harbor-import", str(job), "--arm", "tb", "--out", str(self.out))
    rows = self.trials()
    self.assertEqual(len(rows), 2)
    self.assertEqual([r["task_id"] for r in rows], ["tb-task", "other"])
    self.assertEqual([r["passed"] for r in rows], [True, False])
    self.assertEqual(rows[0]["wall_s"], 90.0)
    self.assertEqual(rows[0]["model_requested"], "claude-opus-5-5")
    self.assertEqual(rows[1]["exception"], "other")
    self.assertNotIn(CANARY, (self.out / "trials.jsonl").read_text())
    code, printed = self.run_cli("report", str(self.out))
    self.assertEqual(code, 0)
    self.assertIn("tb-task", printed)


if __name__ == "__main__":
  unittest.main()

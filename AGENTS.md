# AGENTS.md

Benchmarks for AI coding agents across environments. First use case: Claude Code
desktop Code tab, personal machine versus a work machine behind an LLM gateway.

## Rules that are easy to break

- **`bench.py` stays one file, standard library only, Python 3.8+.** No dependencies, no
  install step, no network calls, no subprocesses. This is the safety case for running it
  on a locked-down machine; `SECURITY.md` states it.
- **`runner.py` is the only file that starts processes,** and only `claude` and
  `python3 -m unittest`. Same standard-library and Python 3.8+ rules as `bench.py`; it
  imports `bench` for every allow-list. New output fields pass through `safe_*` like
  `bench.py`'s, and the canary test with `tests/fake_claude.py` must still pass.
- **Nothing read from a transcript reaches output except through a `safe_*` function.**
  A new output field needs an allow-list or a numeric type, and the canary test must still
  pass. Request IDs and absolute times only under `--internal`.
- **Guard on field presence, never on version strings.** The transcript format is internal
  to Claude Code and changes between engine versions.
- **Never commit results or `research/`.** Both are git-ignored. Results from a work
  machine never go in this repo at all.
- **`suite/` is part of the benchmark.** Changing a task, its hidden tests or the project
  changes what runs measure; keep `python3 runner.py selftest` passing (each task fails on
  the project and passes with its `solution/`).
- **`fixture/` and `protocol/prompts/` are part of the protocol.** Sessions are matched to a
  protocol by a hash of each prompt file, so editing a prompt orphans earlier sessions, and
  editing the fixture can change an expected answer. Update the protocol and the fixture test together.
- **Judge cache hits with `cache_reuse`, not `cache_read_share`.** A shared prefix is read from
  cache even at session start, so the raw share never reaches 0.

## Commands

- Tests: `python3 -m unittest discover -s tests`
- Try it: `python3 bench.py probe "$(python3 bench.py find --protocol protocol/stage1.json)" --protocol protocol/stage1.json`
- Task self-check (no model): `python3 runner.py selftest`
- Unattended run (spends usage): `python3 runner.py all --arm <label>`; see `docs/runner.md`
- First desktop run on a machine: follow `docs/testing.md`
- Desktop tasks: `python3 runner.py desktop-prepare`, Run now in the app, then
  `python3 runner.py desktop-grade --arm <label>`; see `docs/desktop.md`

## Where things are

- Plan and research (local only): `research/reports/Benchmark plan v3.md`

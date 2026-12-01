# AGENTS.md

Benchmarks for AI coding agents across environments. First use case: Claude Code
desktop Code tab, personal machine versus a work machine behind an LLM gateway.

## Rules that are easy to break

- **`bench.py` stays one file, standard library only, Python 3.8+.** No dependencies, no
  install step, no network calls, no subprocesses. This is the safety case for running it
  on a locked-down machine; `SECURITY.md` states it.
- **Nothing read from a transcript reaches output except through a `safe_*` function.**
  A new output field needs an allow-list or a numeric type, and the canary test must still
  pass. Request IDs and absolute times only under `--internal`.
- **Guard on field presence, never on version strings.** The transcript format is internal
  to Claude Code and changes between engine versions.
- **Never commit results or `research/`.** Both are git-ignored. Results from a work
  machine never go in this repo at all.
- **`fixture/` contents are part of the protocol.** Changing a file there can change a
  task's expected answer in `protocol/stage1.json`; update both and the fixture test.

## Commands

- Tests: `python3 -m unittest discover -s tests`
- Try it: `python3 bench.py probe "$(python3 bench.py find fixture)"`

## Where things are

- Plan and research (local only): `research/reports/Benchmark plan v3.md`

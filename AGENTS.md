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
- **`fixture/` and `protocol/prompts/` are part of the protocol.** Sessions are matched to a
  protocol by a hash of each prompt file, so editing a prompt orphans earlier sessions, and
  editing the fixture can change an expected answer. Update the protocol and the fixture test together.
- **Judge cache hits with `cache_reuse`, not `cache_read_share`.** A shared prefix is read from
  cache even at session start, so the raw share never reaches 0.

## Commands

- Tests: `python3 -m unittest discover -s tests`
- Try it: `python3 bench.py probe "$(python3 bench.py find --protocol protocol/stage1.json)" --protocol protocol/stage1.json`
- First real run on a machine: follow `docs/testing.md`

## Where things are

- Plan and research (local only): `research/reports/Benchmark plan v3.md`

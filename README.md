# agent-benchmarks

Benchmarks for AI coding agents: where the seconds go between sending a prompt
and getting the work back, compared across environments, models and settings.

The first use case compares Claude Code in two environments (for example a
personal machine on a Claude subscription and a work machine behind an LLM
gateway), starting with the Claude desktop app's Code tab.

It does not drive the app. You run a short fixed prompt script by hand, and
`bench.py` reads the session file Claude Code already wrote and turns it into
numbers: time before generation starts, output speed, tool time, turn time,
prompt-cache behaviour, and the settings in force (model, effort, engine
version, cache lifetime).

## Safety properties

- One Python file, standard library only, Python 3.8+. No install step.
- Makes no network calls. Reads the transcript you point it at; writes only to
  the results directory you name.
- Output contains numbers, booleans and values from fixed allow-lists. No
  prompt or response text, paths, branch names, account IDs or hostnames. A
  model name that is not a public Anthropic model ID is written as `other`.
  `tests/test_bench.py` plants a canary string in every text field of a
  synthetic transcript and asserts it never reaches the output.
- `--internal` is the one exception: it adds request IDs and absolute
  timestamps so a gateway team can match requests to their logs. It refuses to
  write inside a git repository.

Keep results from a work machine out of this repository. `results/` and
`*.jsonl` are git-ignored as a backstop.

## Before running on a work machine

Ask whether a personal read-only script may run there, and whether the platform
team already collects the desktop app's telemetry. See `SECURITY.md`.

## Stage 0: what does this build record? (half a day)

In the desktop app, start a new Code session with this repo's `fixture/` folder
as the working folder, and run the three-turn script in `protocol/stage1.json`:

1. Paste `protocol/prompts/t1-short-answer.txt`. Wait for the reply.
2. Within a minute, paste `protocol/prompts/t3-tool-fanout.txt`. Wait.
3. Wait 8 minutes, then paste `protocol/prompts/t1b-short-answer.txt`.

Then:

```bash
python3 bench.py find fixture
```

```bash
python3 bench.py probe "$(python3 bench.py find fixture)"
```

`probe` prints which fields the build records, a metric tier, and one line per
turn with the idle gap, cache lifetime requested, and share of input read from
cache. On a path with a five-minute cache lifetime, turn 3 should show a low
cache-read share; with one hour it should stay high. If turn 2 is already low,
caching is not working through that path at all.

If `find` reports nothing, the build stores sessions elsewhere: see
`docs/stage0.md` for a check that needs no cloned code.

| Tier | Meaning |
|---|---|
| A | Per-request send times recorded. All metrics available. |
| B | Replies and token usage only. Cache, speed and turn time are valid; pre-send time is not available and request start is approximated. |
| C | No usable transcript. See `docs/stage0.md` for fallbacks. |

## Stage 1: first comparison (1 to 2 days)

Run the same three-turn script three times per environment, each in a fresh
session, then record each one:

```bash
python3 bench.py analyze "$(python3 bench.py find fixture)" --arm personal-desktop --protocol protocol/stage1.json --block d1-am --out ~/bench-results
```

Use `--arm work-desktop` on the other machine. Copy the two results folders
side by side and print the comparison:

```bash
python3 bench.py report ~/bench-results ~/bench-results-work
```

The table has one row per layer, one column per environment, and a ratio. With
three sessions per arm these are medians only: enough to see a large effect,
not to put an interval on a small one.

## Stage 2: more sessions, more cells

`protocol/stage2.json` is a five-turn script that adds a long-generation task
(for output speed) and a 3 to 4 minute idle gap (to tell cache expiry apart
from idle-connection effects). Use it with `--protocol protocol/stage2.json`.

With five or more sessions per group, `report` adds a 95% interval to each
ratio, computed by resampling whole sessions.

## Reading the cache diagnosis

Under each group, `report` prints the settings it observed (model, effort,
engine version, cache lifetime requested) and a plain-language reading of the
cache cells:

| Pattern | Reading |
|---|---|
| Follow-up within a minute misses | Caching is not effective on this path |
| Within a minute sometimes hits, sometimes misses | Requests are not routed consistently |
| Hits at 1 minute, misses at 3 to 4 minutes | Not expiry: idle-connection or routing effect |
| Hits at 1 minute, misses at 8 minutes | A five-minute lifetime is in effect |
| Hits at 8 minutes | A longer lifetime is in effect |

## Before and after a settings change

Label each run with the configuration in force, then compare labels within one
environment:

```bash
python3 bench.py analyze "$(python3 bench.py find fixture)" --arm work-desktop --config-label cache-1h --protocol protocol/stage1.json --out ~/bench-results
```

```bash
python3 bench.py report ~/bench-results --by config_label --arm work-desktop --baseline as-configured
```

For a change made on the gateway side, run the personal environment in the same
time window as a control, so a shift at the model provider is not mistaken for
the effect of the change.

## What the numbers mean

| Field | Meaning | Caveat |
|---|---|---|
| `pre_send_s` | Prompt or tool result recorded, to request sent | Tier A only |
| `pre_generation_proxy_s` | Request sent to first output activity | A proxy: first block's completion time minus its recorded streaming time. Missing when a reply starts with plain text. Not yet validated against a true first-token clock |
| `output_tokens_per_s` | Output tokens over generation time | Needs the proxy above |
| `duration_s` | Request sent to last block complete | Tracks reply length; compare speed, not duration |
| `tool_gap_s` | Time between a reply ending and the next request | Includes tool execution and any permission wait |
| `first_request_cache_read_share` | Share of a turn's first request read from cache | The cache signal for each cell |
| `first_request_input_tokens` | Context size at session start | Differs by environment (tools, connectors, instructions loaded). A covariate, and a finding in itself |
| `prompt_match`, `gap_ok`, `passed` | Protocol followed and task answered correctly | Turns failing these should be treated with caution |

Only the main conversation is measured. Subagents and background requests are
out of scope.

## Limits

- The transcript format is internal to Claude Code and can change. The tool
  guards on field presence and reports a tier; it has been run against engine
  versions around 2.1.331.
- Nothing here has been verified against an enterprise (third-party inference)
  build of the desktop app.
- Timestamps mark when a block finished, not when it first appeared on screen.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Licence

MIT.

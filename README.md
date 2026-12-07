# agent-benchmarks

Benchmarks for AI coding agents: where the seconds go between sending a prompt
and getting the work back, compared across environments, models and settings.

The first use case compares Claude Code in two environments (for example a
personal machine on a Claude subscription and a work machine behind an LLM
gateway), starting with the Claude desktop app's Code tab.

It does not drive the app. You paste a short fixed prompt script by hand, and
`bench.py` reads the session file Claude Code already wrote and turns it into
numbers: time before generation starts, output speed, tool time, turn time,
prompt-cache reuse, and the settings in force (model, effort, engine version,
cache lifetime).

It has two parts:

- **`bench.py`** reads session files and never starts anything. It covers the
  desktop app, which cannot be scripted: you paste a short prompt script and it
  reads what the app recorded.
- **`runner.py`** runs the terminal version of Claude Code unattended: three
  graded development tasks (a bug fix, a feature, a codebase-wide refactor) and
  the cache test with its real idle gaps, in one command. It can also import
  Terminal-Bench runs made with Harbor. See `docs/runner.md`. The same tasks
  run in the desktop app as scheduled tasks you start with Run now, then grade
  with one command; see `docs/desktop.md`.

```bash
python3 runner.py all --arm personal-cli
```

**Status:** `bench.py` is validated against unit tests and existing sessions on
one machine; `docs/testing.md` is the checklist for a first desktop run.
`runner.py` has run its tasks and the cache protocol on one personal machine.

## Safety properties

- One Python file, standard library only, written for Python 3.8+ (run so far
  on 3.15 only). No install step.
- Makes no network calls and starts no processes. Reads transcripts; writes
  only to the results directory you name. (`runner.py` is the exception that
  starts processes; see `SECURITY.md`.)
- Values read from a transcript reach the results files and the terminal only
  as numbers, booleans, or strings from fixed allow-lists. No prompt or
  response text, paths, branch names, account IDs or hostnames. A model name
  that does not have the shape of a public Anthropic model ID is written as
  `other`.
- What is written as given: the labels you type (`--arm`, `--config-label`,
  `--block`) and the task and cell IDs from the protocol file, all restricted
  to letters, digits, dot, dash and underscore. Each session row also records
  the analysing machine's OS, CPU architecture, CPU count and Python version.
- `find` prints a transcript's path to your terminal so you can pass it on. It
  is not written to any file.
- `--internal` adds request IDs and times in a separate
  `requests.internal.jsonl`, so a gateway team can match requests to their
  logs. It refuses to write inside a git repository.
- A test plants a marker string in the transcript's text fields and asserts it
  never appears in the results files or in the output of `analyze`, `probe`
  and `report`.

Keep results from a work machine out of this repository. `results/` and
`*.jsonl` are git-ignored as a backstop.

## Before running on a work machine

Ask whether a personal read-only script may run there, and whether the platform
team already collects the desktop app's telemetry. See `SECURITY.md`.

## Stage 0: what does this build record?

In the desktop app, start a new Code session in this repository and paste the
four prompts of `protocol/stage1.json`, in order, with nothing else typed:

1. `protocol/prompts/t1-short-answer.txt`. Wait for the reply to finish.
2. Within a minute, `protocol/prompts/t1w-short-answer.txt`, the warm-up. Wait.
3. Within a minute, `protocol/prompts/t3-tool-fanout.txt`. Wait.
4. Wait 8 minutes (between 7.5 and 10), then `protocol/prompts/t1b-short-answer.txt`.

The warm-up exists because Claude Code's second request in a session misses
the prompt cache every time, on any network (seen on 2.1.337 with and without
MCP servers). Without it the 1-minute cell would report broken caching.

Then locate the session by its prompts, wherever the app ran it:

```bash
python3 bench.py find --protocol protocol/stage1.json
```

```bash
python3 bench.py probe "$(python3 bench.py find --protocol protocol/stage1.json)" --protocol protocol/stage1.json
```

`probe` prints which fields the build records, a metric tier, and one line per
turn: the idle gap, the cache lifetime requested, cache reuse, timings, and
whether the gap and the answer were right.

| Tier | Meaning |
|---|---|
| A | Per-request send times recorded. All metrics available. |
| B | Replies and token usage only. Cache reuse, output speed and turn time are valid; request start is approximated and pre-send time is not available. |
| C | No usable transcript. See `docs/stage0.md` for fallbacks. |

If `find` reports nothing, see `docs/stage0.md` for a check that needs no
cloned code.

## Stage 1: first comparison

Run the same script three times per environment, each in a fresh session.
After each session:

```bash
python3 bench.py analyze "$(python3 bench.py find --protocol protocol/stage1.json)" --arm personal-desktop --protocol protocol/stage1.json --block d1-am --out ~/bench-results
```

Use `--arm work-desktop` on the other machine. Put the two results folders side
by side and print the comparison:

```bash
python3 bench.py report ~/bench-results ~/bench-results-work
```

The table has one row per layer and one column per environment, with the ratio
to the baseline in brackets. With three sessions per group these are medians
only: enough to see a large effect, not to size a small one.

## Stage 2: more sessions, more cells

`protocol/stage2.json` is a five-turn script that adds a long-generation task
(for output speed) and a 3 to 4 minute idle gap (to tell cache expiry apart
from idle-connection effects).

With five or more sessions per group, `report` adds an approximate 95% interval
to each ratio, computed by resampling whole sessions. At that size it is a
rough guide, not a guarantee.

## Reading the cache diagnosis

Under each group, `report` prints the settings it observed and a
plain-language reading of the cache cells:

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
python3 bench.py analyze "$(python3 bench.py find --protocol protocol/stage1.json)" --arm work-desktop --config-label cache-1h --protocol protocol/stage1.json --out ~/bench-results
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
| `pre_send_s` | Prompt or tool result recorded, to first attempt sent | Tier A only |
| `retry_wait_s` | First attempt to the attempt that was answered | Zero unless a request was retried |
| `pre_generation_proxy_s` | Request sent to first output activity | A proxy: first block's completion time minus its recorded streaming time. Missing when a reply starts with plain text (about 1 in 9 requests on desktop). Not yet validated against a true first-token clock |
| `output_tokens_per_s` | Output tokens over generation time | Needs the proxy above |
| `duration_s` | Request sent to last block complete | Tracks reply length; compare speed, not duration |
| `tool_gap_s` | Time between a reply ending and the next request | Includes tool execution and any permission wait |
| `cache_reuse` | Of the context the previous request left behind, the share read back from cache | 1 is a full hit, 0 a full miss. A prefix that is read even at session start is removed first, so a miss reads as 0 whatever the context size |
| `cache_read_share` | Raw share of a request's input read from cache | Never 0 where a shared prefix is cached; use `cache_reuse` to judge hits |
| `first_request_input_tokens` | Context size at session start | Differs by environment (tools, connectors, instructions loaded). A covariate, and a finding in itself |
| `gap_ok`, `passed` | Idle gap within the protocol's range; whole final reply matches the expected answer | Turns with the wrong gap are left out of the cache rows |
| `protocol_turns_matched` | Protocol prompts found in the session, in order, by content | Fewer than expected means a prompt was edited, skipped or out of order |

Only the main conversation is measured. Subagents and background requests are
out of scope. When a protocol is used, `report` counts protocol turns only.

## Limits

- The transcript format is internal to Claude Code and can change. The tool
  guards on field presence and reports a tier; it has been run against engine
  versions around 2.1.331.
- Nothing here has been verified against an enterprise (third-party inference)
  build of the desktop app, or against a path with a five-minute cache lifetime.
- Timestamps mark when a block finished, not when it first appeared on screen.
- A message the app injects mid-turn (such as a background-task notice) starts
  a new turn in the transcript and cuts the previous one short.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Licence

MIT.

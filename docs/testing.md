# First real run: test and validation checklist

This validates the tool against the Claude desktop app's Code tab on one
machine. Budget about 40 minutes, most of it waiting. Run every command from
the repository root.

There are two separate conversations:

- **The benchmark session:** a fresh desktop Code session where you paste the
  four prompts and nothing else. Anything else typed there spoils it.
- **The verification chat:** any other session or a terminal, where the
  commands below are run and the output is checked.

## 1. Before you start (2 minutes)

```bash
python3 -m unittest discover -s tests
```

Expect `OK`. Then check no earlier attempt is lying around:

```bash
python3 bench.py find --protocol protocol/stage1.json
```

Expect "no session from the last 24 hours contains this protocol's first
prompt". If it finds one, that is a previous attempt; the newest session always
wins, so carry on.

## 2. Run the benchmark session (about 12 minutes)

1. In the desktop app, start a **new Code session** in this repository
   (`agent-benchmarks`). Leave the model, effort and permission settings as you
   normally have them, and note the model and effort shown.
2. Copy prompt 1 to the clipboard, paste it, send it, and wait until the reply
   has completely finished:

   ```bash
   pbcopy < protocol/prompts/t1-short-answer.txt
   ```

   Expected reply: `benchmark-ok` and nothing else.
3. **Within one minute**, copy, paste and send the warm-up prompt. Claude
   Code's second request in a session always misses the cache, whatever the
   network; this turn absorbs that miss so the next ones measure your setup.

   ```bash
   pbcopy < protocol/prompts/t1w-short-answer.txt
   ```

   Expected reply: `benchmark-warm`.
4. **Within one minute**, copy, paste and send prompt 3. Start a stopwatch as
   you press Enter and stop it when the reply has completely finished. Write
   the time down.

   ```bash
   pbcopy < protocol/prompts/t3-tool-fanout.txt
   ```

   Expected reply: `7`. If the app asks permission to read files, allow it and
   note that it asked.
5. Start an 8 minute timer when that reply finishes. Do not type in the session
   while waiting. When it goes off (anywhere from 7.5 to 10 minutes is fine),
   copy, paste and send prompt 4:

   ```bash
   pbcopy < protocol/prompts/t1b-short-answer.txt
   ```

   Expected reply: `benchmark-ok-2` and nothing else.
6. Leave the session alone. Do not send anything else in it.

Do not edit the prompts, and do not add a greeting or a follow-up: the tool
finds the session by the exact prompt text.

## 3. Read the session back (verification chat or terminal)

```bash
python3 bench.py find --protocol protocol/stage1.json
```

Expect one path on the last line and, above it, "4 of 4 prompts found".

```bash
python3 bench.py probe "$(python3 bench.py find --protocol protocol/stage1.json)" --protocol protocol/stage1.json
```

What a correct run looks like on a personal machine signed in with a Claude
subscription:

| Check | Expected | If not |
|---|---|---|
| `metric_tier` | `A` | `B` means the engine is older than expected; timings are approximate |
| `entrypoint` | `claude-desktop` | The session was not run in the desktop app |
| Turn rows with a cell | exactly 4: `A-session-start`, `W-warm-up`, `B-within-1min`, `C-after-8min` | A prompt was edited or something else was typed |
| Extra rows with cell `-` | none | The app injected a turn (for example a background notice); note it |
| `ttl` | `1h` on all four | `5m` means the session is not on subscription usage |
| `reuse`, turn 2 (warm-up) | often low | Expected: the second request in every session misses |
| `reuse`, turn 3 | 0.95 or higher | Caching is not working: a real finding |
| `reuse`, turn 4 | 0.95 or higher | Near 0 would mean a five-minute lifetime, not expected here |
| `gap_ok` | `True` for turns 2 to 4 | The wait was outside the range; rerun |
| `passed` | `True` for all four | The model added text or miscounted; note the reply |
| `wall_s`, turn 3 | within about 2 s of your stopwatch | See section 5 |
| `pre_gen_s` | roughly 0.5 to 3 s, or `-` | `-` is normal when a reply starts with plain text |

## 4. Record it and print the report

```bash
python3 bench.py analyze "$(python3 bench.py find --protocol protocol/stage1.json)" --arm personal-desktop --protocol protocol/stage1.json --block d1 --out ~/bench-results
```

Expect a line ending `protocol turns matched 4/4`. Running it again must print
"already recorded" and write nothing.

```bash
python3 bench.py report ~/bench-results
```

Expect one column, `personal-desktop`, the note "Counting protocol turns only",
four "Cache reuse" rows, the observed settings (they should match the model
and effort you noted in step 2.1), "tasks passed 4/4", and the cache reading
"An 8 minute idle gap still hits the cache".

Confirm nothing private was written:

```bash
grep -c "$(whoami)" ~/bench-results/*.jsonl
```

Expect `0` for every file.

## 5. Validation against independent clocks

These are what turn "it runs" into "the numbers are right". Do A; B and C are
worth doing once.

**A. Stopwatch (already done in step 2.4).** Compare your stopwatch time for
turn 3 with `wall_s` for turn 3. They should agree within about 2 seconds.
`wall_s` runs from the prompt being recorded to the last reply block being
written, so it should be equal to or slightly shorter than the stopwatch.

**B. Engine's own clock, from the terminal.** This checks the timings the tool
derives from the transcript against what Claude Code itself reports for the
same run. It starts a real session and uses a small amount of usage.

```bash
claude -p "$(cat protocol/prompts/t1-short-answer.txt)" --output-format json | python3 -c "import json,sys; d=json.load(sys.stdin); print({k: d.get(k) for k in ('duration_ms','duration_api_ms','ttft_ms','num_turns')})"
```

Then, straight away:

```bash
python3 bench.py probe "$(python3 bench.py find --protocol protocol/stage1.json)" --protocol protocol/stage1.json
```

`find` now returns that terminal session (it is the newest). Compare:

- `duration_api_ms` with `wall_s` for turn 1: within about 0.5 s.
- `ttft_ms` with `pre_gen_s` for turn 1, if both are present. This is the
  first true check of the first-output proxy. Write both numbers down even if
  they disagree; a consistent offset is useful to know.

If `ttft_ms` prints `None`, the installed engine does not report it; note that.

After this, `find --protocol` points at the terminal session, not the desktop
one. That is fine once step 4 is done.

**C. A deliberate miss (optional, about 70 minutes of waiting).** Repeat
section 2 in a new session but wait **65 minutes** before prompt 4. Expect
`reuse` near 0 for turn 4 and `gap_ok` `False`. This confirms the tool reports
a miss when there is one. Existing history on the development machine already
shows this (0 reuse after more than an hour idle in 18 of 18 cases), so skip it
if time is short.

## 6. What to report back

Paste the output of these two commands into the verification chat:

```bash
python3 bench.py probe "$(python3 bench.py find --protocol protocol/stage1.json)" --protocol protocol/stage1.json
```

```bash
python3 bench.py report ~/bench-results
```

And add, in your own words:

- the stopwatch time for turn 3;
- the model and effort the app showed;
- whether the app asked for permission, and anything else that appeared in the
  session besides the four replies;
- the four numbers from check B, if you ran it.

The output contains only numbers and fixed labels, so it is safe to paste.

## 7. If something goes wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| `find` says no session | A prompt was changed on paste, or more than 24 hours passed | Rerun section 2; or pass `--since-hours 72` |
| "2 of 3 prompts found" | One prompt was edited, or sent before the previous reply finished | Rerun section 2 |
| A turn row has `passed` `False` | The reply was not exactly the expected text | Note the reply; it may mean the prompt needs tightening for this setup |
| `metric_tier` is `C` | The session file has no usable replies | Send the `probe` output; do not rerun yet |
| A Python error | A bug | Send the last line of the error |

# Stage 0 without cloning anything

To learn what a build records before bringing this tool onto the machine, run
the three-turn script from the README in any empty folder, then use these
commands. They print counts only.

Find the newest session file:

```bash
ls -t ~/.claude/projects/*/*.jsonl | head -1
```

On an enterprise (third-party inference) desktop build, also look under
`~/Library/Application Support/Claude-3p/` (macOS) or `%LOCALAPPDATA%\Claude-3p\`
(Windows) if nothing recent appears above.

With `F` set to that file:

```bash
grep -c '"type":"assistant"' "$F"
```

```bash
grep -c '"type":"api-request"' "$F"
```

```bash
grep -c '"requestRef":"' "$F"
```

```bash
grep -o '"promptCacheRequested":"[0-9a-z]*"' "$F" | sort | uniq -c
```

```bash
grep -o '"cache_read_input_tokens":[0-9]*' "$F" | head -20
```

Reading the result:

- `api-request` entries present and `requestRef` on nearly every assistant entry: tier A.
- Assistant entries only: tier B.
- No file, or no assistant entries: tier C.
- `promptCacheRequested` shows the cache lifetime the client asked for.
- `cache_read_input_tokens` that does not grow from the first turn to the second
  means caching is not working on that path. If it grows on the second turn and
  falls back to the first turn's value after the 8-minute gap, a five-minute
  lifetime is in effect. It rarely reads zero: a prefix shared across sessions
  is cached even at session start.

## Tier C fallbacks

1. If a terminal `claude` is available, run the same prompts with
   `claude -p --output-format stream-json --verbose` and time the stream.
2. Otherwise time turns by hand on the fixed prompts.
3. In either case, ask the platform team whether the desktop app already
   exports telemetry to their collector. That data is better than anything
   collected from the outside.

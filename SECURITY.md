# Security

## What this tool does on your machine

- `probe` and `analyze` read the one transcript file you pass.
- `find <folder>` lists the session files recorded for that folder.
  `find --protocol` opens every session file changed in the last 24 hours under
  `~/.claude/projects` (or `--projects-dir`) and compares a hash of each prompt
  with the protocol's first prompt. It prints the matching file's path to the
  terminal and nothing else about what it read.
- `analyze` appends to JSONL files in the directory given by `--out`.
- Opens no sockets, spawns no processes, imports only the standard library,
  and changes no settings.

## What runner.py does on your machine

`runner.py` is separate from `bench.py` because it starts processes:

- `claude -p` (the terminal version of Claude Code) in a new temporary folder
  holding a copy of `suite/project` or `fixture/`, with edits allowed only
  there and Bash limited to `python3`, `python` and read-only or scratch
  commands (`ls`, `cat`, `grep`, `diff`, `find`, `head`, `tail`, `wc`,
  `sort`, `echo`, `printf`, `mkdir`, `pwd`). Claude Code talks to whatever endpoint your settings already use; the
  runner makes no network calls of its own.
- `python3 -m unittest` to grade the result.

It passes your environment to Claude Code minus Claude Code's own session
variables, and with `--auth login` minus `ANTHROPIC_API_KEY`,
`ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL`. It never reads or prints a
credential; it records only which kind Claude Code reported using (for
example `none` or `ANTHROPIC_API_KEY`). Results go through the same
allow-lists as `bench.py`; the canary test covers both. Each run spends usage
on the account Claude Code is signed in to.

`desktop-prepare` and `desktop-grade` write project copies under
`~/bench-work` (refused inside a git repository), read the session files
Claude Code wrote for those folders, and run `python3 -m unittest` there.

`harbor-import` only reads a Harbor job folder. Harbor itself is a separate
tool you run, which pulls Docker images and task repositories from the
internet.

## What a reviewer can check quickly

- `bench.py` is the whole analyser. Search it for `socket`, `urllib`, `http`,
  `subprocess`, `os.system`: none are used.
- Every value copied from a transcript to output passes through a `safe_*`
  function at the top of the file. Free text is never emitted. Labels typed on
  the command line and protocol IDs are written as given, limited to a safe
  character set.
- `python3 -m unittest discover -s tests` runs the canary test.

## Using it on an employer's device

Transcripts contain your prompts and the model's replies, which may include
proprietary code. The tool reads them locally and emits only numbers, but get
permission before running personal code on a managed device, clone a reviewed
commit rather than a branch, run the protocol in the `fixture/` folder only,
and do not publish results that describe internal systems without approval.

## Reporting a problem

Open a GitHub security advisory on this repository.

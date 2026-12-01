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

## What a reviewer can check quickly

- `bench.py` is the whole tool. Search it for `socket`, `urllib`, `http`,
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

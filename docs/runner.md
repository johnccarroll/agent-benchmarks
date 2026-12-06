# Unattended runs: real tasks and the cache test in one command

`runner.py` drives Claude Code in the terminal (`claude -p`) through the whole
benchmark with no stopwatch and no timers on your side:

1. **Cache protocol.** It sends the protocol's prompts in one session, waiting
   the real idle gaps between them (stage 1: a few seconds, then 8 minutes),
   and checks the replies.
2. **Development tasks.** For each task in `suite/tasks/`, it copies the small
   `suite/project` codebase to a fresh temporary folder, gives Claude Code the
   task, then grades the result with hidden tests the agent never saw plus the
   project's own tests.

Everything lands in a results folder outside the repository, in the same format
as `bench.py analyze`, plus one `trials.jsonl` row per task run.

## The one command

```bash
python3 runner.py all --arm personal-cli
```

It takes about 15 to 20 minutes, most of it the cache wait. Then:

```bash
python3 runner.py report ~/bench-results
```

```bash
python3 bench.py report ~/bench-results --by arm
```

The first prints per-task pass rate, wall time, startup, first output, turns,
tokens and cost for each arm side by side. The second prints request-level
timing and the cache diagnosis.

Check the tasks are sound without spending any usage:

```bash
python3 runner.py selftest
```

## Arms on a work machine

Run the same command once per environment, changing only the label and how
Claude Code authenticates. Every row records which credential Claude Code
actually used (`key_source`), and the runner stops if it does not match the
`--auth` you asked for.

| Arm | Command |
|---|---|
| API key through the gateway | `python3 runner.py all --arm work-gateway-cli --auth api-key` |
| Company claude.ai login | `python3 runner.py all --arm work-login-cli --auth login` |
| Personal machine | `python3 runner.py all --arm personal-cli` |

`--auth login` removes `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and
`ANTHROPIC_BASE_URL` from the environment Claude Code starts with, so the
stored claude.ai login is used. A key set in `~/.claude/settings.json` still
wins; `key_source` will show it and the run will stop.

## Two kinds of comparison

- **As you use it (default).** Claude Code starts with your own settings: MCP
  servers, hooks, `CLAUDE.md`. This is the experience you actually have, but
  two machines with different MCP servers send different amounts of context on
  every request. The `mcp_servers`, `tools` and `hooks_before_init` columns show
  how different they are.
- **Environment only (`--isolated`).** Claude Code starts without MCP servers,
  so what remains is the network path, gateway, authentication and engine
  version. The config label becomes `isolated`.

Run both to split "the gateway is slow" from "our setup sends more".

## Options

| Option | Meaning |
|---|---|
| `--repeat N` | Run every task N times (use 3 or more before drawing conclusions) |
| `--tasks a,b` | Only these task ids |
| `--model`, `--effort` | Passed to Claude Code; keep them equal across arms |
| `--env KEY=VALUE` | Extra variable for Claude Code, e.g. `CLAUDE_CODE_PROMPT_CACHE_TTL=1h` to test a cache setting |
| `--isolated` | Start without MCP servers (see above) |
| `--keep` | Keep each task's working folder to inspect what the agent did |
| `--out DIR` | Results folder (default `~/bench-results`; refused inside a git repository) |
| `--protocol FILE` | Cache protocol for `all` and `cache` (default stage 1) |

Subcommands: `all`, `tasks`, `cache`, `harbor-import`, `report`, `selftest`.

## What it measures per task

| Column | Meaning |
|---|---|
| `passed` | Hidden tests and the project's own tests all passed, within the time limit |
| `wall_s` | From starting `claude` to it exiting: what you wait for |
| `launch_to_init_s` | Startup: settings, hooks, MCP servers, before any request |
| `first_delta_s` | From sending the prompt to the first streamed output |
| `ttft_s`, `duration_api_s`, `time_to_request_s` | Claude Code's own clocks from its result |
| `num_turns`, `output_tokens`, `cache_*_tokens`, `cost_usd` | Work done and its price (cost is list price, not what you pay on a subscription) |
| `permission_denials` | Tool calls refused because headless runs cannot ask |
| `api_retries`, `rate_limit_events` | Signs of throttling on the path |
| `files_changed`, `lines_added`, `lines_removed` | Size of the change the agent made |

The transcript of each run is also analysed by `bench.py`, so per-request
timings, retries and cache reuse are in `requests.jsonl` and `turns.jsonl`.

## Permissions during a task

Tasks run in `acceptEdits` mode with these tools allowed: Read, Edit, Write,
Glob, Grep, and in Bash `python3`, `python`, `ls`, `cat`, `grep`, `diff`,
`find`, `head`, `tail`, `wc`, `sort`, `echo`, `printf`, `mkdir` and `pwd`.
Edits outside the temporary folder are refused. Anything else, including
compound commands Claude Code cannot check, is refused and counted in
`permission_denials`. Each refusal makes the agent try another way, so compare
denial counts across arms before comparing times.

## The tasks

| Task | Size | What the agent must do |
|---|---|---|
| `fix-quoted-csv` | small | Find and fix a CSV parsing bug, add regression tests |
| `add-budget-command` | medium | Add a module and a CLI command to a written spec, with tests |
| `refactor-integer-cents` | large | Change money from float to integer cents across every module and test, keeping output identical |

The tasks, their hidden tests and reference solutions are part of the protocol:
changing them changes the benchmark, so compare only runs made with the same
commit.

## Terminal-Bench through Harbor

For an industry-standard task set, [Harbor](https://github.com/laude-institute/harbor)
runs Terminal-Bench 2.0 tasks in Docker with Claude Code as the agent and keeps
Claude Code's own session files, which this repository can read. Harbor needs
Docker and Python 3.12 or later; `uvx` runs a pinned version without installing
anything globally.

Claude Code runs inside a container there, so it cannot use the login stored on
your machine. It needs one of:

- `ANTHROPIC_API_KEY` (and `ANTHROPIC_BASE_URL` for a gateway) in the
  environment, or
- `CLAUDE_CODE_OAUTH_TOKEN`, a one-year token for a claude.ai account that you
  create yourself with `claude setup-token`. Keep it in your keychain and load
  it into the variable only for the run.

Then:

```bash
uvx --python 3.13 harbor@0.28.0 run -c harbor/terminal-bench-subset.yaml -a claude-code -m anthropic/claude-opus-5-5 -o ~/bench-harbor --job-name personal-tb -y
```

```bash
python3 runner.py harbor-import ~/bench-harbor/personal-tb --arm personal-harbor
```

`harbor/terminal-bench-subset.yaml` picks Terminal-Bench tasks whose
reference solution passes on an Apple-silicon Mac, so failures are the agent's
and not the container's, and runs two at a time. Harbor's results include each phase's duration (container setup,
agent, verifier) and the reward; the importer records those and analyses
every session file Harbor saved.

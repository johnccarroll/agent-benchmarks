# Desktop app: the same tasks, started with Run now

The desktop app's Code tab cannot be scripted, but its **scheduled tasks** can
be started with one click and need no one at the keyboard. Each benchmark task
becomes a scheduled task with no schedule. `runner.py` prepares a clean folder
for each one before a run, then grades the result afterwards and records it
alongside the headless runs.

Each round is: **Run now** on each task, then one command.

## Once per machine (about 10 minutes)

1. Prepare the folders. Each one gets a fresh copy of the project and a
   `.claude/settings.json` allowing the same tools as headless runs. The hidden
   tests and reference solutions stay in this repository, where the agent
   cannot see them.

   ```bash
   python3 runner.py desktop-prepare
   ```

   This creates `~/bench-work/fix-quoted-csv`, `~/bench-work/add-budget-command`
   and `~/bench-work/refactor-integer-cents` (`--work-dir` to put them
   elsewhere; never inside a git repository).

2. In the desktop app, create one scheduled task per folder: **Scheduled**,
   then **New task**:

   | Field | Value |
   |---|---|
   | Name | `Benchmark: <task>`, for example `Benchmark: fix-quoted-csv` |
   | Prompt | the whole of `suite/tasks/<task>/prompt.md`, unchanged (`pbcopy < suite/tasks/fix-quoted-csv/prompt.md`) |
   | Folder | `~/bench-work/<task>`, the matching prepared folder |
   | Schedule | Manual |
   | Permission mode | the same on every machine you compare (see below) |
   | Worktree | off |

   If you ask Claude in the desktop app to create them instead, it can set the
   prompt but not the folder or permission mode: open each task's page,
   choose **Edit**, and set those yourself.

3. Press **Run now** on one task and watch it once. If the app asks to trust
   the folder or approve a tool, answer it; approvals are kept with the task,
   so later runs need no one.

### Permission mode

A scheduled run has nobody watching, so a run that stops to ask for permission
waits until someone answers, and its time is wrong. Pick the mode once and use
it everywhere:

- **Accept edits** works on most managed machines. The folder's settings file
  allows the same shell commands as headless runs, so nothing else should ask.
- **Auto** or **Bypass permissions** if both machines allow it.

The mode used is recorded in each row (`permission_mode`). Compare only rows
with the same mode.

## Each round

1. Press **Run now** on each benchmark task. They can run at the same time.
2. When the runs show as finished:

   ```bash
   python3 runner.py desktop-grade --arm personal-desktop
   ```

   For each task this finds the newest session in its folder, runs the hidden
   tests and the project's own tests there, records the timings from the
   session file, and puts a fresh copy of the project back for the next round.
   A task with no new session is skipped and says so.

3. Compare with the headless runs on the same machine, or with another machine:

   ```bash
   python3 runner.py report ~/bench-results
   ```

Use a different `--arm` per environment, for example `work-desktop` on the work
machine. Run at least three rounds before comparing.

## What is recorded

The same fields as a headless task where the session file has them: pass or
fail, wall time across the whole run, time to the first reply block, requests,
output tokens, cache reads, model, effort, engine version, permission mode and
the size of the change. `prompts` counts the prompts in the session; anything
above 1 means someone typed into the run, and its times include that.

Desktop rows have no startup time and no Claude Code result clocks; those exist
only for headless runs.

## Limits

- The desktop app's own engine version can differ from the terminal's. Each
  row records the version that ran.
- Grading reads the folder as the agent left it. Grade before pressing Run now
  again: the next round starts from the reset copy.
- A run in a worktree writes to a different folder and is not found. Keep
  Worktree off for these tasks.

# Getting started

About fifteen minutes from nothing to a first report. AIPERF is in Early Access: read [what is supported](EARLY_ACCESS.md) first.

## Install

You need Linux, `python3` 3.9 or later, git, and Claude Code 2.1.295 or later. On a machine without `python3`, the hooks refuse every Bash command and edit, so check first:

```bash
python3 --version && claude --version
claude plugin marketplace add umairjavaid/ai-perf-harness#v0.3.0-beta.1
claude plugin install aiperf@aiperf
```

`#v0.3.0-beta.1` pins this release. Start a new session afterwards. `claude plugin list` should show `aiperf@aiperf`, version 0.3.0-beta.1, enabled.

To move to a newer release, uninstall as below and install again with the new version.

To have it in one project only, add `--scope local` to the install command.

## First-run checklist

- [ ] Your project is committed to git, so that you can compare and go back.
- [ ] This is a development machine without production credentials.
- [ ] Claude Code asks before it runs commands. It starts in auto mode by default, so use `claude --permission-mode default`, or press Shift+Tab until the status line says manual mode. AIPERF refuses missions in auto mode and in `claude -p`.
- [ ] The program runs from one command, takes seconds rather than milliseconds, and writes or prints its result.
- [ ] The same input gives the same output. If it does not, fix the random seed or name a tolerance.
- [ ] Nothing else heavy is running, since it would disturb the timings.

## First optimization

Use your own program, or [the sample workload](../examples/first_run/README.md).

1. In the project folder, run `claude --permission-mode default` and type `/aiperf:perf "<what is too slow, and what must stay the same>"`.
2. Read the goal Claude proposes. Is the right command timed? Is the right output compared? Say so if not.
3. Confirm it by typing the line Claude gives you, which starts with `! python3` and ends with `confirm-slo --by <name>`. Put your name there. The `!` runs it as you, not as Claude.
4. Approve commands as they come. Claude times the original, times its parts, changes the largest one and has each version checked.
5. When it is done, read `.perf/reports/report.md` and then `git diff`. Commit only what you agree with.

To stop at any time, press Esc. `/aiperf:perf-status` says where the mission stands, also in a later session.

## What it writes

| Where | What |
| --- | --- |
| your project's files | the best version so far |
| `.perf/` in the project | goal, runs, versions, copies of changed files, report |
| `~/.aiperf/` | results across projects; set `AIPERF_MEMORY_DIR` to keep clients apart |
| `~/.cache/aiperf/` | profilers, only after `perfctl tools --install` |

`.perf/` can hold commands, paths and pieces of your output. Look through it before you share it, or add it to `.gitignore`.

## Uninstall

```bash
claude plugin uninstall aiperf@aiperf
claude plugin marketplace remove aiperf
```

If you installed with `--scope local`, add it here too. This removes the hooks, agents, skills and settings. Claude Code marks its own cached copy as unused and may keep it for a while; it is not loaded.

Your records stay until you delete them: `.perf/` in each project, `~/.aiperf` and `~/.cache/aiperf`.

## Manual install

For a machine where you cannot use plugins, or to change AIPERF itself:

```bash
git clone --branch v0.3.0-beta.1 https://github.com/umairjavaid/ai-perf-harness
python3 ai-perf-harness/scripts/install.py --target project --project-dir /path/to/your/project
```

Here the commands have no prefix (`/perf`), and `perfctl` is put in `~/.local/bin`. Do not combine it with the plugin: every hook would run twice.

To remove it, run the same command with `--uninstall`. It deletes the files it installed, its hooks and its settings. Files you changed are kept and named.

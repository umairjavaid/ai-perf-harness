# Getting started

About fifteen minutes from nothing to a first report. AIPERF is in Early Access: read [what is supported](EARLY_ACCESS.md) first.

## Install

Follow [INSTALL.md](INSTALL.md). In short, on Linux with `python3` 3.9 or later:

```bash
claude plugin marketplace add umairjavaid/ai-perf-harness
claude plugin install aiperf@aiperf
```

## First-run checklist

- [ ] Your project is committed to git, so that you can compare and go back.
- [ ] This is a development machine without production credentials.
- [ ] Claude Code asks before it runs commands. It starts in auto mode by default, so use `claude --permission-mode default`, or press Shift+Tab until the status line says manual mode. AIPERF refuses missions in auto mode and in `claude -p`.
- [ ] The program runs from one command, takes seconds rather than milliseconds, and writes or prints its result.
- [ ] The same input gives the same output. If it does not, fix the random seed or name a tolerance.
- [ ] That result covers everything that must stay right. AIPERF compares only the one output you name, so a second result file can break unnoticed.
- [ ] You will leave the project's files alone while the mission runs. AIPERF takes your edits for part of the change it is testing.
- [ ] Nothing else heavy is running, since it would disturb the timings.

## First optimization

Use your own program, or [the sample workload](../examples/first_run/README.md).

1. In the project folder, run `claude --permission-mode default` and type `/aiperf:perf "<what is too slow, and what must stay the same>"`.
2. Approve commands as they come. Claude measures, finds the largest part and changes it, and code writes down every command, number and version. Nobody has to confirm the goal, and the report says so.
3. When Claude is done, AIPERF runs the original and the changed versions in turn and compares their answers, for a few minutes at most. Is the right command timed, and does the compared output cover every result file you care about? Say so if not.
4. Read `.perf/reports/report.md` and then `git diff`, and run the final version once on other input. Commit only what you agree with.

To stop at any time, press Esc. `/aiperf:perf-status` says where the mission stands, also in a later session.

## What it writes

| Where | What |
| --- | --- |
| your project's files | the best version so far |
| `.perf/` in the project | goal, runs, versions, copies of changed files, report |
| `~/.aiperf/` | results across projects; set `AIPERF_MEMORY_DIR` to keep clients apart |
| `~/.cache/aiperf/` | profilers, after `perfctl tools --install` |

`.perf/` can hold commands, paths and pieces of your output. Look through it before you share it, or add it to `.gitignore`.

## Uninstall

Two commands, in [INSTALL.md](INSTALL.md#uninstall).

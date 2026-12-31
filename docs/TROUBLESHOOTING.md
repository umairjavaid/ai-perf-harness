# Troubleshooting

`perfctl` below means `python3 <folder>/scripts/perfctl.py`. After a plugin install the folder is `~/.claude/plugins/cache/aiperf/aiperf/0.3.0-beta.1`. A manual install puts `perfctl` in `~/.local/bin`.

| What you see | Why | What to do |
| --- | --- | --- |
| `/perf` is unknown | a plugin's commands carry its name | type `/aiperf:perf` |
| No `aiperf` commands at all | the session started before the install, or the plugin is off | start a new session; `claude plugin list` must say enabled |
| Adding the marketplace fails | git cannot reach the repository, or the version does not exist | run `git ls-remote https://github.com/umairjavaid/ai-perf-harness` and read git's own message |
| Every command and edit is refused with a hook error | `python3` is missing or older than 3.9. A hook that cannot run refuses | install Python 3.9 or later, or turn the plugin off: `claude plugin disable aiperf@aiperf` |
| "this session runs commands without asking a person" | Claude Code starts in auto mode by default, and AIPERF does not run missions unattended yet | press Shift+Tab until the status line says manual mode, then ask again. Or start with `claude --permission-mode default` |
| "goal is not confirmed" | only you can confirm it. On `/perf` this comes only when you took your yes back or the goal changed | run the `confirm-slo` line Claude showed you, with your name |
| Claude's edits are refused | a mission is open and the original is not timed yet, or on the team route its goal is unconfirmed | let Claude run `perfctl measure`, or confirm the goal. `perfctl pause` lifts the gate, `perfctl resume` sets it again |
| "the result is not the same" though it looks right | the output has a time stamp, random numbers or FP16/BF16 rounding in it | fix the seed, or pass `--compare text --rtol 0.05` (or `--compare json --rtol 0.05`) to `perfctl start` |
| "does not give the same answer twice" | the program prints a time, a date or random numbers | Claude can leave out only that value with a small script in `.perf/bench/`; check what the report says is compared. For random numbers, fix the seed |
| "not shown to be faster" though one run was | runs differ by more than the gain | close other programs, use a larger input, try again |
| "no cgroup cap" from `perfctl doctor` | there is no systemd user session, as in many containers | fine for small jobs: a watchdog limits memory instead |
| `ncu` fails with `ERR_NVGPUCTRPERM` or `perf` is blocked (`perf_event_paranoid=4`) | non-root GPU/CPU hardware counters are restricted by the host OS/driver | run `perfctl doctor` for the optional `sudo` host fix, or use `nsys` GPU tracing, PyTorch profiler, `perfctl goodput`, and `perfctl time` which work without root |
| A run is refused for memory | the job's limit does not fit beside what is running | free memory, or give the job a smaller `--memory-gb` |
| "waiting for ... to finish measuring", or "not measured: ... is measuring" | another mission on this machine is timing something | let it finish. Run one mission at a time |
| The team route refuses to measure, or voids a verdict, and names `--no-answer-check` | nothing says that the answer is still right | name the output, or waive the check yourself as [EARLY_ACCESS.md](EARLY_ACCESS.md#known-problems) says |
| A GPU is there but the mission stops | AIPERF cannot use the GPU, and does not quietly use the CPU for a program that may need it | run `nvidia-smi` in a normal terminal. It works there: a sandbox around the session (Codex has one) hides the GPU, so allow that command outside it. It fails there too: repair the driver or reboot |
| "this may be a GPU program, and it would quietly run on the CPU" | the GPU cannot be used, and the command or the project's code names a GPU or a library that uses one, such as `torch` | if it is to run on the CPU all the same, run the `approve-fallback` line that the message shows, with your name and reason. It holds for one mission |
| "this run does not count: its process ... loaded ..." | the GPU cannot be used, and the program reached for one while it ran, though its code names none | as above |
| A program cannot find its API key or a variable | jobs get only a part of your environment | name the variable: `--pass-env HF_TOKEN` |
| "changed outside perfctl" | a record in `.perf/` was edited or restored by something else | `perfctl verify` names it and shows how to accept it |
| A session died, or `perfctl` says that records disagree or are damaged | the last step was cut off | work through [RECOVERY.md](RECOVERY.md) |
| A program that uses Docker's API fails under `perfctl` | jobs reach Docker only through the `docker` command | it cannot be measured in this version |
| Hooks still run after uninstalling | an open session keeps them, or there is a manual install too | start a new session; look for `aiperf-runtime` in `.claude/settings.json` and `~/.claude/settings.json` |

**Switch it off for one session:** `AIPERF_HOOKS=off claude`. This also turns the safety checks off.

**Start a mission over:** move `.perf/` out of the project yourself. Claude is not allowed to.

Still stuck? Open a [bug report](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose) with the output of `perfctl --version` and `perfctl doctor`. Read the output first and remove what is private, such as host names and paths.

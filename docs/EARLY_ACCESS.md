# Early Access: what to expect

Version 0.3.0-beta.1 is for engineers who want to try AIPERF on a development machine and say what happened. It may change in ways that break old missions. The evidence behind each line is in [VALIDATION.md](VALIDATION.md).

## Enabled

Problems here are bugs, and we want to hear about them. All of it is for one program on one Linux machine, on the CPU, through `/aiperf:perf`.

- **Measuring:** the original first, then before and after with the same command, in turn when the gain is small.
- **Checking the answer** you name: exact bytes, text, or JSON with a tolerance.
- **Putting the best version back** when a change is dropped, and any version or the original when you ask (`perfctl use N`, `use original`), for files in the project, also after the mission.
- **Profiling** Python programs with `py-spy`, and NVIDIA GPU programs with Nsight Systems (`nsys`), PyTorch profiler, and `perfctl goodput` (validated on a local RTX 3050 6 GB and a Colab Tesla T4). Other profilers (`ncu`, `rocprof`, `jax-profiler`) are tested on recorded output only.
- **The report**, and the history of what was tried, on your machine.
- Installing, updating and uninstalling.

## Experimental

Expect rough edges.

- One NVIDIA GPU, and work on CUDA kernels and PyTorch training. Validated end to end on a laptop RTX 3050 6 GB and a Colab Tesla T4 (see [VALIDATION.md](VALIDATION.md)).
- PyTorch and other frameworks. A [PyTorch sample](../examples/pytorch_text/README.md) runs on the CPU.
- The team routes, `/aiperf:perf-team` and `/aiperf:perf-mission`, and the 43 agents behind them. They accept nothing without a check of the answer. Whether they beat one agent is not known.
- `/aiperf:perf-deploy`, `/aiperf:perf-incident`, `/aiperf:perf-estimate`, `/aiperf:perf-regression` and `/aiperf:perf-improve`.
- Everything behind a flag in `config/flags.json`.

## Not validated

There is code, tested on recorded or made-up output only. It has never run on the real thing.

- A100 and H100 class GPUs, several GPUs, several nodes, distributed training.
- TPU, AMD GPUs, Jetson and Android devices.
- Kubernetes, vLLM and SGLang on datacenter GPUs.
- LoRA serving, structured output, RL post-training, EFA, Trainium and Gaudi: written advice only.

Windows is not supported: `perfctl` does not start there. macOS and WSL are not tested; on macOS the guard holds only the job's first process group.

## Disabled or restricted

- **Unattended runs.** AIPERF refuses to run missions in auto mode, with skipped permissions, and in `claude -p` or the Agent SDK. This is a rule, not a sandbox: if you have allowed Bash commands without questions in your settings, it cannot tell. Do not leave it alone overnight.
- **Production systems.** Do not run it where it can reach production services, clusters or credentials. Changes to clusters and other shared systems are refused until you state `--not-production` with your approval; AIPERF believes what you state.
- **Untrusted code or repositories.** AIPERF cannot recognise them, so this rule is yours to keep. Nothing isolates a program it runs.
- **Measuring where missions cannot take turns:** containers that do not share the lock folder. Results there are not to be trusted.

## Isolation: what protects you and what does not

AIPERF's hooks read the commands Claude wants to run and refuse known dangerous ones. That stops accidents. It is **not a security boundary**: a script that Claude writes and then runs can do anything you can do.

| Layer | Stops | Does not stop |
| --- | --- | --- |
| Claude Code's permission prompts | commands you say no to | what an approved program does |
| AIPERF's hooks | `sudo`, live changes, unguarded heavy jobs, edits to results | programs with an unknown name, make targets, shell files, edits made through MCP tools, anything you run yourself |
| The resource guard | one job taking all memory; with a systemd user session a hard cap, without one a watchdog | reading or changing your files and saved logins, using the network, starting work through `at` or cron |

So:

1. Work on a development machine, or in a container or virtual machine made for this.
2. Use an account without production credentials. Jobs that `perfctl` starts do not receive keys from your environment, but they can still read your files.
3. Start with `claude --permission-mode default`, and read a command before you approve it.
4. Commit first. Undo covers files in the project under 10 MB, not databases, services or system settings. New data files are listed, never removed, and a compiled program must be built again after going back.
5. For a memory limit on the whole session, start it with `perfctl session -- claude`. It needs a systemd user session, which many containers do not have.

Changes to live systems, `sudo`, and confirming a goal always need you. AIPERF gives Claude no command to approve them. `/perf` starts without a confirmed goal, and the report says so.

## Known problems

- AIPERF is not shown to beat plain Claude Code, and it uses more tokens and time.
- AIPERF does not isolate measurements. Missions on the same machine take turns, but containers take turns only if they share the lock folder (`AIPERF_LOCK_DIR`), and other programs can still disturb a result. Run one mission at a time, on a quiet machine.
- If a session dies while a result is recorded, the next `perfctl` command finishes the record. That was tested by killing the process, not with a power cut. If `perfctl` says the records disagree, look at them and run `perfctl verify --accept --by <name> --reason "<why>"` yourself. [RECOVERY.md](RECOVERY.md) has the steps.
- The team route accepts nothing without a check of the answer. If your program has no answer to compare, only you can waive the check, with `perfctl confirm-slo --by <name> --no-answer-check "<reason>"`, and the report says so. When a guard is marked as the check, `perfctl` cannot tell whether it really measures the answer.
- The resource guard limits a job's memory and processes and keeps it on the allowed CPU cores. A job's containers must fit its memory limit together, and what it leaves running is stopped. But its own processes and its containers count separately, so together they can take twice the limit. A program written to open Docker's socket, to use `at` or to reset its CPU cores gets past the guard. The GPU guard has been tested on a laptop RTX 3050 and a Colab Tesla T4, not yet on datacenter A100/H100 or multi-GPU hosts.
- In a session started with `perfctl session`, a program outside the guard that reaches the session's limit can stall instead of being stopped. End it yourself. Jobs that `perfctl` starts have a limit of their own.
- Programs that use Docker's API (Docker SDKs, testcontainers) cannot be measured. The `docker` command works, also inside scripts.
- If your program prints a time or a date, its answer differs from run to run and `perfctl measure` stops. Claude can then write a small script in `.perf/bench/` that leaves out only that value. Check what the report says is compared.
- On battery, a CPU program on a machine with an NVIDIA GPU can be refused, because it is guarded like a GPU job. Ask Claude to start the mission with `--device cpu`.
- The default route needs an answer to compare or a guard. Only the team route lets you waive the check.
- **A mission can end with the biggest part still open.** Working from the biggest part to the smallest is what Claude is told to do, not something AIPERF enforces. `close` asks at most twice, and then ends the mission and names what is open. Look at "What is left" in the report, and ask Claude to go on with the largest part.
- **A faster version can be kept that is not really better.** An audit on 2026-12-26 showed four ways. AIPERF now asks Claude for a reason when it sees signs of the first three, and shows you the reason, but it cannot check it:
  - *Something that was not compared is broken.* Only the output you name is compared, for the one input that is timed and a second one if it is named (`perfctl measure --second`). A result file that every run of the original wrote is watched; other files are not. Name an output that covers everything, and try the final version on another input yourself.
  - *The answer was stored.* A version that saves its result and only reads it the next time looks much faster. Look for new cache files, and run the program once with other input.
  - *Work moved out of the timed part.* When the program prints its own time (`--metric`), a version can start its timer later. Compare the time of the whole command too.
  - *The machine got faster.* Every gain now needs a round in which both versions run in turn. Versions that cannot be swapped, such as changes outside the project, need 20% instead, so there a faster machine can still look like a gain. Keep power and load the same.
- **Rollback has gaps.** A file in an ignored folder, a virtual environment or a large submodule is copied when Claude edits it directly. When a script changes it, AIPERF cannot put it back; it names the file in its answer and in the report. Changes outside the project are not noticed. Commit first, and see [what a rollback does not cover](RECOVERY.md#what-a-rollback-does-not-cover).
- **Better not edit the project while a mission runs.** A changed file that no call of Claude's was seen to write stays as it is when a version is dropped, and is named. But it runs as part of the versions that are timed, and in a file that you both edited your edits can be undone too. Copies stay in `.perf/snapshots/`.
- **Team route: a valid repeat request can be refused.** AIPERF stops the same request from going to an agent twice, and that can also hit a repeat that is needed. Tell Claude to say in the request what changed since the first one.
- **A gain can be missing from the record.** AIPERF compares only runs of the same command. When the tuned setting is an argument of the benchmark (`--batch 8`, then `--batch 32`), or the second run is started another way (`taskset`, `sudo -u`, another seed or result file), the record says "not measured". Put the setting into a file or a variable of the program, or run the same command before and after.
- **A program that starts its own container can be refused at the end.** The comparison runs under the guard's memory budget, which is smaller when little memory is free. A container that asks for more is refused (code 125), and the report then holds Claude's own runs, not a comparison in turn. Free some memory, or lower the container's `--memory`, and run `perfctl finish` again.
- The words "same work" are Claude's statement. The output comparison is the only automatic check.

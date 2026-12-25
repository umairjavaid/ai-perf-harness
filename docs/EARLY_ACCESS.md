# Early Access: what to expect

Version 0.3.0-beta.1 is for engineers who want to try AIPERF on a development machine and say what happened. It may change in ways that break old missions. The evidence behind each line is in [VALIDATION.md](VALIDATION.md).

## Supported

Problems here are bugs, and we want to hear about them.

- One program on one Linux machine, on the CPU, through `/aiperf:perf`.
- Timing before and after with the same command, in turn when the gain is small.
- Comparing the output you name: exact bytes, text, or JSON with a tolerance.
- Putting the best version back when a change is dropped, for files in the project.
- Installing, updating and uninstalling.

## Experimental

Expect rough edges.

- One NVIDIA GPU. It was used on one laptop GPU.
- The team routes, `/aiperf:perf-team` and `/aiperf:perf-mission`, and the 43 agents behind them. Whether they beat one agent is not known.
- `/aiperf:perf-deploy`, `/aiperf:perf-incident`, `/aiperf:perf-estimate`, `/aiperf:perf-regression` and `/aiperf:perf-improve`.
- Everything behind a flag in `config/flags.json`.

## Not validated

There is code, tested on recorded or made-up output only. It has never run on the real thing.

- A100 and H100 class GPUs, several GPUs, several nodes.
- TPU, AMD GPUs, Jetson and Android devices.
- Kubernetes, vLLM and SGLang on datacenter GPUs.
- LoRA serving, structured output, RL post-training, EFA, Trainium and Gaudi: written advice only.

macOS, Windows and WSL are not tested at all.

## Not supported

- **Unattended runs.** AIPERF refuses to run missions in auto mode, with skipped permissions, and in `claude -p` or the Agent SDK. This is a rule, not a sandbox: if you have allowed Bash commands without questions in your settings, it cannot tell. Do not leave it alone overnight.
- **Production systems.** Do not run it where it can reach production services, clusters or credentials.
- **Untrusted code or repositories.**

## Isolation: what protects you and what does not

AIPERF's hooks read the commands Claude wants to run and refuse known dangerous ones. That stops accidents. It is **not a security boundary**: a script that Claude writes and then runs can do anything you can do.

| Layer | Stops | Does not stop |
| --- | --- | --- |
| Claude Code's permission prompts | commands you say no to | what an approved program does |
| AIPERF's hooks | `sudo`, live changes, unguarded heavy jobs, edits to results | programs with an unknown name, make targets, shell files, anything you run yourself |
| The resource guard | one job taking all memory; with a systemd user session a hard cap, without one a watchdog | reading or deleting your files |

So:

1. Work on a development machine, or in a container or virtual machine made for this.
2. Use an account without production credentials. Jobs that `perfctl` starts do not receive keys from your environment, but they can still read your files.
3. Start with `claude --permission-mode default`, and read a command before you approve it.
4. Commit first. Undo covers files in the project under 10 MB, not databases, services or system settings.
5. For a memory limit on the whole session, start it with `perfctl session -- claude`.

Changes to live systems, `sudo`, and confirming a goal always need you. AIPERF gives Claude no command to approve them.

## Known problems

- AIPERF is not shown to beat plain Claude Code, and it uses more tokens and time.
- Run one mission at a time per machine. Missions wait for each other's measurements, but AIPERF cannot stop other programs, containers or users from disturbing them. Containers share the wait only if they share the lock folder (`AIPERF_LOCK_DIR`).
- If a session dies while a result is recorded, the next `perfctl` command finishes the record. That was tested by killing the process, not with a power cut. If `perfctl` says the records disagree, look at them and run `perfctl verify --accept --by <name> --reason "<why>"` yourself.
- The team route accepts nothing without a check of the answer. If your program has no answer to compare, only you can waive the check, with `perfctl confirm-slo --by <name> --no-answer-check "<reason>"`, and the report says so. When a guard is marked as the check, `perfctl` cannot tell whether it really measures the answer.
- The resource guard holds the jobs it starts and their child processes. It does not hold a program that calls Docker by its full path or through its API, or a job that asks systemd for a scope of its own. Several containers get the whole memory cap each, and a container that a script starts in the background stays after a normal end: check `docker ps`. It keeps jobs to the allowed CPU cores, but does not limit files or the network, and its current version was not tried on a GPU.
- The words "same work" are Claude's statement. The output comparison is the only automatic check.

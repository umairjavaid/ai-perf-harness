# Release notes: AIPERF 0.3.0-beta.1, Early Access

The first version for people outside the project: 10 to 20 engineers who try it on their own programs, on a trusted Linux development machine, and say what happened. It is experimental and supervised: you approve what Claude runs.

## What you can do with it

Point Claude Code at a slow program. AIPERF times the original, times every change with the same command, compares the output, undoes what is not faster or gives another answer, and leaves a report. See [install](INSTALL.md) and [getting started](GETTING_STARTED.md).

## What is in this version

- `/aiperf:perf`, a light workflow with one agent for one CPU program. Only you can confirm the goal.
- Results that hold up better: gains are judged over runs in turn, two missions on one machine take turns, an interrupted record is repaired, and `perfctl reproduce N` repeats an experiment.
- The team route accepts nothing without a check of the answer, or your recorded waiver.
- Any kept or dropped version, and the original, can be put back in place, also after the mission (`perfctl use`).
- Jobs run under a memory limit, reach Docker only through the `docker` command, and do not receive keys from your environment.
- Installing and uninstalling leave your settings as they were.

[CHANGELOG.md](../CHANGELOG.md) has every change.

## What it is not

- **Not shown to be better than plain Claude Code.** It uses more tokens and time. What you get is the measuring, the check and the record.
- **Not proof against every false gain.** It checks the output you name for the input it times, and a mission can end while a bigger part is still open. [Known problems](EARLY_ACCESS.md#known-problems) lists the cases.
- **Not a security sandbox.** Hooks and limits prevent common accidents.
- **Not for unattended runs, production systems or untrusted code.** Unattended missions are refused.
- **Not validated** on A100 or H100, several GPUs, distributed training, TPU, AMD or edge devices. GPU, PyTorch and the specialist agents are experimental.

Everything else that is known to be missing is in [EARLY_ACCESS.md](EARLY_ACCESS.md).

## Tell us

Use the [feedback form](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose), also when it did not help. Leave out source code and private data. Security problems go to [SECURITY.md](../SECURITY.md).

# AIPERF: performance engineering for AI programs, inside Claude Code

**Early Access, version 0.3.0-beta.1. Experimental. Use it on a development machine you trust, with Claude Code's permission prompts on.**

AIPERF is an open-source Claude Code plugin. You say what is too slow. Claude looks for the bottleneck and tries fixes. A small program called `perfctl` times every version before and after, checks that the answer is still the same, keeps the best version, and writes down what was tried.

It is for engineers who work on inference, training, PyTorch, CUDA or the Python around them and want a measured result with a record they can check, not a list of suggestions. It does not promise a speedup.

## Install

You need Linux, Python 3.9 or later as `python3`, git, and Claude Code 2.1.295 or later (`claude --version`).

```bash
claude plugin marketplace add umairjavaid/ai-perf-harness#v0.3.0-beta.1
claude plugin install aiperf@aiperf
```

Then start a new Claude Code session. To remove it, see [Uninstall](docs/GETTING_STARTED.md#uninstall).

## Your first optimization

In the project you want to speed up, with your work committed to git:

```
claude --permission-mode default
> /aiperf:perf "generate.py takes 7 seconds, make it faster with the same output"
```

The option matters: Claude Code now starts in auto mode, which runs commands without asking you, and AIPERF refuses to run a mission that way. In an open session, press Shift+Tab until it says manual mode.

1. Claude reads the program and proposes a goal: what gets timed and what must stay the same.
2. You confirm the goal by running the one command it shows you. Claude cannot confirm it for you.
3. Claude measures, changes code and measures again. A version that is not faster, or gives another answer, is undone.
4. You get a report in `.perf/reports/report.md`. Nothing is committed or pushed.

No project at hand? [The sample workload](examples/first_run/README.md) is a small PyTorch text generator with real problems. [GETTING_STARTED.md](docs/GETTING_STARTED.md) has a first-run checklist.

## Example results

**A real run of the sample workload.** Every number was measured on a 4-core CPU cloud machine. The changes were scripted in advance, so this shows how AIPERF measures and decides, not what Claude finds by itself. You can [repeat it](examples/first_run/README.md) in about four minutes.

| Version | Before | After | Decision |
| --- | --- | --- | --- |
| Look only at the last 64 characters | 7.45 s | 6.23 s | dropped: faster, but the text changed |
| Keep keys and values of earlier characters | 7.45 s | 3.72 s | kept: same text |
| Run the eight prompts as one batch | 3.72 s | 1.92 s | kept: same text |
| One matrix for all attention heads | 1.96 s | 1.75 s | dropped: over 12 rounds the gain was not certain. A close call: three later runs of the demo kept it |

Timed again without AIPERF, 8 runs each in turn: 7.05 s before, 1.88 s after, with identical output. The [full report](examples/first_run/RESULT.md) is in the repository.

**Compared with plain Claude Code: not shown to be better.** In the last finished round, an earlier version ran five small CPU programs once each with Claude Haiku. Every session of both gave a faster program with the right answer. AIPERF's program was faster on one, level on one and slower on three. In total it used 4.1 times the tokens, and the typical session took 3.4 times as long. AIPERF had been tuned on these programs, and one session each is too few to conclude anything. What you get today is the measuring, the answer check and the record. [VALIDATION.md](docs/VALIDATION.md) has all the evidence.

## What works where

| | Status |
| --- | --- |
| **Supported:** one program on one Linux machine, CPU, through `/aiperf:perf` | tested, and used in real sessions |
| **Experimental:** one NVIDIA GPU | used on one laptop GPU (RTX 3050) |
| **Experimental:** the team of specialist agents (`/aiperf:perf-team`, `/aiperf:perf-mission`) | tested without a model; its benefit is unknown |
| **Not validated:** A100 or H100, several GPUs or nodes, TPU, AMD GPUs, Jetson and Android, Kubernetes | code exists, never run on the real hardware |
| **Not tested:** macOS, Windows, WSL | the resource guard relies on Linux |
| **Not supported:** unattended runs, production systems | do not use it there |

[EARLY_ACCESS.md](docs/EARLY_ACCESS.md) has the details.

## Know before you start

- **The hooks are not a security boundary.** They catch common accidents, such as `sudo`, a `kubectl` change or a model server started without a memory limit. They cannot see inside a program Claude writes and runs. Read a command before you approve it.
- **Programs run as you.** They can read your files. Use a machine, container or user account without production credentials.
- **The answer check compares the output you name.** It cannot notice work that was skipped without changing that output. Read the diff.
- **It costs tokens.** The plugin adds about 3,600 tokens to each session, and a mission uses more than asking Claude directly.
- **Nothing is sent anywhere by AIPERF.** Records stay in `.perf/` in your project and `~/.aiperf`. Claude Code itself talks to its model as usual.

## How it works

```
/aiperf:perf "make this faster"
  start    check the machine, set the goal      -> you confirm it once
  measure  time the original
    time the parts -> change the largest -> check: timed again, answer compared
    faster and the same: kept. Otherwise the best version comes back
  close    original and best timed once more in turn, then the report
```

Claude reasons and edits. `perfctl` measures and decides; it uses only the Python standard library. Hooks keep the two apart, so that Claude cannot edit a result or confirm its own goal. Specialist agents and playbooks for GPU kernels, serving, data loading and more are there when a problem needs them. [REFERENCE.md](docs/REFERENCE.md) explains all of it.

## Something wrong?

Start with [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md). `/aiperf:perf-status` shows where a mission stands.

## Feedback

Early Access exists to learn from real workloads, also from the ones where AIPERF did not help. Open an issue with the [feedback or bug form](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose). Please do not post source code, credentials or private data; the forms say what to leave out. AIPERF collects nothing by itself. [SUPPORT.md](SUPPORT.md) says what help to expect, [SECURITY.md](SECURITY.md) how to report a security problem, [CONTRIBUTING.md](CONTRIBUTING.md) how to send a change.

## License

MIT, see [LICENSE](LICENSE). Every agent, playbook, check and safety feature is in this repository and stays free ([boundaries](docs/OPEN_SOURCE_BOUNDARIES.md)). The method follows *AI Systems Performance Engineering* by Chris Fregly; this is an independent project, not affiliated with the author or publisher. Project documents: [architecture](docs/ARCHITECTURE.md), [roadmap](docs/ROADMAP.md), [decisions](docs/DECISIONS.md), [changelog](CHANGELOG.md).

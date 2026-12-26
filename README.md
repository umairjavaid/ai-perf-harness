# AIPERF: measured performance work inside Claude Code

**Early Access, version 0.3.0-beta.1. Experimental. Use it on a Linux development machine you trust, with Claude Code's permission prompts on.**

**What it is.** An open-source Claude Code plugin for systematic performance work: one measured improvement after another, working from the biggest part of the running time to the smallest, with every version tracked and checked. You say what is too slow. Claude finds where the time goes and tries fixes. A small program called `perfctl` times every version, checks that the answer is still the same, keeps the best version and writes down what was tried.

**The problem.** A faster program is not enough if nobody can say what changed, whether the gain is real, whether the answer is still right, or what is left to do. An AI assistant can be wrong about each of these. AIPERF takes the measuring and the decision away from the model, and leaves a record you can check.

**Who it is for.** Engineers with a slow program that runs from one command and gives a result that can be compared. It does not promise a speedup.

## Install

You need Linux, Python 3.9 or later as `python3`, git, and Claude Code 2.1.295 or later (`claude --version`).

```bash
claude plugin marketplace add umairjavaid/ai-perf-harness#v0.3.0-beta.1
claude plugin install aiperf@aiperf
```

Then start a new Claude Code session. [INSTALL.md](docs/INSTALL.md) has updating, uninstalling and an install without the plugin system.

## Your first optimization

[The sample program](examples/first_run/README.md) needs only Python. Or use your own project, committed to git:

```
claude --permission-mode default
> /aiperf:perf "python3 report.py is slow, make it faster, report.json must stay the same"
```

The option matters: Claude Code now starts in auto mode, which runs commands without asking you, and AIPERF refuses to run a mission that way. In an open session, press Shift+Tab until it says manual mode.

1. Claude reads the program and proposes a goal: what gets timed and what must stay the same.
2. You confirm the goal by running the one command it shows you. Claude cannot confirm it for you.
3. Claude measures, changes code and measures again. A version that is not faster, or gives another answer, is undone.
4. You get a report in `.perf/reports/report.md`. AIPERF commits and pushes nothing. While a mission is open, it refuses a `git push` by Claude until you approve it; a commit is up to Claude Code's permission prompt.
5. To go back, during the mission or after it, ask Claude for the version you want: `perfctl use N`, `use best` or `use original`.

[GETTING_STARTED.md](docs/GETTING_STARTED.md) has a checklist for your own project.

## What a result looks like

A real run of the sample program on a 4-core cloud machine. Its waste was planted and the changes were written beforehand, so this shows how AIPERF measures and decides, not what Claude finds. [Repeat it](examples/first_run/README.md) in about two minutes, without a model.

| Change | Before | After | Decision |
| --- | --- | --- | --- |
| Look visitors up in a set | 5.57 s | 3.40 s | kept: same report |
| Take percentiles from every tenth request | 3.40 s | 1.83 s | dropped: faster, but the answer changed |
| Group the response times once | 3.40 s | 1.99 s | kept: same report |
| Cut the hour out of the time stamp | 1.99 s | 0.52 s | kept: same report |
| Read the file in one go | 0.55 s | 0.58 s | dropped: not shown to be faster |

Timed again without AIPERF, 8 runs each in turn: 5.66 s before, 0.51 s after, with identical output. [Full report](examples/first_run/RESULT.md).

## How it works

```
/aiperf:perf "make this faster"
  start    check the machine, set the goal      -> you confirm it once
  measure  time the original
    time the parts -> change the largest -> check: timed again, answer compared
    faster and the same: kept. Otherwise the best version comes back
  close    original and best timed once more in turn, then the report
```

Claude reasons and edits. `perfctl` measures and decides; it uses only the Python standard library. Hooks keep the two apart, so that Claude cannot edit a result or confirm its own goal. [REFERENCE.md](docs/REFERENCE.md) explains all of it.

**How improvements are measured.** The same command runs several times before and after, under a memory limit. When the gain is small, both versions run in turn, up to 12 rounds, until it is clear whether the gain is real. The original and the best version are timed once more at the end. Two missions on one machine take turns, but other programs can still disturb a result.

**How correctness is checked.** After every run `perfctl` compares the output you named with the original's: exact bytes, text, or JSON with a tolerance. If it differs, the version is dropped, however fast it is. Only the output you named is compared, so name one that covers everything. The comparison cannot notice work that was skipped without changing that output, so read the diff.

## What works where

| | Status |
| --- | --- |
| **Enabled:** one program on one Linux machine, on the CPU, through `/aiperf:perf`: timing, answer check, rollback, report, local history, CPU profiling with py-spy | tested, and used in real sessions |
| **Experimental:** one NVIDIA GPU, CUDA, PyTorch and other frameworks | used on one laptop GPU (RTX 3050) and a CPU sample |
| **Experimental:** the specialist agents (`/aiperf:perf-team`, `/aiperf:perf-mission`) | tested without a model; their benefit is unknown |
| **Not validated:** A100 or H100, several GPUs or nodes, distributed training, TPU, AMD GPUs, Jetson and Android, Kubernetes | code exists, never run on the real hardware |
| **Disabled:** unattended runs | refused, but by a rule, not a sandbox |
| **Off limits:** production systems, untrusted code | nothing isolates a program AIPERF runs |
| **Not supported:** Windows, macOS, WSL | `perfctl` does not start on Windows; the others are not tested |

[EARLY_ACCESS.md](docs/EARLY_ACCESS.md) has the details.

## Known limitations

- **It is not a faster Claude Code.** Its purpose is the systematic way of working and the record, not a better speedup. In 45 sessions with Claude Haiku 5.5 on five CPU programs, three per program and configuration, an earlier version (`9e054aa`) showed no measurable difference in speed: 0.97x, 95% interval 0.91 to 1.03. It used 3.6 times the tokens and 2.3 times the time. Two of its 15 sessions ended with no gain because AIPERF's own checks stopped them; that is fixed, but not yet shown with a model on those programs. AIPERF had been developed on these programs, so this says little about others. [VALIDATION.md](docs/VALIDATION.md) has all the evidence.
- **It can stop too early.** Claude is told to work from the biggest part to the smallest, but a mission can still end while a bigger part was never tried. The report lists what is left.
- **It can keep a false gain.** AIPERF does not notice a second result file that broke, an answer that is right only for the timed input, an answer stored from an earlier run, work moved out of a time the program prints itself, or a machine that became faster between two runs. Read the diff and try the final version on other input. [EARLY_ACCESS.md](docs/EARLY_ACCESS.md#known-problems) says how each one looks.
- **The hooks are not a security sandbox.** They catch common accidents, such as `sudo`, a `kubectl` change or a model server started without a memory limit. They cannot see inside a program Claude writes and runs. Read a command before you approve it.
- **Programs run as you.** They can read your files and use the network. Use a machine, container or user account without production credentials.
- **It costs tokens.** The plugin adds about 18,000 characters to each session (measured with Claude Code 2.1.358; roughly 4,500 tokens at four characters each), and a mission uses more than asking Claude directly.
- **Nothing is sent anywhere by AIPERF.** Records stay in `.perf/` in your project and `~/.aiperf`. Claude Code itself talks to its model as usual.

## Something wrong?

Start with [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md). `/aiperf:perf-status` shows where a mission stands.

## Feedback

Early Access exists to learn from real workloads, also from the ones where AIPERF did not help. Open an issue with the [feedback or bug form](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose). Please do not post source code, credentials or private data; the forms say what to leave out. AIPERF collects nothing by itself. [SUPPORT.md](SUPPORT.md) says what help to expect, [SECURITY.md](SECURITY.md) how to report a security problem, [CONTRIBUTING.md](CONTRIBUTING.md) how to send a change.

## License

MIT, see [LICENSE](LICENSE). Every agent, playbook, check and safety feature is in this repository and stays free ([boundaries](docs/OPEN_SOURCE_BOUNDARIES.md)). The method follows *AI Systems Performance Engineering* by Chris Fregly; this is an independent project, not affiliated with the author or publisher. Project documents: [architecture](docs/ARCHITECTURE.md), [roadmap](docs/ROADMAP.md), [decisions](docs/DECISIONS.md), [changelog](CHANGELOG.md).

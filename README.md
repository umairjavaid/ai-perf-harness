# AIPERF: an AI performance engineer inside Claude Code

**Early Access, version 0.3.0-beta.1. Experimental. Use it on a Linux development machine you trust, with Claude Code's permission prompts on.**

AIPERF is an open-source harness that makes Claude Code work like an AI performance engineer: on training, inference, GPU kernels, data loading and the machine underneath, and on the ordinary code around them. It works from the biggest part of the running time to the smallest, one measured improvement after another.

- **Claude does the reasoning,** with 39 agents, 45 skills and 56 scenario guides that follow *AI Systems Performance Engineering* (Fregly).
- **`perfctl` keeps score.** This small program times every version, checks that the answer is still the same, and keeps the best version.
- **A local record** in `.perf/` in your project holds what was tried, what was kept or dropped and why, with a readable report.
- **Hooks enforce the rules,** so Claude is stopped when it tries to confirm its own goal, edit a result or start a model server that takes all your memory.

**How far it is proven.** The measuring, checking and undoing are tested and were used in real sessions on CPU programs, on one laptop GPU (RTX 3050 6 GB) and on a single Colab Tesla T4 (including `perfctl profile --tool nsys`, PyTorch profiler and `perfctl goodput`). No real session has yet shown a wrong answer being caught; that is shown only in tests. Large datacenter GPUs (A100/H100), TPUs, several GPUs and clusters are written but have never run on real hardware. [How it works (profiling, measurement, ML & FAQ)](docs/HOW_IT_WORKS.md) and [What works where](#what-works-where) have the details. AIPERF does not promise a speedup.

## What it works on

| Area | Typical request | Specialists | Scenario guides, and how many were used in a real session |
| --- | --- | --- | --- |
| Training, data and frameworks | "the GPU waits for data", "`torch.compile` gives nothing", "out of memory" | data pipeline, PyTorch, compiler, memory | 10, of which 2 |
| Inference and serving | "the first token is slow", "p99 is too high", "serve more users per GPU" | deployment, engine tuning, quantization, scale-out, operations, classic models, recommenders, image and video | 18, of which 1 |
| GPU kernels | "this CUDA kernel is slow" | kernel analyst, optimizer, author | 5, of which 1 |
| Several GPUs and nodes | "8 GPUs are only 3 times faster" | distributed training, collectives and network | 4, none |
| Host, containers and drivers | "slow in Docker", "the GPU is not used" | operating system, GPU driver, containers and clusters | 10, of which 3 |
| Operations, cost and correctness | "what will this cost?", "is it still accurate?" | capacity, power, regressions, incidents, numerics | 9, none |

[SCENARIOS.md](docs/SCENARIOS.md) has all 56 guides and says for each one how it was tested. [BOOK_COVERAGE.md](docs/BOOK_COVERAGE.md) maps them to the book.

## Codex, Cursor, and other agents

`perfctl` is a standalone stdlib-only Python CLI that works with any coding agent or by hand (validated end to end with Google Antigravity on CPU, RTX 3050, and Colab Tesla T4). The light route also installs per project into Codex and Cursor with the same safety refusals once you allow the project's hooks: [setup, status and limits](docs/CLIENTS.md). Everything below is about Claude Code.

## Install

You need Linux, Python 3.9 or later as `python3`, git, and Claude Code 2.1.295 or later (`claude --version`).

```bash
claude plugin marketplace add umairjavaid/ai-perf-harness
claude plugin install aiperf@aiperf
```

Then start a new Claude Code session. [INSTALL.md](docs/INSTALL.md) has updating, uninstalling and an install without the plugin system.

## How to use it

You need a program that one command runs. It should take seconds rather than milliseconds, give the same result each time, and write or print that result. If you have none at hand, start with the [practice run](#practice-run).

**1. Commit your project.** You can then always compare and go back. Add `/.perf/` to `.gitignore`: AIPERF keeps its record there.

**2. Open Claude Code in the project folder, with permission prompts on:**

```bash
claude --permission-mode default
```

The option matters: Claude Code now starts in auto mode, which runs commands without asking you, and AIPERF refuses to run a mission that way. In an open session, press Shift+Tab until it says manual mode.

**3. Say what is too slow, and what must stay the same:**

```
/aiperf:perf "python3 generate.py is slow, make it faster, the text it prints must stay the same"
```

| You have | Say for example |
| --- | --- |
| a script or data job | `"python3 report.py takes 40 s, make it faster, report.json must stay the same"` |
| a number the program prints | `"raise tokens_per_s of python3 bench.py, the text in out.txt must stay the same"` |
| a program that should stay on the CPU, on a machine with an NVIDIA GPU | add `"this is a CPU program, start with --device cpu"` |
| training or a model server on one GPU (experimental) | `"python3 train.py --steps 200 is slow, losses.json must stay within 1%"` |

**4. Let it work, and approve commands as they come.** Claude measures, finds the largest part and changes it. Code writes down every command, number and version meanwhile. Your goal counts as Claude understood it, and the report says that nobody confirmed it. Leave the project's files alone meanwhile, and run nothing else that is heavy.

**5. The comparison.** When Claude is done, AIPERF runs the original and the changed versions in turn and compares their answers. A version that is not faster, or gives another answer, is taken out. This can take a few minutes.

**6. Read the result.** The report is `.perf/reports/report.md`: every version, before and after, and what is left. Then read `git diff`, run the final version once on other input, and commit what you agree with. AIPERF commits and pushes nothing.

**Stop, go on, go back.** Press Esc to stop. `/aiperf:perf-status` shows where the mission stands, also in a later session, and `/aiperf:perf` goes on with it. To go back, ask Claude for the version you want: `perfctl use N`, `use best` or `use original`.

If something is refused or looks wrong, [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) lists the messages and what to do. [GETTING_STARTED.md](docs/GETTING_STARTED.md) has a checklist for your own project.

### Practice run

This makes a small project with a slow program in it. It needs only Python and git:

```bash
mkdir aiperf-practice && cd aiperf-practice && git init
cat > slow.py <<'EOF'
import json

words = [f"w{(i * 7919) % 6000}" for i in range(60000)]

unique = []
for w in words:
    if w not in unique:
        unique.append(w)

counts = {w: 0 for w in unique}
for w in words:
    counts[w] += 1

json.dump(counts, open("out.json", "w"))
EOF
printf '/.perf/\nout.json\n' > .gitignore
git add -A && git commit -m "Before AIPERF"
claude --permission-mode default
```

Then type `/aiperf:perf "python3 slow.py is slow, make it faster, out.json must stay the same"` and go on from step 4 above.

There is also [a sample that needs no model](examples/first_run/README.md), and [a small PyTorch text generator](examples/pytorch_text/README.md) that runs on the CPU.

### Test your own changes, without Claude

`perfctl` also works by itself. You make the changes; it times them, checks the answer and keeps the record. In the practice project:

```bash
git clone https://github.com/umairjavaid/ai-perf-harness ~/ai-perf-harness
perfctl() { python3 ~/ai-perf-harness/scripts/perfctl.py "$@"; }

perfctl start "make it faster" --run "python3 slow.py" --output out.json --keep "counts every word"
perfctl confirm-slo --by "$USER"      # you agree with the goal it printed
perfctl measure                       # times the original
```

Now change the program. In `slow.py`, replace the four lines that build `unique` with `unique = list(dict.fromkeys(words))`. Then:

```bash
perfctl check "find the words with dict.fromkeys" --part "find unique=90%" --less none \
  --does "slow.py: the last loop still counts every word" --untimed "one loop takes nearly all of it"
```

It answers `kept` or `not kept`, with the times and the reason. A version that is not kept is taken out of your files again. `--part` names what you sped up and your estimate of its share; `--less none` says that the program still does all its work, `--does` where, and `--untimed` why you did not time the parts first. Repeat with the next change, and finish with:

```bash
perfctl close --stopped "good enough"
perfctl report --print
```

`perfctl <command> --help` shows the options, such as `--output -` for a result that is printed, `--compare text --rtol 0.05` (or `--compare json --rtol 0.05`) for ML losses or metrics that may shift slightly under mixed precision, `--build make` for compiled CUDA/C++ programs, and `--metric` for a number the program prints itself. For long-running model servers (vLLM / SGLang), see [examples/vllm/README.md](examples/vllm/README.md) and [HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## How a mission runs

There are two ways to work. Both use the same `perfctl`, hooks and record.

**`/perf`, the default on one machine.** One Claude does the work as it sees fit, because the full team was slow and used many tokens. Code keeps the record beside it: it opens before the first command and closes when the turn ends, with a verdict for each change. Every job has the same 16 steps, from the goal and the useful share of the time to what is left, and each ends as done, stated, not applicable, not measured or missing ([the list](docs/COMPONENTS.md)). Claude decides the cause and the fix. AIPERF asks only for what the record lacks: once before the first change, once for a change without a reason, once at the end. When the parts are timed, it names guides near the largest one with their specialists, and after two changes without a gain a specialist to ask. For a system that Claude reaches only through commands, each change is judged from the numbers the system printed before and after it, and `perfctl` cannot undo a change there. Two earlier forms of it were tried in real sessions, this one was not yet. [Which problem leads to which agent](docs/ROUTES.md).

```
/perf "make this faster"
  record opened: your goal, a copy of the program
    Claude measures, finds the cause, changes the largest part first
    every command, time, number and version is written down
  turn ends: original and changed versions run in turn, answers compared
    faster and the same: kept. Otherwise the best version comes back
  report: each bottleneck with its size, why it came first, before and after,
          what was left, how sure the numbers are, and how to repeat it all
```

`perfctl start` opens a mission that judges every change on its own while the work goes on.

**`/perf-team` and `/perf-mission`, the engineering team.** `/perf-team` is a small team for a hard problem on one machine. `/perf-mission` is the whole team, for several GPUs or nodes. Every change is a written experiment, and different agents diagnose, plan and judge it. This costs several times the tokens of `/perf`, and no test has shown yet that it finds more.

```
/perf-mission "cut the training step time by 25% on our GPUs"
  inventory, goal                                   -> you confirm it once
  baseline, then the quick wins from the checklist
    profile -> diagnose the cause -> specialists propose, at most three ideas
    -> planner writes the contract: one change, what it should do, what must hold
    -> before run, change, after run -> perfctl verdict: accept, reject or repeat
  until one of seven stop rules fires, then the report
```

## What's inside

| Part | Count | Where |
| --- | --- | --- |
| Agents | 39, and 4 division leads, all called through one entry, `specialist` | `roles/`, generated from `spec/roster.json` |
| Skills: the method and the domain playbooks | 45 | `skills/` |
| Scenario guides | 56, and a method for any other problem | `spec/scenarios.json` |
| Quick-win checklist | 122 items | `spec/checklist.json` |
| Slash commands | 11 | `commands/` |
| Hooks | 11 scripts on 8 events | `hooks/hooks.json`, `scripts/hooks/` |
| Rules | 8 files | `rules/aiperf/` |
| Engine | `perfctl`, Python standard library only | `scripts/perfctl.py`, `scripts/aiperf/` |

**The agents.** Ten run the method, from the first question to the report: intake, inventory, baseline, profiling, diagnosis, planner, verification, recorder and explainer, led by the chief performance engineer, which is the role the main session takes. Twenty-two are specialists in seven divisions: hardware and capacity, platform, networking, storage and data, GPU kernels, frameworks and compilers, and inference. Seven support them: safety, numerical correctness, code mapping, regressions, incidents, autotuning and research. `perfctl roster --applicable` lists the ones that fit your machine and task.

## What is enforced, not just suggested

These rules are code in `perfctl` and the hooks, not advice in a prompt. "Team" means `/perf-team` and `/perf-mission`.

| Rule | `/perf` | Team | Enforced by |
| --- | --- | --- | --- |
| **You stay in charge** | | | |
| No project change before you confirm the goal; changing the goal, guards or budget later withdraws your yes | no: Claude starts at once, the original is kept, and the report says that nobody confirmed the goal | yes | `pre_edit` and `pre_bash` hooks |
| Claude cannot confirm the goal or approve a live change | yes | yes | `pre_bash` and `pre_edit` hooks |
| No `git push` and no change to a cluster, cloud, service or running container without your approval, in a project with a mission | yes | yes | `pre_bash` hook |
| `sudo`, drivers, packages and reboots stay with you, also without a mission | yes | yes | `pre_bash` hook |
| No missions without a person: auto mode, skipped permissions and `claude -p` are refused | yes | yes | `pre_bash` hook |
| No command that switches a protection off (ECC, checkpoints, health checks, access control) where others use the system, without your yes | yes | yes | `pre_bash` hook; it knows the common words |
| No load generator against a system that you, the goal or its own output call live, without your yes | yes | yes | `pre_bash` hook; it knows the common tools and words |
| **A gain must be real** | | | |
| No change before the original is measured; on the team route, before a contract is open | the original is copied first and timed at the end | yes | `pre_edit` and `pre_bash` hooks |
| Before and after use the same command and benchmark script | yes | yes | `perfctl check` and `verdict` compare a hash |
| The gain must be larger than the noise. On `/perf` every gain also needs at least one round in which both versions run in turn, if they can be swapped; on the team route small ones do | yes | yes | `perfctl check`, `try` |
| Each change has a reason, written before its result, or the record shows it as missing | asked for once, never made up | in the contract | `pre_bash`, `pre_edit` hooks; code cannot tell whether a reason is true |
| Where they apply, nine practices of the book are looked for, such as accuracy after lower precision or slow requests beside the average, and a gap shows as missing. On GPU and AI jobs up to four checks that fit the largest measured part are shown at a time, and the record says what became of each | asked for at the end, never made up | no | `perfctl steps` and the hooks; what applies is found by words |
| A different answer is dropped, however fast it is | yes | yes | `perfctl check` and `verdict`; only you can waive the check, on the team route |
| Work that has to stay is accounted for: before a version is timed, `check` asks for times of the parts and where the new code still does that work. The answers are Claude's word | only with `perfctl start` | no | `perfctl check` |
| A dropped change to your project's files is undone, and your own edits stay | yes | yes | file copies in `.perf/snapshots/` |
| A GPU program is profiled once before its first change, or the record says why it could not be | yes, asked three times at most | a profile behind each share | `pre_edit` and `pre_bash` hooks; `nsys`, PyTorch profiler and `goodput` validated on RTX 3050 and Colab Tesla T4 |
| A GPU run must really use the GPU, and one side may not be throttled alone | yes | yes | telemetry from the guard |
| Claude's normal ways of editing results and history are blocked, and a changed record shows | yes | yes | hooks and `perfctl verify`; evidence, not a lock |
| **The machine is safe** | | | |
| The hardware is studied and each run checked before it starts: memory, disk, ports, device, battery | yes | yes | `perfctl inventory` and `preflight` |
| Model servers, training and profilers run only with limits on memory, and on GPU memory and temperature | yes | yes | `pre_bash` hook and the resource guard |
| When a GPU is present and cannot be used, a program that may need it stops and never runs on the CPU quietly; a CPU job goes on | yes | yes | `preflight` |
| **The method of the team** | | | |
| Every change has a contract: one change, its predicted effect, what must hold, how to undo it | no | yes | `post_write` hook and `perfctl contract check` |
| Diagnosis, planning and verification are done by separate agents | no | yes | `perfctl verdict` refuses without their answers |
| A share of the time needs a profile behind it | no | yes | `post_write` hook and `verdict` |
| When a gain does not come from the predicted cause, the experiment is repeated; a gain that holds is kept and the diagnosis is marked wrong | no | yes | `perfctl verdict` |
| A rejected change is not tried again in the same setting, and a part is parked after three rejects | no | yes | `perfctl contract check` |
| Only specialists that fit the machine are called, once a mission's goal is confirmed and its hardware known | yes | yes | `pre_agent` hook |
| Seven stop rules: target met, hardware limit, small gains, budget, no ideas, conflicting limits, broken measurements | no | yes | `perfctl stop-check` |

**What is not enforced:** the order of work and how the cause is found. On `/perf`, Claude is told to go from the largest part to the smallest, and nothing is refused because of the order. It can end early, with a large part left. After `/perf` code keeps the record, but it judges a change to a system only from numbers that the system printed before and after it. Only you can end the record: write that you want none. Hooks also cannot see inside a program that Claude writes and runs. [REFERENCE.md](docs/REFERENCE.md) has every rule and [what the hooks cannot stop](docs/REFERENCE.md#what-the-hooks-cannot-stop).

## Hooks

| When | Hook | Does |
| --- | --- | --- |
| Session starts | `session_start` | shows Claude where an open mission stands |
| You send a request | `prompt_submit` | opens the record at `/perf`; points Claude to it when you ask for speed in plain words |
| Before a command | `pre_bash` | refuses live changes, `sudo`, unguarded heavy jobs, edits to results and missions without a person; after `/perf`, asks once for what the record lacks before a change |
| Before an edit | `pre_edit` | refuses edits before the original is measured; on the team route, before the goal is confirmed and without a contract |
| Before another tool that writes or runs something | `pre_other` | applies the same rules to PowerShell and to tools of MCP servers |
| Before an agent | `pre_agent` | refuses agents that do not fit this machine, and identical repeats |
| After an edit | `post_write` | checks contracts, profiles and hand-offs as they are written |
| After a command | `post_bash` | after `/perf`: writes down the command and its numbers; names guides near the largest part once |
| Around agents | `post_agent`, `subagent` | record who was asked and what came back |
| Claude wants to stop | `stop_gate` | sends Claude back when a contract still waits for its verdict; reminds once when a version was not measured; after `/perf`, closes the record, shows you the recorded gain, and sends Claude back once when it names a higher one or a number that no command printed, or when steps are missing |

`AIPERF_HOOK_PROFILE=minimal` keeps only the safety gates and the protection of results. `AIPERF_HOOKS=off` switches all hooks off. Every refusal in a mission is logged in `.perf/audit.jsonl`.

## Commands

With the plugin, commands carry its name: `/aiperf:perf`, `/aiperf:perf-status` and so on.

| Command | Does |
| --- | --- |
| `/perf` | the front door: checks the machine, picks the path and runs it |
| `/perf-team` | the small team on one machine, for a problem `/perf` did not solve |
| `/perf-mission` | the whole team, for several GPUs or nodes |
| `/perf-status`, `/perf-report` | where a mission stands; the report and a plain summary |
| `/perf-deploy` | gets a model serving with sensible defaults, then tunes it |
| `/perf-incident` | finds likely causes of a hang, NaN, out-of-memory or GPU error |
| `/perf-regression` | checks for a slowdown and finds the change that caused it |
| `/perf-estimate` | estimates memory, compute, GPU count and cost, without running anything |
| `/perf-approve` | shows you a pending live change and the command that approves it |
| `/perf-improve` | proposes one tested change to AIPERF from its own failures |

## perfctl at a glance

Claude runs these for you, except the ones marked as yours. In a plugin install, `perfctl` stands for `python3 <plugin folder>/scripts/perfctl.py`.

| Command | Does |
| --- | --- |
| `perfctl doctor` | checks the machine, one line per check with the fix |
| `perfctl session -- claude` | yours: starts Claude Code with one memory limit for everything it starts (needs a systemd user session) |
| `perfctl confirm-slo`, `approve`, `allow-live-load`, `pause`, `resume` | yours only: confirm the goal, approve a live change or load on a live system, switch the edit gate off and on |
| **`/perf`** | |
| `perfctl finish` | compares the original and the changed versions of a program in turn and writes the report; the end of a turn runs it by itself when the program is quick |
| `perfctl start`, `measure` | opens a mission that is judged step by step; times the original |
| `perfctl time`, `where`, `left` | times the parts; profiles; lists what remains |
| `perfctl check` | times a version, compares its answer, then keeps or undoes it |
| `perfctl use N`, `use best`, `use original` | puts any version back, also after the mission |
| `perfctl stuck`, `mode quick` | lists the specialists that fit; hands the mission to the team |
| **Team** | |
| `perfctl init`, `recipe init`, `baseline` | sets up a mission, its benchmark and its starting point |
| `perfctl checklist`, `rank` | quick wins for this machine; the parts by how much they can give |
| `perfctl contract check`, `try`, `verdict` | the experiment: checked, run in turn and judged |
| `perfctl sweep`, `stop-check`, `roster --applicable` | tunes one setting; applies the stop rules; lists the agents that fit |
| **Both** | |
| `perfctl next`, `status`, `close`, `report` | the next step; where things stand; the end and its report |
| `perfctl scenario`, `inventory`, `preflight`, `guard` | the guides; the hardware; the check before a run; the limits during it |
| `perfctl profile --device gpu -- CMD` | after `/perf`: a short profile of a GPU program: how long the GPU works, copies and waits, and its largest kernels |
| `perfctl goodput` | how much of a run the GPU works, and what it waits for, from a profiler's file |
| `perfctl steps`, `step`, `limit` | after `/perf`: the 16 steps of the job with the state of each; why one was left out; limits for `next` |
| `perfctl reproduce [N]`, `verify`, `memory`, `regress` | repeats an experiment; checks the records; past missions; looks for slowdowns |

[REFERENCE.md](docs/REFERENCE.md) explains them, and `perfctl <command> --help` lists the options.

## What a result looks like

A real run of the sample program on a 4-core cloud machine. Its waste was planted and the changes were written beforehand, so this shows how AIPERF measures and decides, not what Claude finds. [Repeat it](examples/first_run/README.md) in about two minutes, without a model.

| Change | Before | After | Decision |
| --- | --- | --- | --- |
| Look visitors up in a set | 5.57 s | 3.40 s | kept: same report |
| Take percentiles from every tenth request | 3.40 s | 1.83 s | dropped: faster, but the answer changed |
| Group the response times once | 3.40 s | 1.99 s | kept: same report |
| Cut the hour out of the time stamp | 1.99 s | 0.52 s | kept: same report |
| Read the file in one go | 0.55 s | 0.58 s | dropped: not shown to be faster |

On another machine the times differ, and so can the reason a version is dropped. Timed again without AIPERF, 8 runs each in turn: 5.66 s before, 0.51 s after, with identical output. [Full report](examples/first_run/RESULT.md).

**A real GPU result (Colab Tesla T4, 25M-parameter PyTorch training loop):**

| Stage | Wall time (`perfctl`) | `nsys` + `perfctl goodput` trace | Top kernels (`nsys`) | Output check |
| --- | --- | --- | --- | --- |
| Before (PyTorch defaults) | 22.07 s | 20.6 s span (79.9% working, 1.5% copy, 18.6% idle) | FP32 `volta_sgemm_128x64_*` (2.93 s, 2.31 s, 2.23 s) | baseline |
| After (FP16 autocast, SDPA, fused AdamW, deferred sync) | **9.08 s (2.43x)** | 7.23 s span (55.2% working, 0.3% copy, 44.5% idle) | Turing FP16 `turing_fp16_s1688gemm` (0.52 s), fused attention `fmha_cutlassB` (0.28 s), `FusedAdamMathFunctor` (0.23 s) | identical output, verified in turn (23.62 s vs 9.50 s) |

**How improvements are measured.** The same command runs several times before and after, under a memory limit. Then both versions run in turn, once for a clear gain and up to 12 rounds for a small one, until it is clear whether the gain is real. The original and the best version are timed once more at the end. Two missions on one machine take turns, but other programs can still disturb a result. See [HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) and [MEASUREMENT_METHOD.md](docs/MEASUREMENT_METHOD.md) for profiling tools, goodput calculation, and statistical rules.

**How correctness is checked.** `perfctl` compares the output you named with the original's: exact bytes, text, or JSON with a tolerance. Only that output is compared, so name one that covers everything. The comparison cannot notice work that was skipped without changing that output, so read the diff.

## What works where

| | Status |
| --- | --- |
| **Enabled:** one program on one Linux machine, on the CPU, through `/aiperf:perf`: timing, answer check, rollback, report, local history, CPU profiling with py-spy | tested; timing, answer check and rollback also used in real sessions ([counts](docs/VALIDATION.md)) |
| **Experimental:** one NVIDIA GPU, CUDA, PyTorch and other frameworks | tested end to end on a laptop GPU (RTX 3050 6 GB) and a single Colab Tesla T4, including `perfctl profile --tool nsys` and `perfctl goodput` ([counts](docs/VALIDATION.md)) |
| **Experimental:** the specialist agents (`/aiperf:perf-team`, `/aiperf:perf-mission`) | tested without a model; their benefit is unknown |
| **Not validated:** A100 or H100, several GPUs or nodes, distributed training, TPU, AMD GPUs, Jetson and Android, Kubernetes | code exists, never run on the real hardware |
| **Disabled:** unattended runs | refused, but by a rule, not a sandbox |
| **Off limits:** production systems, untrusted code | nothing isolates a program AIPERF runs |
| **Not supported:** Windows, macOS, WSL | `perfctl` does not start on Windows; the others are not tested |

[EARLY_ACCESS.md](docs/EARLY_ACCESS.md) has the details.

## Known limitations

- **It is not a faster Claude Code.** Its purpose is the systematic way of working and the record, not a better speedup. In 45 sessions with Claude Haiku 5.5 on five CPU programs, three per program and configuration, an earlier version (`9e054aa`) showed no measurable difference in speed: 0.97x, 95% interval 0.91 to 1.03. It used 3.6 times the tokens and 2.3 times the time. Two of its 15 sessions ended with no gain because AIPERF's own checks stopped them; that is fixed, but not yet shown with a model on those programs. AIPERF had been developed on these programs, so this says little about others. [VALIDATION.md](docs/VALIDATION.md) has all the evidence.
- **It can stop too early.** Claude is told to work from the biggest part to the smallest, but a mission can still end while a bigger part was never tried. The report lists what is left.
- **It can keep a false gain.** AIPERF compares one output, for one input unless a second is named (`perfctl measure --second`). When another result file changed, an answer seems to be stored, or only a time that the program prints improved, it asks Claude for a reason and shows you both, but it cannot check the reason. Read the diff and try the final version on other input. [EARLY_ACCESS.md](docs/EARLY_ACCESS.md#known-problems) says how each one looks.
- **The record is evidence, not a lock.** Hooks block Claude's normal ways of editing it. When anything but `perfctl` changes a protected file of the record, `perfctl verify` shows it, and no further version is judged until you have looked. But a program that runs under your account, also one that Claude wrote, could still change the files, and with effort hide it.
- **The record can lack things.** After `/perf` code opens and closes it, and in our last test with a model (18 sessions, an earlier version, `0155600`) it was there every time. What it lacked was the explanation: reasons, order, what was left. Claude is now asked for them, and a step that nobody did or explained is shown as missing. That has not been tried with a model yet.
- **Times per part are taken from what a program prints.** `perfctl` times whole versions itself, but `perfctl time` reads the parts from a copy with timers that Claude writes. They count as measured only when the copy also gives the program's answer and takes about as long; otherwise they are marked as claimed. A script that does both and makes the part times up cannot be told apart. The before and after of a change do not depend on them.
- **The hooks are not a security sandbox.** They catch common accidents, such as `sudo`, a `kubectl` change or a model server started without a memory limit. They cannot see inside a program Claude writes and runs. Read a command before you approve it.
- **Programs run as you.** They can read your files and use the network. Use a machine, container or user account without production credentials.
- **It costs tokens.** The plugin adds about 1,200 characters to a session and about 3,000 to one that starts with `/perf` (measured with a stand-in for the model). In our last test with a model, sessions of an earlier version (`0155600`) used 1.3 times the tokens of plain Claude Code. The questions about missing steps came after that and will add some.
- **AIPERF sends your files and records nowhere.** Records stay in `.perf/` in your project and `~/.aiperf`. Only `perfctl tools --install` downloads something: missing profilers, from GitHub and conda-forge into `~/.cache/aiperf/tools`. Claude Code itself talks to its model as usual.

## Something wrong?

Start with [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md). `/aiperf:perf-status` shows where a mission stands.

## Feedback

Early Access exists to learn from real workloads, also from the ones where AIPERF did not help. Open an issue with the [feedback or bug form](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose). Please do not post source code, credentials or private data; the forms say what to leave out. AIPERF collects nothing by itself. [SUPPORT.md](SUPPORT.md) says what help to expect, [SECURITY.md](SECURITY.md) how to report a security problem, [CONTRIBUTING.md](CONTRIBUTING.md) how to send a change.

## License

MIT, see [LICENSE](LICENSE). Every agent, playbook, check and safety feature is in this repository and stays free ([boundaries](docs/OPEN_SOURCE_BOUNDARIES.md)). The method follows *AI Systems Performance Engineering* by Chris Fregly; this is an independent project, not affiliated with the author or publisher. Project documents: [architecture](docs/ARCHITECTURE.md), [roadmap](docs/ROADMAP.md), [decisions](docs/DECISIONS.md), [changelog](CHANGELOG.md).

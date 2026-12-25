# aiperf: an agent harness for AI systems performance engineering

aiperf turns Claude Code into an AI performance engineering team. It is built in the style of [ECC](https://github.com/affaan-m/ecc) (agents, skills, commands, hooks, rules), but for one job: making AI training and inference faster, cheaper and more efficient, with proof.

The team of 39 agents follows the method and the stack layers of *AI Systems Performance Engineering* (Chris Fregly). This is an independent project, not affiliated with the book's author or publisher. Advice from other sources is marked "outside the book". The method is a strict before/after loop. Agents do the reasoning. A small deterministic tool, `perfctl`, keeps score, and hooks make the rules hard to skip.

## Start here

```
/perf "make my vLLM server answer faster on this laptop"
```

`/perf` checks the machine (`perfctl doctor`), picks the path (tune, deploy, estimate, incident, regression check), asks at most one question, and runs it. You confirm the target yourself with one command; nothing heavy runs before that and before the machine check passes.

For a hard memory limit on everything the session starts, launch Claude Code through the harness:

```bash
perfctl session -- claude
```

## What's inside

| Part | Count | Where |
| --- | --- | --- |
| Agents (6 levels, 7 stack divisions) | 39 agents + 4 division leads | `agents/`, generated from `spec/roster.json` |
| Skills (method loop + domain playbooks) | 45 skills | `skills/` |
| Slash commands | 11 commands | `commands/` |
| Hooks | 7 hook scripts on 5 events | `hooks/hooks.json`, `scripts/hooks/` |
| Rules | 8 rule files; only `always.md` is loaded in every session, the team routes read the others | `rules/aiperf/` |
| Quick-win checklist | 32 items | `spec/checklist.json` |
| Scenario cards | 56 scenarios and a general method | `spec/scenarios.json` |
| State engine | `perfctl` | `scripts/perfctl.py`, `scripts/aiperf/` |
| Hand-off and recipe schemas | 8 | `schemas/` |
| Tests | unit tests + labelled engine evals | `tests/`, `evals/` |

## Project documents

The product charter and the plan live in `docs/`: [charter](docs/CHARTER.md), [product strategy](docs/PRODUCT_STRATEGY.md), [architecture](docs/ARCHITECTURE.md), [open-source boundaries](docs/OPEN_SOURCE_BOUNDARIES.md), [commercial platform (future)](docs/COMMERCIAL_PLATFORM.md), [roadmap](docs/ROADMAP.md), [decisions](docs/DECISIONS.md), [compatibility](docs/COMPATIBILITY.md) and [validation evidence](docs/VALIDATION.md).

## How a mission runs

On one machine, `/perf` takes the **light route**. Claude works alone and freely; perfctl measures, compares and keeps the best version:

```
/perf "this report takes a minute, make it faster"

perfctl start (machine check, goal, recipe) -> you confirm the goal once -> perfctl measure (the original)
   +--> perfctl time records the parts; change the largest -> perfctl check: timed again, answer compared with the original's
   |    faster and the same: kept. Otherwise the best version is put back
   +---- until Claude sees nothing more to fix
perfctl left: every part of the best version with its time, adding up to the total
   +--> try each part of a tenth or more, with the scenario card that fits -> perfctl check -> list again
perfctl close: the original and the best version once more in turn, then the report
```

A profiler (`perfctl where`) runs only when timings do not show where the time goes. No agent is called unless Claude is stuck in a specialist's field (`perfctl stuck`).

Several GPUs or nodes (`/perf-mission`), or a hard problem on one machine (`/perf-team`), get the team of agents:

```
/perf-mission "my training job is slow, find what is worst and fix it"

perfctl doctor (machine check; `perfctl tools --install` sets up missing profilers) -> intake (one question at most) -> you run perfctl confirm-slo
   -> perfctl recipe init -> preflight -> baseline (in the resource guard)
   -> hygiene pass: perfctl checklist, one contract per unmet quick win
   +--> profile (every share cites a tool and a file) -> pick top Amdahl ceiling
   |    -> code-intelligence maps it to source -> diagnose (regime + confirmed cause)
   |    -> lead routes -> applicable specialists propose -> lead merges (max 3)
   |    -> planner writes the experiment contract (one change, predictions, guards, rollback)
   |    -> before run -> change -> after run (identical recipe, GPU telemetry recorded)
   |    -> perfctl verdict (accept / suspicious / reject / void; baseline ratchets on accept)
   |    -> recorder documents the setting -> perfctl stop-check
   +---- loop until a stop rule fires -> perfctl report + explainer at the user's level
```

`/perf-team` is **quick mode**, for one machine: three agent calls per iteration instead of eight (`diagnosis` profiles, confirms and proposes in one call; the planner and verification stay separate). After a rejected fix the full effort tiers apply to that bottleneck.

## The team, and who calls whom

In the team routes the main session starts every agent, so each delegation is logged and gated in one place. Every agent has a named caller, and a repo test fails if one does not:

- The method agents (inventory, baseline, profiling, diagnosis, planner, verification, recorder) are the steps of the loop.
- Divisions with three or more specialists have a lead (platform, GPU kernel, framework, inference). The others are called directly; `perfctl next` returns the route.
- `code-intelligence` runs before diagnosis at medium and high effort. `autotuning-loop` owns `perfctl sweep`. `research-scout` is called when fixes keep being rejected or every bottleneck is parked, and marks ideas that are outside the book. `guardrails-governance` and `correctness-numerics` run at the gate and after numeric changes. `regression-sentinel` and `incident-troubleshooter` run from their commands.
- `perfctl roster --applicable` filters the team by the hardware inventory and the task. A multi-GPU specialist is not called on a one-GPU machine; the hook blocks it.

## What is enforced, not just suggested

| Rule from the design | Enforced by |
| --- | --- |
| No change without a confirmed SLO and an open contract | `pre_edit` blocks edits and `pre_bash` blocks shell writes (`sed -i`, redirects, `patch`, inline Python and similar) in an active mission. Only the user confirms (`perfctl confirm-slo`), and editing the SLO, guards, budget, thresholds or mode afterwards withdraws it |
| The agent cannot switch its own gates off | the SLO confirmation, sandbox marks and pause live in `.perf/approvals/`, written only by human-only commands the hook refuses from Claude |
| Contract has every field: regime, one change, outcome + mechanism prediction, guards, recipe, rollback | `post_write` hook runs `perfctl contract check` on every contract write |
| Before and after use the identical recipe | `perfctl verdict` voids runs whose recipe hash differs |
| Verdict logic (accept, suspicious then rerun, reject on mechanism-only, neither, or any broken guard) | `scripts/aiperf/verdict.py`, unit-tested |
| An unmeasured guard counts as broken | `verdict.py` |
| A rejected change is undone | perfctl copies the project's files when a contract opens and puts them back on a reject. Only the files the contract names (`change.files`) move; other changes and later edits are reported, and a copy of whatever is replaced stays in `.perf/snapshots/`. Changes outside the project's files still need the contract's rollback step |
| A faster wrong answer is rejected | the recipe's `outputs` names the result file and tolerance; `verdict` compares before and after. Without it the verdict warns |
| Slow drift cannot pass for a gain | `perfctl capture-pair` alternates before and after runs, and the gain per round decides (D-016). Used when the recipe starts from the project's files |
| Every guard the user confirmed is in the contract, no looser | `perfctl contract check` and `verdict` |
| The bar is fixed before the result is known; captured timings are not edited | `perfctl capture` log, checked by `verdict` |
| A before run that drifted from the baseline proves nothing | `verdict.py` |
| Baseline only improves (ratchet); noisy baselines refused | `perfctl baseline` and `verdict` |
| Rejected changes never retried in the same context | tried-change ledger, keyed by change key + a context hash of machine-read facts (GPU, driver, CUDA, kernel) and the baseline recipe |
| A share of time needs a measurement behind it | `post_write` rejects a breakdown item without `source_tool` and an existing `evidence_file`, or citing a tool that is not installed |
| A mission ends on "hardware limit" only with a measured ceiling | `stop-check` ignores `ceiling_fraction` without an Nsight Compute or ceiling-benchmark report |
| A GPU run really ran on the GPU, and both runs had the same clocks | the guard records GPU utilization, temperature and the job's presence on the card; `verdict` voids a silent CPU fallback or a pair where one side was thermally throttled |
| Only agents that fit the machine are used | `perfctl roster --applicable`; `pre_agent` hook and `contract check` refuse the rest |
| Oscillation block, attempt limit per bottleneck | `perfctl contract check` |
| Seven stop rules (target met, speed of light, diminishing returns, budget, ideas exhausted, guard conflict, void loop) | `perfctl stop-check`; GPU-hours count every capture, also voided ones |
| No live change without Guardrails + human yes | `pre_bash` hook classifies live commands (Kubernetes, containers, cloud CLIs, services, `git push`); only a human-written approval unblocks them; Claude cannot write approvals |
| The harness cannot be edited while it is judging a mission | `pre_edit` and `pre_bash` hooks |
| Ledgers and verdicts cannot be edited by hand | `pre_edit` and `pre_bash` hooks |
| Study the hardware before anything runs; GPU vs CPU decided from it | `perfctl inventory` (CPU/ISA, NUMA, memory/swap/THP, PCI accelerators with bound driver and PCIe link, NVIDIA state, desktop session, storage, network, cgroups); `baseline set` and `preflight` refuse without a fresh one |
| A GPU that is present but unusable (e.g. on `nouveau`) stops the mission | `preflight` refuses until the driver works or a human runs `perfctl approve-fallback` |
| Every failure point checked before a run | `perfctl preflight`: declared device, peak memory vs safe budget, disk, ports, command |
| Heavy jobs cannot crash or freeze the machine | `perfctl capture` / `perfctl guard`: memory cap, RAM and cores reserved for the OS and desktop, a GPU memory budget that leaves the display its share, watchdog on memory, swap, pressure, GPU memory and GPU temperature, container limits for `docker run`, OOM priority on the job; `pre_bash` blocks unguarded model servers, training, profilers that launch the workload, and recipe scripts run directly |
| GPU recipes do not run on battery | `preflight` refuses; `perfctl doctor` reports battery and power-saver mode |
| sudo, drivers, kernel modules, packages, reboots stay with the human | `pre_bash` blocks them in every mode, mission or not |

## Install

**As a Claude Code plugin** (agents become `aiperf:<name>`):

```
/plugin marketplace add umairjavaid/ai-perf-harness
/plugin install aiperf@aiperf
```

**Manual install** into a project (or `--target user` for `~/.claude`):

```bash
git clone https://github.com/umairjavaid/ai-perf-harness
python3 ai-perf-harness/scripts/install.py --target project --project-dir /path/to/your/project
```

This copies agents, skills, commands and rules, puts the runtime in `.claude/aiperf/`, registers hooks in `.claude/settings.json`, and adds a `perfctl` shim in `~/.local/bin`. `--uninstall` removes hooks and runtime.

Requirements: Python 3.9+ on the machine where Claude Code runs. Profilers (Nsight Systems, Nsight Compute, DCGM, nccl-tests, engine benchmarks) are used if present; perfctl itself needs only the standard library.

## Hook profiles

Set `AIPERF_HOOK_PROFILE`:

- `minimal`: live-change gate and state-file guard only.
- `standard` (default): plus a note that points Claude to `/perf` when you ask for speed in plain words and no mission is open, the contract gate (no project change while a mission is open and its goal is unconfirmed, or without an open contract), hand-off validation, session status, and a Stop hook that will not end a turn while a contract waits for its verdict, and asks once to check `perfctl next` when Claude stops after you confirmed the goal and before any change was judged.
- `strict`: the same as `standard` today (the Stop hook used to be strict-only).

Every refusal is logged to `.perf/audit.jsonl`, without what looks like a password or key. A gate that crashes or cannot read a mission file refuses the call and says how to repair the file. Ledgers, verdicts, the baseline, approvals and the inventory are tamper-evident: `perfctl verify` compares them with what perfctl last wrote, and verdicts are refused after an outside change until a human runs `perfctl verify --accept --by NAME --reason "..."`. This is evidence, not a lock: run untrusted agents as another user or in a container for a hard boundary.

`AIPERF_HOOKS=off` disables all hooks. The live-change gate is active only in projects with a `.perf/` mission unless `AIPERF_LIVE_GATE=always`.

## Commands

| Command | Does |
| --- | --- |
| `/perf` | the front door: machine check, pick the path, run it |
| `/perf-mission` | the full loop with the whole team, for several GPUs or nodes |
| `/perf-team` | the small team on one machine, for a problem the light route did not solve |
| `/perf-status`, `/perf-report` | where things stand; the report from the ledger plus a plain summary |
| `/perf-deploy` | get a model serving for non-AI users, then tune |
| `/perf-incident`, `/perf-regression` | triage a failure; check for and bisect a slowdown |
| `/perf-estimate` | memory, compute, GPU count and cost estimates |
| `/perf-improve` | find a recurring failure in past missions and propose one tested change to the harness |
| `/perf-approve` | shows the human the pending live change and the approval command (Claude cannot approve) |

Single stages (inventory, baseline, profile, diagnose, plan, verify, one kernel) are described in the `perf-method-loop` skill; ask for them in words.

## perfctl at a glance

| Command | Does |
| --- | --- |
| `perfctl doctor [--python PY]` | one line per check with the fix: GPU and driver, free GPU memory, RAM budget, guard, session cap, hooks, profilers, disk, battery |
| `perfctl session -- claude` | start Claude Code inside one memory-capped scope |
| `perfctl init`, `confirm-slo` (human), `status`, `next` | mission state; `next` names the step, the effort tier, the route and extra agents to call |
| `perfctl inventory`, `preflight`, `recipe init --kind vllm\|sglang\|train\|script` | study the machine; check a recipe; write a recipe sized from the inventory |
| `perfctl capture`, `guard`, `baseline`, `confirm` | run under the guard; set and confirm the baseline. `parse.file` reads a tool's own result file (json, jsonl, csv, regex) |
| `perfctl capture-pair --contract C --recipe R` | alternate before and after runs by swapping the changed files |
| `perfctl snapshot list\|diff\|restore --iteration N` | the file copies behind the automatic undo |
| `perfctl snapshot reapply` | put back accepted changes that are no longer in the project |
| `perfctl measure` | the baseline if there is none, the before profile and its breakdown, in one command |
| `perfctl try [--judge]` | before and after runs in turn, the after profile, the mechanism metric and the verdict, in one command |
| `perfctl close` | end a finished mission: status, memory and report |
| `perfctl scenario [id]` | what to measure first for a symptom, how the result separates the causes, and the method for a problem that is not listed ([docs/SCENARIOS.md](docs/SCENARIOS.md)) |
| `perfctl checklist [--set id=met\|unmet\|na]` | quick wins for this machine and task |
| `perfctl roster --applicable` | the agents that fit this machine and task |
| `perfctl contract check`, `sweep`, `verdict [--before baseline --check-run F]`, `stop-check` | the experiment: one change, an optional one-parameter sweep, the verdict, the stop rules |
| `perfctl regress --recipe F` | baseline recipe against the stored baseline; exit 3 on a regression (CI-friendly) |
| `perfctl report`, `metrics`, `memory`, `failures` | the report, the harness scorecard, experience across missions |
| `perfctl approve [--last]`, `approve-fallback`, `sandbox`, `pause`, `resume` | human only |

## What the hooks cannot stop

Hooks recognise commands; they cannot see inside every program. Known gaps, kept as labelled cases in `evals/cases/gate.json` so they cannot be forgotten:

- A script with a new name that loads a model (`python my_tool.py`) when it is not a recipe's command. The classifier knows model servers, training launchers, profilers and recipe scripts, not arbitrary code.
- A heavy job started by a program the agent wrote and then ran, or hidden behind `make`, `bash -c "$(cat file)"` or a notebook kernel that is already running.
- A write or a live change made by a program: `python fix.py` or `./deploy.sh` may edit files or call an API, and the hook sees only the file name. The gate reads redirects, common writing tools, git commands that change the working tree, downloads, archives and inline Python, not every possible program.
- A performance request in unusual words or another language than English: the note that points Claude to `/perf` reads a word list. Type `/perf` to be sure. The note is advice; Claude can still ignore it.
- Anything you type yourself with `!`: hooks apply to Claude's tool calls, not to your shell.

What still protects the machine in those cases: start the session with `perfctl session -- claude`, so everything Claude launches shares one memory cap; keep Claude Code's permission prompts on for Bash; and read `perfctl doctor` before a heavy session. Hooks are a seat belt for an honest agent, not a sandbox for a hostile one.

## Harness scorecard

`perfctl metrics` (or `perfctl --json metrics`) reports accept rate, diagnosis hit rate, prediction bias per agent, recovery after a reject, GPU-hours per accepted change, and false accepts. A false accept is only visible if someone reports it, so when an accepted change turns out bad, run `perfctl regressed --iteration N --note "..."`.

## Memory across missions

`perfctl memory promote` stores a mission's judged results, and `perfctl memory search` finds them in later missions. Only results with a verdict are stored. The store is `~/.aiperf/experience.jsonl`; **set `AIPERF_MEMORY_DIR` per client** so one client's systems never show up in another's mission.

## Mission state

Everything lives in `.perf/` in the project being optimized: `mission.json`, `status.jsonl`, `workload.json`, `checklist.json`, `baseline.json`, `recipes/`, `runs/`, `breakdowns/`, `work-orders/`, `proposals/`, `contracts/`, `sweeps/`, `verdicts/`, `approval-requests/`, `approvals/` (human-only switches and approvals), `snapshots/` and `outputs/` (file copies and results, git-ignored), `ledger.jsonl`, `tried.jsonl`, `voids.jsonl`, `reports/`. See `rules/aiperf/handoffs.md` and `schemas/`.

## Try it without a GPU

```bash
python3 examples/demo_mission.py
```

Runs a three-iteration mission with synthetic numbers: an accepted NCCL fix, a rejected data loader change (and the blocked retry), an accepted GPU-decode fix, and the target-met stop.

## Is a change to the harness an improvement?

```bash
python3 evals/run.py                    # score the engine, fail on any regression
python3 evals/run.py --write-baseline   # ratchet after a fix; refused if anything got worse
```

`evals/cases/` holds labelled cases for the four decisions the engine makes: verdicts, contract checks, the live and heavy-job gates and stop rules. The number to watch is **false permits**: bad changes accepted, unapproved commands allowed, missions ended early. Known gaps are listed in `evals/baseline.json`. When a mission shows the engine judging wrongly, add the case first, then fix it. These evals test the engine, not the agents' reasoning.

## Changing the team

Edit `spec/roster.json` (role prompt, skills, tools with O/S/L tags and a real `cmd` or `file`, `applies_when`, success metric), run `python3 scripts/build_agents.py`, and commit both. CI fails if the generated files drift.

## Design differences from ECC

- One domain, so one roster file generates every agent instead of hand-maintained agent files.
- Scorekeeping is code (`perfctl`), so verdicts and stop rules are deterministic and testable.
- Hooks enforce the method loop and the live-change gate rather than code-style checks.
- Agents do not start other agents: division leads work in two calls (route, then merge), the main session runs the specialists, and every cross-cutting agent has a named step that calls it.

## Running a mission unattended

To let a mission run on its own (for example overnight on a workstation), start Claude Code headless in an isolated session, from the mission directory. This is **experimental**: it is tested on Linux without a GPU, and not yet with a whole mission. Use a machine you can afford to lose, without production credentials, and read [SECURITY.md](SECURITY.md) first.

```bash
perfctl isolation check                # tries each escape; says what is missing or what to install
perfctl session --isolated --memory-gb 6 -- claude -p "/perf <goal>" --plugin-dir /path/to/ai-perf-harness \
    --permission-mode auto --max-turns 400 --output-format stream-json > logs/mission.jsonl
```

- Only the project is writable, the home folder is hidden and only the model's hosts are reachable. Open more by name: `--allow-host pypi.org`, `--allow-read ~/.cache/huggingface`, `--pass-env HF_TOKEN`, `--gpu 0`.
- `--permission-mode auto` is needed: in `acceptEdits` every `perfctl` call waits for an approval nobody gives.
- If you start it from a clean environment (`env -i ...`), keep `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS`, or `perfctl session` cannot create its memory-capped scope.
- Confirm the SLO yourself first (`perfctl confirm-slo --by <you>`): an unattended session cannot do it for you.
- Every GPU job still runs only under the guard, and the stop rules end the run.

## Project status

Pre-release, and not yet shown to beat Claude Code without it: that comparison comes before the first release. The engine is covered by unit tests and labelled cases, and has been used on CPU workloads and one laptop GPU. Datacenter GPUs, multi-GPU jobs, TPUs, AMD GPUs and edge devices are implemented but not validated on real hardware. [VALIDATION.md](docs/VALIDATION.md) says exactly what has been shown.

## License and contributing

MIT, see [LICENSE](LICENSE). Every agent, skill, profiler, check and safety feature is in this repo and stays free. A paid product for teams with many workloads may come later in a separate repo; nothing here depends on it ([boundaries](docs/OPEN_SOURCE_BOUNDARIES.md)). See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and [CHANGELOG.md](CHANGELOG.md).

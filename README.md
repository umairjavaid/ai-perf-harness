# aiperf: an agent harness for AI systems performance engineering

aiperf turns Claude Code into an AI performance engineering team. It is built in the style of [ECC](https://github.com/affaan-m/ecc) (agents, skills, commands, hooks, rules), but for one job: making AI training and inference faster, cheaper and more efficient, with proof.

The team is the 66-agent design from the project's [agent specifications](https://claude.ai/artifact/MUuiE7dF3RnrLyTDdPsbMv) and [design doc](https://claude.ai/artifact/Sjpx4595NiCas3gbktCoTg), based on *AI Systems Performance Engineering* (Fregly). The method is a strict before/after loop. Agents do the reasoning. A small deterministic tool, `perfctl`, keeps score, and hooks make the rules impossible to skip.

## What's inside

| Part | Count | Where |
| --- | --- | --- |
| Agents (6 levels, 7 stack divisions) | 66 + 7 division leads | `agents/`, generated from `spec/roster.json` |
| Skills (method loop + domain playbooks) | 32 | `skills/` |
| Slash commands | 17 | `commands/` |
| Hooks | 5 scripts on 4 events | `hooks/hooks.json`, `scripts/hooks/` |
| Rules (always-follow) | 6 | `rules/aiperf/` |
| State engine | `perfctl` | `scripts/perfctl.py`, `scripts/aiperf/` |
| Hand-off schemas | 6 | `schemas/` |
| Tests | unit tests + labelled engine evals | `tests/`, `evals/` |
| Self-improvement benchmark | 63 diagnose cases, 6 simulator tasks, 12 workloads, 14 cloud specs | `bench/` |

## How a mission runs

```
/perf-mission "cut Llama-8B training step time by 25% on our 16 H100s"

perfctl inventory (hardware first) -> intake -> confirmed SLO -> preflight -> baseline (in the resource guard)
   +--> profile -> pick top Amdahl ceiling -> diagnose (regime + confirmed cause)
   |    -> division lead routes -> specialists propose -> lead merges (max 3)
   |    -> planner writes the experiment contract (one change, predictions, guards, rollback)
   |    -> before run -> change in sandbox -> after run (identical recipe)
   |    -> perfctl verdict (accept / suspicious / reject; baseline ratchets on accept)
   |    -> recorder documents the setting -> perfctl stop-check
   +---- loop until a stop rule fires -> explainer reports at the user's level
```

## What is enforced, not just suggested

| Rule from the design | Enforced by |
| --- | --- |
| No change without a confirmed SLO and an open contract | `pre_edit` hook blocks edits in an active mission; `post_write` refuses an active mission without user confirmation |
| Contract has every field: regime, one change, outcome + mechanism prediction, guards, recipe, rollback | `post_write` hook runs `perfctl contract check` on every contract write |
| Before and after use the identical recipe | `perfctl verdict` voids runs whose recipe hash differs |
| Verdict logic (accept, suspicious then rerun, reject on mechanism-only, neither, or any broken guard) | `scripts/aiperf/verdict.py`, unit-tested |
| An unmeasured guard counts as broken | `verdict.py` |
| Every guard the user confirmed is in the contract, no looser | `perfctl contract check` and `verdict` |
| The bar is fixed before the result is known; captured timings are not edited | `perfctl capture` log, checked by `verdict` |
| A before run that drifted from the baseline proves nothing | `verdict.py` |
| Baseline only improves (ratchet); noisy baselines refused | `perfctl baseline` and `verdict` |
| Rejected changes never retried in the same context | tried-change ledger, keyed by change key + inventory context hash |
| Oscillation block, attempt limit per bottleneck | `perfctl contract check` |
| Six stop rules | `perfctl stop-check` |
| No live change without Guardrails + human yes | `pre_bash` hook classifies live commands; only a human-written approval unblocks them; Claude cannot write approvals |
| The harness cannot be edited while it is judging a mission | `pre_edit` hook |
| Ledgers and verdicts cannot be edited by hand | `pre_edit` and `pre_bash` hooks |
| Study the hardware before anything runs; GPU vs CPU decided from it | `perfctl inventory` (CPU/ISA, NUMA, memory/swap/THP, PCI accelerators with bound driver and PCIe link, NVIDIA state, desktop session, storage, network, cgroups); `baseline set` and `preflight` refuse without a fresh one |
| A GPU that is present but unusable (e.g. on `nouveau`) stops the mission | `preflight` refuses until the driver works or a human runs `perfctl approve-fallback` |
| Every failure point checked before a run | `perfctl preflight`: declared device, peak memory vs safe budget, disk, ports, command |
| Heavy jobs cannot crash or freeze the machine | `perfctl capture` / `perfctl guard`: memory cap, RAM and cores reserved for the OS and desktop, watchdog on memory, swap and pressure, OOM priority on the job; `pre_bash` blocks unguarded model servers and training |
| sudo, drivers, kernel modules, packages, reboots stay with the human | `pre_bash` blocks them in every mode, mission or not |

## Install

**As a Claude Code plugin** (agents become `aiperf:<name>`):

```
/plugin marketplace add umairjavaid/ai-perf-harness
/plugin install aiperf@aiperf
```

The repo is private, so your GitHub credentials must be able to read it.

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
- `standard` (default): plus the contract gate, hand-off validation and session status.
- `strict`: plus a Stop hook that will not end a turn while a contract waits for its verdict.

`AIPERF_HOOKS=off` disables all hooks. The live-change gate is active only in projects with a `.perf/` mission unless `AIPERF_LIVE_GATE=always`.

## Commands

| Command | Does |
| --- | --- |
| `/perf-mission` | the whole loop, orchestrated by the main session |
| `/perf-intake`, `/perf-inventory`, `/perf-baseline`, `/perf-profile`, `/perf-diagnose`, `/perf-plan`, `/perf-verify` | one stage each |
| `/perf-status`, `/perf-report` | where things stand; explain results |
| `/perf-deploy` | get a model serving for non-AI users, then tune |
| `/perf-kernel` | roofline and regime for one hot kernel, routed to the right specialist |
| `/perf-incident`, `/perf-regression` | triage a failure; bisect a slowdown |
| `/perf-estimate` | memory, compute, GPU count and cost estimates |
| `/perf-improve` | find a recurring failure in past missions and propose one tested change to the harness |
| `/perf-approve` | shows the human the exact approval command (Claude cannot approve) |

## Harness scorecard

`perfctl metrics` (or `perfctl --json metrics`) reports accept rate, diagnosis hit rate, prediction bias per agent, recovery after a reject, GPU-hours per accepted change, and false accepts. A false accept is only visible if someone reports it, so when an accepted change turns out bad, run `perfctl regressed --iteration N --note "..."`.

## Memory across missions

`perfctl memory promote` stores a mission's judged results, and `perfctl memory search` finds them in later missions. Only results with a verdict are stored. The store is `~/.aiperf/experience.jsonl`; **set `AIPERF_MEMORY_DIR` per client** so one client's systems never show up in another's mission.

## Mission state

Everything lives in `.perf/` in the project being optimized: `mission.json`, `inventory.json`, `baseline.json`, `runs/`, `breakdowns/`, `work-orders/`, `proposals/`, `contracts/`, `verdicts/`, `approvals/`, `ledger.jsonl`, `tried.jsonl`, `reports/`. See `rules/aiperf/handoffs.md` and `schemas/`.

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

`evals/cases/` holds labelled cases for the four decisions the engine makes: verdicts, contract checks, the live gate and stop rules. The number to watch is **false permits**: bad changes accepted, unapproved commands allowed, missions ended early. Known gaps are listed in `evals/baseline.json`. When a mission shows the engine judging wrongly, add the case first, then fix it. These evals test the engine, not the agents' reasoning.

## Changing the team

Edit `spec/roster.json` (role prompt, skills, tools with O/S/L tags, success metric), run `python3 scripts/build_agents.py`, and commit both. CI fails if the generated files drift.

## Design differences from ECC

- One domain, so one roster file generates every agent instead of hand-maintained agent files.
- Scorekeeping is code (`perfctl`), so verdicts and stop rules are deterministic and testable.
- Hooks enforce the method loop and the live-change gate rather than code-style checks.
- Subagents cannot start subagents in Claude Code, so division leads work in two calls (route, then merge) and the main session runs the specialists.

---
name: perf-method-loop
description: The seven-stage before/after loop every AI performance mission runs (inventory, baseline, profile, diagnose, plan, verify, record). Use when starting or resuming any optimization of training or inference speed, cost or efficiency.
disable-model-invocation: true
---

# The performance method loop

Every mission runs the same loop. One iteration fixes exactly one bottleneck, the largest one still open, and every iteration is a controlled experiment with a written contract.

## When to use

- Any request to make training or inference faster, cheaper or more efficient.
- Resuming a mission (`.perf/` exists). Run `perfctl status` first.

## The stages

| # | Stage | Agent | Writes | perfctl |
| --- | --- | --- | --- | --- |
| 0 | Intake and SLO | intake (one call); the user confirms | `.perf/mission.json` | `perfctl init`, `perfctl confirm-slo` (human only) |
| 1 | Inventory | context-inventory | `.perf/workload.json` | |
| 2 | Baseline | baseline-benchmark | `.perf/recipes/main.json`, `.perf/runs/base.json` | `perfctl capture`, `perfctl baseline set --run` |
| 2b | Hygiene pass | pytorch-hygiene or engine-tuning | `.perf/checklist.json` | `perfctl checklist` |
| 3 | Profile | profiling-triage | `.perf/breakdowns/NNN.json` (every share with `source_tool` and `evidence_file`) | `perfctl rank` |
| 4 | Diagnose | code-intelligence (medium and high effort), then diagnosis | `.perf/work-orders/NNN.json` | |
| 5 | Propose | division lead + specialists, or the specialists directly where the division has no lead; research-scout when fixes keep being rejected | `.perf/proposals/NNN-*.json` | `perfctl roster --applicable` |
| 6 | Plan | optimization-planner; autotuning-loop for a one-parameter sweep | `.perf/contracts/NNN.json` | `perfctl contract check`, `perfctl sweep` |
| 7 | Before, change, after | baseline-benchmark, owning specialist, profiling-triage | `.perf/runs/NNN-before.json`, `NNN-after.json` | `perfctl capture` |
| 8 | Verify | verification | verdict | `perfctl verdict` |
| 9 | Record | recorder | comments beside settings, last-known-good | |
| 10 | Stop check | chief-performance-engineer | | `perfctl stop-check` |

After an accept, go back to stage 3: fixing one bottleneck exposes the next. After a reject, the change is rolled back and the baseline stays.

## Rules that never bend

1. No baseline, no change. No contract, no change. The `pre_edit` hook blocks edits in an active mission until a contract is open.
2. The before and after runs share one recipe hash, or the verdict is void.
3. The verdict comes from `perfctl verdict`, not from an agent's opinion.
4. Run `perfctl stop-check` after every verdict and obey it.
5. Live changes need a human approval file (`perfctl approve`, run by the human).
6. Hybrid search, when the `parallel_search` flag is on: several candidates per round only on cheap, isolated layers (kernels, compiler flags, serving settings, framework options), one change per contract everywhere else. Timing never shares a device, and the final verdict always comes from the whole workload.

## Iteration file naming

Use a three-digit iteration number everywhere: `contracts/003.json`, `runs/003-before.json`, `runs/003-after.json`, `breakdowns/003.json`, `work-orders/003.json`, `proposals/003-collectives-network.json`. Get the number with `perfctl contract next`.

## Dispatching agents

Agents do not start other agents. The main session plays the Chief Performance Engineer: it calls each Level 2 agent in turn, calls the division lead twice (route, then merge) and runs the specialists the lead names, in parallel when they are independent. Divisions with one or two specialists have no lead; `perfctl next` returns `route` with the specialists to call directly. An agent that needs another agent's help writes the question under `needs` in its hand-off, and the main session routes it.

## Where the cross-cutting agents come in

No agent runs in the background and none can be called by another agent, so each one has a named moment:

| Agent | Called when | By |
| --- | --- | --- |
| `code-intelligence` | Diagnose step at medium or high effort: map the top breakdown items to source lines, config keys or flags | `also_call` in `perfctl next` |
| `autotuning-loop` | The planner's best change is one setting with up to six plausible values | the contract's `change.sweep`, `perfctl sweep` |
| `research-scout` | Fixes on a bottleneck keep being rejected, every bottleneck is parked, or before an upgrade | `also_call` in `perfctl next` |
| `guardrails-governance` | Gate step, before a live, accuracy-affecting or irreversible change | the loop |
| `correctness-numerics` | After the after run of any precision, quantization, compile or kernel change | the loop |
| `regression-sentinel` | `/perf-regression`, CI, or after an upgrade | `perfctl regress` |
| `incident-troubleshooter` | `/perf-incident` | the user |

## Quick mode

One GPU (or none) and one node start in light mode, where one agent works freely and `perfctl check` decides (`/perf`). Quick mode is the small team for a problem that route did not solve (`/perf-team`, `perfctl mode quick`): `diagnosis` profiles, confirms the cause and proposes in one call (effort tier `solo`), then the planner and verification run as separate agents. The hygiene pass comes first. After a reject on a bottleneck, the normal tiers apply to it.

## Running one stage alone

- **Inventory**: `perfctl inventory`, then `context-inventory` writes `.perf/workload.json`. If it exits 4, show each `block` finding with its fix and stop. After an upgrade or reboot, say which context facts changed: real changes let rejected ideas be tried again.
- **Baseline**: `baseline-benchmark` starts from `perfctl recipe init --kind ...`, runs `perfctl preflight`, captures at least 5 trials and runs `perfctl baseline set --run`. If refused for noise, reduce the noise and repeat. `--rebaseline --reason` only when the environment changed.
- **Profile**: `profiling-triage` starts with counters and a timeline and zooms only where the level above points. Under 90% attributed, it says what is unexplained.
- **Diagnose**: `diagnosis` runs the cheapest discriminating experiment and never hands on an unconfirmed guess.
- **Plan**: show the user the contract in five lines: change, hypothesis, predicted gain, guards, rollback.
- **Verify**: on `suspicious`, capture the after run once more and judge it with `--rerun` (perfctl refuses an after run it already judged or one captured before that verdict); on `reject`, perfctl puts the project's files back; undo anything else with the contract's rollback step and confirm.
- **One kernel**: confirm from the breakdown that the kernel matters (under 5% of step time, stop). `kernel-analyst` places it on the roofline and names the regime; `kernel-optimizer` fixes it in that regime; `kernel-author` writes a new kernel only when libraries and the compiler cannot reach the target, and proves it with Compute Sanitizer first.

## Workload coverage and interactions

Confirm quality and service constraints for representative load regimes.
Use separate named guards for each scenario, including tail latency and errors
where appropriate. Check convergence over a suitable training horizon.
For changes that depend on one another, describe one coherent bundle and its
rollback in the contract. Use `perfctl interaction` to examine matched
baseline/A/B/A+B blocks, then validate the chosen bundle with a fresh
before/after experiment. See `docs/MEASUREMENT_METHOD.md` in the repository
for limitations and the agent-team comparison protocol.

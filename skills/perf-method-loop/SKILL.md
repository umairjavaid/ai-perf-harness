---
name: perf-method-loop
description: The seven-stage before/after loop every AI performance mission runs (inventory, baseline, profile, diagnose, plan, verify, record). Use when starting or resuming any optimization of training or inference speed, cost or efficiency.
---

# The performance method loop

Every mission runs the same loop. One iteration fixes exactly one bottleneck, the one with the best Amdahl ceiling for its effort, and every iteration is a controlled experiment with a written contract.

## When to use

- Any request to make training or inference faster, cheaper or more efficient.
- Resuming a mission (`.perf/` exists). Run `perfctl status` first.

## The stages

| # | Stage | Agent | Writes | perfctl |
| --- | --- | --- | --- | --- |
| 0 | Intake and SLO | concierge, requirements-slo | `.perf/mission.json` (confirmed) | `perfctl init` |
| 1 | Inventory | context-inventory | `.perf/inventory.json` | |
| 2 | Baseline | baseline-benchmark | `.perf/recipes/main.json`, `.perf/runs/base.json` | `perfctl capture`, `perfctl baseline set --run` |
| 3 | Profile | profiling-triage | `.perf/breakdowns/NNN.json` | `perfctl rank` |
| 4 | Diagnose | diagnosis | `.perf/work-orders/NNN.json` | |
| 5 | Propose | division lead + specialists | `.perf/proposals/NNN-*.json` | |
| 6 | Plan | optimization-planner | `.perf/contracts/NNN.json` | `perfctl contract check` |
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

## Iteration file naming

Use a three-digit iteration number everywhere: `contracts/003.json`, `runs/003-before.json`, `runs/003-after.json`, `breakdowns/003.json`, `work-orders/003.json`, `proposals/003-collectives.json`. Get the number with `perfctl contract next`.

## Dispatching agents

Subagents cannot start subagents. The main session plays the Chief Performance Engineer: it calls each Level 2 agent in turn, calls the division lead twice (route, then merge) and runs the specialists the lead names, in parallel when they are independent.

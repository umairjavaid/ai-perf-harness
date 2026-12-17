---
name: experiment-contract
description: How to write and check the experiment contract that fixes hypothesis, one change, outcome and mechanism predictions, guards, recipe and rollback before anything runs. Use when planning a fix or judging one.
---

# The experiment contract

The Optimization Planner writes the contract before anything is touched. Verification judges against it, so the judge never sets its own bar after seeing the result.

## Fields

| Field | What it fixes in advance | Example |
| --- | --- | --- |
| `bottleneck` | name, regime, share of total time | `{"name": "allreduce", "regime": "communication_bound", "share": 0.38}` |
| `hypothesis` | cause and mechanism | Traffic crosses nodes on the slow path |
| `change` | one change (or two coupled), with a stable `key` | `{"key": "nccl.NCCL_IB_HCA=mlx5_0,mlx5_1", "summary": "...", "parts": [...], "coupled_reason": "..."}` |
| `outcome_metric` | the number the user cares about | `{"name": "step_time_ms", "direction": "lower"}` |
| `mechanism_metric` | the profiler number that proves why | `{"name": "busbw_gbs", "direction": "increase", "predicted_after": 90}` |
| `predicted_effect` | size of the outcome move | `{"outcome_gain_pct_low": 15, "outcome_gain_pct_high": 25}` |
| `guards` | what must not get worse | `[{"name": "peak_mem_gb", "kind": "max", "limit": 75}, {"name": "final_loss", "kind": "max_increase_pct", "limit": 1.0}]` |
| `recipe` | identical before and after | `{"hash": "<perfctl recipe-hash>", "trials": 5, "warmup": 3, ...}` |
| `acceptance_bar` | minimum real gain | `{"noise_multiple": 2}` |
| `rollback` | how to undo | Restore last-known-good env file |
| `owner_agent` | who applies the change | `collectives-network` |
| `reverts` (in `change`) | keys of earlier changes this undoes | triggers the oscillation block |

Guard kinds: `max` and `min` are absolute limits on the after value; `max_increase`, `max_decrease` limit the change from the before run in the metric's units; `max_increase_pct`, `max_decrease_pct` limit it as a percentage of the before value. Prefer relative guards for quality metrics (loss, accuracy) so the limit means the same thing at any scale.

The full schema is in `schemas/contract.schema.json`. Regimes: `io_bound`, `communication_bound`, `host_or_launch_bound`, `load_imbalance`, `underutilized`, `latency_bound`, `memory_bound`, `compute_bound`, `slo_bound`.

## A sweep inside a contract (optional)

When the change is one setting with several plausible values (worker count, batch size, `--max-num-seqs`, a compile mode), do not argue about the value: declare

```json
"change": {"key": "dataloader.num_workers", "summary": "raise DataLoader workers", "sweep": {"param": "dataloader.num_workers", "env": "NUM_WORKERS", "values": [2, 4, 8, 12]}}
```

The recipe's command must read the value from the named environment variable. `autotuning-loop` runs `perfctl sweep --contract ... --recipe ...`: two trials per value under the guard, the best value named in `.perf/sweeps/NNN.json`. Then set that value as the contract's one change and run the normal before and after. One parameter, at most six values; the contract check refuses a second parameter. A sweep picks a value, it does not prove a gain.

## Calibrating the prediction

Run `perfctl metrics` before predicting. If the bias for the proposing agent is clearly negative (gains keep landing below the promise), lower the range by about that much and say so in the hypothesis. With fewer than about ten judged iterations, treat the bias as a hint.

## Writing the change key

The key is how the tried-change ledger recognizes a retry, so normalize it: `<layer>.<setting>=<value>`, lowercase layer, sorted multi-values. Examples: `pytorch.compile.mode=max-autotune`, `vllm.max_num_seqs=256`, `host.numa_bind=gpu-local`, `kernel.attn.tile=128x64`.

## Recipe hash

Write the recipe (command, inputs, shapes, warm-up, trials, nodes, clocks, env) to `.perf/recipes/<name>.json` and run `perfctl recipe-hash .perf/recipes/<name>.json`. Put the hash in the contract and in every run capture.

## Checks that run automatically

`owner_agent` must be an agent in the roster that applies to this machine and task (`perfctl roster --applicable`).


When the contract is written, the `post_write` hook runs `perfctl contract check`, which refuses:

- a guard from `mission.json` that is missing or looser than the user confirmed;
- missing fields, an unnamed regime, more than two change parts, a missing mechanism prediction or guard;
- a change key rejected before in the same context (tried-change ledger);
- a change that reverts an accepted one without a context change (oscillation block);
- a bottleneck that has used its attempt limit (default 3 rejects).

Contracts cannot be edited once a verdict exists, and their change, predictions, guards and bar are fixed as soon as `NNN-after.json` is captured.

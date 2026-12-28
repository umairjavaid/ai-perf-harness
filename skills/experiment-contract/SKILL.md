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
| `files` (in `change`) | the project files, folders or patterns the change edits. A reject and `capture-pair` move only these, so nobody else's edits are touched | `["train.py", "configs/"]` |
| `outcome_metric` | the number the user cares about | `{"name": "step_time_ms", "direction": "lower"}` |
| `mechanism_metric` | the profiler number that proves why | `{"name": "busbw_gbs", "direction": "increase", "predicted_after": 90}`. When the recipe does not print it, add `"source": "profile"` and predict the bottleneck's share of samples (0 to 1) |
| `predicted_effect` | size of the outcome move | `{"outcome_gain_pct_low": 15, "outcome_gain_pct_high": 25}` |
| `guards` | what must not get worse | `[{"name": "peak_mem_gb", "kind": "max", "limit": 75}, {"name": "final_loss", "kind": "max_increase_pct", "limit": 1.0}]` |
| `recipe` | identical before and after | `{"hash": "<perfctl recipe-hash>", "trials": 5, "warmup": 3, ...}` |
| `acceptance_bar` | minimum real gain | `{"noise_multiple": 2}` |
| `rollback` | how to undo | Restore last-known-good env file |
| `owner_agent` | who applies the change | `collectives-network` |
| `reverts` (in `change`) | keys of earlier changes this undoes | triggers the oscillation block |

Guard kinds: `max` and `min` are absolute limits on the after value; `max_increase`, `max_decrease` limit the change from the before run in the metric's units; `max_increase_pct`, `max_decrease_pct` limit it as a percentage of the before value. Prefer relative guards for quality metrics (loss, accuracy) so the limit means the same thing at any scale.

The full schema is in `${CLAUDE_PLUGIN_ROOT}/schemas/contract.schema.json`. Regimes: `io_bound`, `communication_bound`, `host_or_launch_bound`, `load_imbalance`, `underutilized`, `latency_bound`, `memory_bound`, `compute_bound`, `slo_bound`.

## A sweep inside a contract (optional)

When the change is one setting with several plausible values (worker count, batch size, `--max-num-seqs`, a compile mode), do not argue about the value: declare

```json
"change": {"key": "dataloader.num_workers", "summary": "raise DataLoader workers", "sweep": {"param": "dataloader.num_workers", "env": "NUM_WORKERS", "values": [2, 4, 8, 12]}}
```

The recipe's command must read the value from the named environment variable. `autotuning-loop` runs `perfctl sweep --contract ... --recipe ...`: two trials per value under the guard, the best value named in `.perf/sweeps/NNN.json`. Then set that value as the contract's one change and run the normal before and after. One parameter, at most six values; the contract check refuses a second parameter. A sweep picks a value, it does not prove a gain.

## A candidate search inside a contract (flag `parallel_search`, cheap layers only)

Where a trial is cheap, isolated and quick to measure, several candidates can be tried in one round instead of one per contract:

| Layer (`change.search.layer`) | Why parallel is fair |
| --- | --- |
| `kernel` | a variant is checked and timed alone in seconds |
| `compiler_flags` | a compile option changes one build |
| `serving_config` | batch size, KV cache, scheduler limits: one server process per candidate |
| `framework_options` | allocator, cuDNN benchmark, thread settings, read at start-up |
| `policy_code` | a batching, routing or scheduling policy scored offline on a recorded trace (the recipe sets `search.offline_replay: true`), never on live traffic |

Host and OS, driver and runtime, containers, Kubernetes, multi-node, network, storage and data pipelines stay one change per contract: trials there are expensive, leave state behind, or share hardware, and the contract check refuses a search on them.

```json
"change": {"key": "triton.matvec.variant", "summary": "pick the matvec variant", "layer": "kernel",
           "search": {"layer": "kernel", "beam": 3, "candidates": [{"id": "bk128", "env": {"VARIANT": "bk128"}}, {"id": "split4", "env": {"VARIANT": "split4"}}]}}
```

The recipe reads the candidate from its environment and, for kernel and compiler searches, declares `search.check` (exits 0 only when the candidate matches the reference) and optionally `search.fingerprint` (prints a hash of the compiled artifact, so two candidates that compile to the same binary are timed once). `perfctl search --contract ...` fingerprints and checks candidates in parallel (on a GPU, one device each with `--devices 0,1,...`), times them one at a time on the first device, confirms the best few in interleaved order, and keeps a beam for the next round (`--add next.json`, at most 16 candidates a round and 48 a contract). When a build writes files into the project, set `search.separate_copies: true`: each candidate is then built and checked in its own copy, so that builds side by side do not overwrite each other. The commands must use relative paths, and a debug build needs `-ffile-prefix-map=$PWD=.`, or equal builds look different (no shell runs these commands, so put that one into a script, or `sh -c '...'`). A search picks; the winner becomes one contract's change and goes through the normal before and after on the whole workload.

## Optional fields used by flagged checks

- `change.layer`: `kernel` marks a kernel change (as does a kernel owner agent).
- `correctness.shapes` (flag `shape_coverage`): the shapes checked against the reference, at least three, one tagged `max` (the largest size the deployment allows) and one tagged `irregular` (not a multiple of the tile).
- `bottleneck.ncu_csv` and `bottleneck.kernel` (flag `ncu_label`): an Nsight Compute CSV export; `perfctl ncu-label` names the regime from its counters and the contract's regime must match.
- A `dist_kl_ub`, `dist_kl_mean` or `dist_top1_agree` guard (flag `distribution_guard`): required for kernel, compiler, quantization and serving changes in an inference mission; measured with `perfctl distmatch`.
- `change.revisit_reason` (flag `dead_ends`): why a change rejected in an earlier mission deserves another try now.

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

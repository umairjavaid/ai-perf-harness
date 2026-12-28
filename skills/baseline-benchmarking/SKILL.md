---
name: baseline-benchmarking
description: Designing benchmarks that produce trustworthy numbers. Use before any change and for every before/after run.
---

# Baseline and benchmarking

A baseline is only useful if its noise is small enough to see the change you are about to make. The harness refuses a baseline noisier than `max_noise_pct` (default 3%).

## Recipe checklist

- Fixed inputs: dataset slice or synthetic tensors with fixed seeds; fixed shapes, batch size, sequence lengths.
- Warm-up: at least 3 iterations, more with `torch.compile` (compile time is not step time), cuDNN autotune or CUDA Graph capture.
- Timing: CUDA events or `torch.cuda.synchronize()` around the timed region; never host wall-clock on async GPU work. Host wall-clock is correct for synchronous CPU work. Time N steps, not one.
- CPU workloads: fix thread counts (`OMP_NUM_THREADS`, `torch.set_num_threads`) and keep them identical before and after; shared VMs are noisy, so use longer trials and more warm-up.
- Trials: at least 5; report the median and the robust noise from `perfctl stats`.
- Pinned environment: same nodes, same GPUs, clocks recorded (`nvidia-smi -q -d CLOCK`), persistence mode on, no other tenants.
- Scaling: 1 GPU, then 1 node, then N nodes. Scaling efficiency = throughput(N) / (N x throughput(1)).

## Serving load tests

- Arrival pattern: Poisson at a fixed rate, or a recorded trace. Never only closed-loop max throughput.
- Prompt and output length mix from production logs, or a stated synthetic distribution.
- Report TTFT, TPOT (inter-token latency), p50/p95/p99 end-to-end, throughput, and goodput (requests per second that meet the SLO) for a language model. A fixed-output model (classifier, detector, embedding, ranker) has no tokens: report p50/p95/p99 request latency, requests or items per second and the error rate at the batch size clients send (`perfctl recipe init --kind triton|torchserve|onnxruntime`; `examples/serving/bench_http.py` drives any HTTP JSON endpoint).
- Tools (all outside the book, which describes the method but names no load generator): the engine's benchmark script (`vllm bench serve`, SGLang `bench_serving`), or a load generator such as `genai-perf`. Read their result file with `parse.file` instead of writing a wrapper.

## Recipes and `perfctl capture` (preferred)

Start with `perfctl recipe init --kind vllm|sglang|triton|torchserve|onnxruntime|train|script [--model M]`: it writes `.perf/recipes/main.json` with `device`, `limits.memory_gb` and `limits.vram_gb` taken from the inventory, so nobody guesses them. Then edit `command` and `parse`. Write the recipe once and let perfctl run it for every baseline, before and after run. That is what makes "identical recipe" true in practice.

```json
{
  "device": "gpu",
  "limits": {"memory_gb": 12, "vram_gb": 20},
  "timeout_s": 1800,
  "command": ["python3", "train_bench.py", "--trials", "7", "--steps", "40", "--warmup", "10"],
  "cwd": "../..",
  "env": {"OMP_NUM_THREADS": "4"},
  "outcome_metric": "step_time_ms", "unit": "ms",
  "gpus": 8,
  "parse": {"outcome": "step_time_ms", "guards": {"final_loss": "final_loss"}, "mechanism": {"gpu_idle_ms": "idle_ms"}, "aggregate": "median"}
}
```

`device` comes from the inventory's accelerator status and `limits.memory_gb` is the expected peak host RAM of the whole job and `limits.vram_gb` the expected peak GPU memory, required when `device` is `gpu` (see `safe-execution`); add `ports` and `limits.disk_gb` for servers and downloads. `perfctl capture` runs `perfctl preflight` first and refuses on any failure, then runs the command inside the resource guard. The command must print one JSON line per trial; `parse` names the keys (dotted paths allowed). `cwd` is relative to the recipe file. `gpus` turns wall time into GPU-hours for the budget rule.

```bash
perfctl capture --recipe .perf/recipes/main.json --out .perf/runs/base.json
perfctl capture --recipe .perf/recipes/main.json --out .perf/runs/003-before.json
```

If the workload writes its own result file, name it in `parse.file` with `parse.format` `json` (an object or a list of objects), `jsonl`, `csv` (header row) or `regex` (`parse.pattern` with named groups, one row per match); the keys in `parse` are then looked up in those rows. Only if neither fits, write a thin wrapper script that prints JSON lines.

### Is the answer still right?

Speed says nothing about correctness. When the program writes a result (predictions, token ids, a loss curve, a checksum), name it in the recipe:

```json
"outputs": {"file": "out/preds.jsonl", "compare": "json", "rtol": 0.001, "min_match": 1.0}
```

`compare` is `exact` (same bytes), `text` (`min_match` is the share of equal lines) or `json` (numbers within `rtol`/`atol`, everything else equal). For what the command prints (`file` "-"), `leave_out` names JSON fields that are not compared, such as the measured time. perfctl keeps each run's file, refuses one left over from an earlier run, and adds an `output_match` guard to the verdict: a faster program with another answer is rejected. The rule is part of the recipe hash, so it cannot be relaxed after the change. Fix the seed and the inputs, and use a tolerance that two unchanged runs meet. Without `outputs` nothing is accepted, unless a mission guard that measures the answer (accuracy, loss, errors in the replies) carries `"checks_answer": true` in `.perf/mission.json`, or the user decided to go without and gave a reason (`confirm-slo --no-answer-check`). Set this up before the baseline: adding `outputs` later changes the recipe hash.

### Small gains: alternate the runs

Heat, clocks and other tenants drift. Five before runs followed by five after runs turn that drift into a gain. `perfctl capture-pair --contract .perf/contracts/003.json --recipe .perf/recipes/main.json` swaps the changed files between their before and after copies and runs before, after, after, before, ... (up to 12 rounds; it stops at a look after 3, 5, 8 or 12 when the result is clear, and a slow program goes on when you run the same command again). It writes `003-before.json` and `003-after.json`, and the verdict is then made on the gain per round. Use it whenever the recipe starts the program from the project's files; it cannot alternate a kernel setting, a container or a server that is already running. Add `--build "<command>"` for compiled sources.

Every GPU capture also records `telemetry` (mean GPU utilization, peak temperature, whether the job was seen on the card). A run declared `gpu` that never touched the GPU, or a pair where only one side was thermally throttled, is voided at the verdict: let the machine cool between runs and keep the laptop on mains power.

## Run capture format (`.perf/runs/*.json`)

```json
{
  "recipe_hash": "3f1c9a0d2b7e4a11",
  "outcome": {"metric": "step_time_ms", "unit": "ms", "values": [101.2, 100.8, 100.9, 101.5, 100.7]},
  "mechanism": {"busbw_gbs": 61.0, "exposed_comm_ms": 38.2},
  "guards": {"peak_mem_gb": 70.4, "loss_at_step_500": 2.311},
  "gpu_hours": 0.4,
  "notes": "nodes a01-a02, clocks unlocked, NCCL 2.23"
}
```

Capture every mechanism and guard metric named in the contract in both the before and the after run. When the recipe prints no mechanism counter (a plain timing script), do not drop the verdict and do not edit run files by hand: take the before and after profiles with `perfctl profile`, then `perfctl mechanism --run <run> --name <metric> --iteration N --phase before|after --frame '<targeted function>'` writes the profiler's sample share of the targeted code into each run, with its source. The contract's mechanism prediction is then that share falling (for example from 0.6 to under 0.1). An unmeasured guard counts as broken. Relative guards (`max_increase`, `max_increase_pct`, ...) compare the after value with the before value of the same guard, so record the raw value (for example `final_loss`), not a hand-computed delta.

`perfctl baseline set` refuses a run with fewer than `min_trials` (5), a metric different from the SLO's, a missing mission guard, noise above `max_noise_pct`, or an unconfirmed mission.

## Commands

```bash
perfctl stats 101.2 100.8 100.9 101.5 100.7      # median and robust noise
perfctl baseline set --run .perf/runs/base.json  # refuses noisy or duplicate baselines
perfctl measure                                  # one machine: capture, baseline set, profile and breakdown in one command
```

## Tracking over time

Run the same recipe on every change or every night (`perfctl regress`, exit code 3 when slower beyond noise) and plot the history, as the PyTorch HUD does. A slow drift shows there and not in one comparison.

## When two tools give different numbers

Do not pick one or take the average. Write six things down for each number: what it counts, at which level (request, batch, process, device, node), over which period, over which requests or steps (warm-up, errors, retries, the idle ones), the unit (GB or GiB, per GPU or in all), and when it was read. Usually one of them differs: `nvidia-smi` memory holds the caching allocator and the CUDA context, `torch.cuda.memory_allocated` only live tensors; a client's latency holds the queue and the network, a server's does not. Bring one to the other's terms and compute it. A difference that stays goes into the record with its size as not explained, not away in a rounding.

## When noise is too high

Pin clocks in the sandbox (`nvidia-smi -lgc`), isolate the node, raise warm-up, lengthen the timed region, check for thermal throttling (`nvidia-smi -q -d PERFORMANCE`), and look for background jobs. Then measure again.

---
name: baseline-benchmarking
description: Designing benchmarks that produce trustworthy numbers - fixed workload and shapes, warm-up, trial counts, noise bands, scaling studies, serving load tests - and capturing runs in the harness format. Use before any change and for every before/after run.
---

# Baseline and benchmarking

A baseline is only useful if its noise is small enough to see the change you are about to make. The harness refuses a baseline noisier than `max_noise_pct` (default 3%).

## Recipe checklist

- Fixed inputs: dataset slice or synthetic tensors with fixed seeds; fixed shapes, batch size, sequence lengths.
- Warm-up: at least 3 iterations, more with `torch.compile` (compile time is not step time), cuDNN autotune or CUDA Graph capture.
- Timing: CUDA events or `torch.cuda.synchronize()` around the timed region; never host wall-clock on async work. Time N steps, not one.
- Trials: at least 5; report the median and the robust noise from `perfctl stats`.
- Pinned environment: same nodes, same GPUs, clocks recorded (`nvidia-smi -q -d CLOCK`), persistence mode on, no other tenants.
- Scaling: 1 GPU, then 1 node, then N nodes. Scaling efficiency = throughput(N) / (N x throughput(1)).

## Serving load tests

- Arrival pattern: Poisson at a fixed rate, or a recorded trace. Never only closed-loop max throughput.
- Prompt and output length mix from production logs, or a stated synthetic distribution.
- Report TTFT, TPOT (inter-token latency), p50/p95/p99 end-to-end, throughput, and goodput (requests per second that meet the SLO).
- Tools: the engine's benchmark script (`vllm bench serve`, SGLang `bench_serving`), or a load generator such as `genai-perf`.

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

Capture every mechanism and guard metric named in the contract in both the before and the after run. An unmeasured guard counts as broken.

## Commands

```bash
perfctl stats 101.2 100.8 100.9 101.5 100.7      # median and robust noise
perfctl baseline set --run .perf/runs/base.json  # refuses noisy or duplicate baselines
```

## When noise is too high

Pin clocks in the sandbox (`nvidia-smi -lgc`), isolate the node, raise warm-up, lengthen the timed region, check for thermal throttling (`nvidia-smi -q -d PERFORMANCE`), and look for background jobs. Then measure again.

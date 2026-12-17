---
name: top-down-profiling
description: Top-down profiling from system timeline to kernel - choosing the cheapest profiler, NVTX ranges, Nsight Systems, PyTorch profiler, HTA, Nsight Compute - and building the time breakdown. Use when you need to know where the time goes.
---

# Top-down profiling

Start wide and cheap, zoom only where the level above points. Aim to attribute at least 90% of step time to named causes.

## Depth ladder (cheapest first)

1. **Counters**: `nvidia-smi dmon -s pucvmet`, DCGM (`dcgmi dmon -e 1001,1002,1003,1004,1005`): SM activity, memory bandwidth, PCIe/NVLink traffic, clocks, power. Tells you if the GPU is idle.
2. **System timeline**: Nsight Systems. `perfctl guard --memory-gb N --device gpu --vram-gb V -- nsys profile -t cuda,nvtx,osrt,cudnn,cublas --cuda-memory-usage=true -o .perf/profiles/NNN python train.py`. Shows GPU gaps, CPU stalls, syncs, stream overlap, NCCL kernels.
3. **Framework view**: PyTorch profiler with `record_shapes=True, with_stack=True`, view in Perfetto; for multi-GPU use Holistic Trace Analysis (`TraceAnalysis(trace_dir=...)`: temporal breakdown, idle time, comm/compute overlap, kernel breakdown).
4. **Kernel**: Nsight Compute on a named kernel only. `perfctl guard --memory-gb N --device gpu --vram-gb V -- ncu --set full -k regex:<kernel> -c 3 -o .perf/profiles/NNN-k python ...`.
5. **CPU**: `perf record -g`, `py-spy record` for Python hot loops (outside the book). Attach to the running job with `-p <pid>`, or launch it through `perfctl guard`.
6. **Comms and I/O**: `NCCL_DEBUG=INFO`, `NCCL_DEBUG_SUBSYS=INIT,GRAPH,TUNING`; `iostat -x 1`, data loader timings.

## CPU-only workloads

- Phase timers around data, forward, backward and optimizer (`time.perf_counter`, synchronous on CPU), median over many steps, without a profiler, to get shares.
- `torch.profiler` with `ProfilerActivity.CPU` and `record_function("phase")` to split a phase; `py-spy record --native` for Python hot loops; `perf stat` for cache misses and page faults.
- Ceilings: measure GEMM throughput (a large `torch.mm` in the same dtype and thread count) and copy bandwidth (STREAM-style `a.copy_(b)` on large tensors); `ceiling_fraction` = achieved / measured ceiling. For pure Python overhead, use vectorized time / current time and say so in `evidence`.

## NVTX ranges

Wrap forward, backward, optimizer step, data loading and communication in named ranges (`torch.cuda.nvtx.range_push("fwd")`) so the timeline maps to code.

## Building the breakdown (`.perf/breakdowns/NNN.json`)

```json
{
  "iteration": 3,
  "outcome_metric": "step_time_ms",
  "total": 100.9,
  "attributed_share": 0.93,
  "items": [
    {"name": "exposed allreduce", "regime": "communication_bound", "share": 0.38, "source_tool": "nsys", "evidence_file": "profiles/003-nsys-stats.txt", "evidence": "NCCL kernels 38 ms not overlapped", "effort": 2},
    {"name": "dataloader wait", "regime": "io_bound", "share": 0.12, "source_tool": "nsys", "evidence_file": "profiles/003-nsys-stats.txt", "evidence": "GPU idle 12 ms at step start", "effort": 1},
    {"name": "attention fwd/bwd", "regime": "memory_bound", "share": 0.21, "source_tool": "ncu", "evidence_file": "profiles/003-attn-ncu.txt", "evidence": "82% of HBM peak", "ceiling_fraction": 0.82, "effort": 4}
  ]
}
```

Every item needs `source_tool` (the tool that measured the share: `nsys`, `ncu`, `torch-profiler`, `perf`, `py-spy`, `timers`, `nvidia-smi`, `dcgmi`, `ceiling-benchmark`) and `evidence_file` (an existing file under `.perf/profiles/` that shows it: `nsys stats` output, an `ncu` report export, the profiler table, the timer log). The hook rejects a share with no file behind it and a tool that `perfctl inventory` says is not installed (`tools` in `.perf/inventory/hardware.json`). Check `tools` first and plan the ladder with what exists; if `nsys` or `ncu` is missing, use the framework profiler and timers and say what could not be measured in `not_known`.

`ceiling_fraction` counts for the speed-of-light stop rule only when `source_tool` is `ncu` or `ceiling-benchmark` (a measured GEMM, STREAM, nccl-tests or fio ceiling) and the file exists. A ceiling from memory or a datasheet does not end a mission.

Optional fields: `method` (how it was measured), `unattributed` (what is left), `not_known` (open questions). `ceiling_fraction` (achieved / hardware ceiling for that regime) feeds the speed-of-light stop rule. `effort` (1 low to 5 high) feeds the Amdahl ranking. Then run `perfctl rank .perf/breakdowns/NNN.json`.

## Profilers run the workload

A profiler that launches the job is as heavy as the job: hooks block `nsys profile`, `ncu`, `perf record`, `py-spy record` and `compute-sanitizer` unless they run under `perfctl guard` (same `--memory-gb`, `--device` and `--vram-gb` as the recipe; profilers add memory, so add 1-2 GB). Reading an existing trace (`nsys stats`, `ncu --import`) needs no guard.

## Pitfalls

- Profiler overhead: never compare a profiled run's step time against an unprofiled baseline.
- Profile after warm-up; skip compile and first-iteration allocator growth.
- One rank is not the job: compare ranks for stragglers.

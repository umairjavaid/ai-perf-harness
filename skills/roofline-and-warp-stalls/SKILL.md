---
name: roofline-and-warp-stalls
description: Placing a kernel on the roofline (arithmetic intensity vs ridge point), reading Nsight Compute warp-stall reasons and occupancy, and naming the kernel regime. Use before editing any kernel.
disable-model-invocation: true
---

# Roofline and warp stalls

A warp is 32 threads that issue one instruction together (SIMT). Threads that take different branches run one branch after the other, so divergence shows as fewer active threads per instruction.

## Roofline in four numbers

- Arithmetic intensity (AI) = FLOPs / bytes moved from DRAM (HBM).
- Ridge point = peak FLOPS / peak bandwidth for the precision used. Below it, the kernel is memory bound at best; above it, compute bound at best.
- Attainable = min(peak FLOPS, AI x peak bandwidth).
- `ceiling_fraction` = achieved / attainable. Record it in the breakdown with `source_tool: "ncu"` and the report as `evidence_file` (without them the stop rule ignores it); at 0.9 or more the speed-of-light stop rule fires.

Always take peaks from the vendor sheet for the exact SKU, precision and sparsity; dense and sparse Tensor Core peaks differ by 2x.

## Nsight Compute

```bash
perfctl guard --memory-gb N --device gpu --vram-gb V -- ncu --set full -k regex:"<kernel>" -c 3 -o .perf/profiles/NNN-k <cmd>
ncu --import .perf/profiles/NNN-k.ncu-rep --page details --section SpeedOfLight --section Occupancy --section WarpStateStats --section MemoryWorkloadAnalysis
```

To have the counters name the regime instead of reading them by eye, export a CSV and label it:

```bash
ncu --import .perf/profiles/NNN-k.ncu-rep --csv --page details > .perf/profiles/NNN-k.csv
perfctl ncu-label .perf/profiles/NNN-k.csv --kernel "<regex>"
```

It applies the regime table below and cites the metrics it used. With the `ncu_label` flag set to `check`, a kernel contract must cite the CSV as `bottleneck.ncu_csv` and its regime must match the label.

Read in this order: Speed of Light (compute % and memory % of peak), Roofline chart, Occupancy (achieved vs theoretical, limiter: registers, shared memory, block size), Warp State Statistics (stall reasons), Memory Workload Analysis (L1/L2 hit rates, sectors per request).

## Stall reasons and what they point to

| Dominant stall | Meaning | Usually owned by |
| --- | --- | --- |
| Long Scoreboard | waiting on global/local memory | Memory Access, Pipelining |
| Short Scoreboard | waiting on shared memory or MUFU | Memory Access (bank conflicts) |
| Wait / Stall Fixed Latency | dependent instruction chain | Execution Efficiency (ILP) |
| Math Pipe Throttle / MIO Throttle | execution unit saturated | Arithmetic Intensity & Precision |
| Barrier | `__syncthreads` imbalance | Pipelining & Concurrency |
| Not Selected / Selected | healthy issue | probably compute bound |
| No Instruction | instruction cache or launch tail | Launch & Orchestration |

## Naming the regime

| Compute % | Memory % | Regime |
| --- | --- | --- |
| low | low | underutilized (check grid size, occupancy, tail effects) |
| low | moderate, stalls on loads | latency bound |
| low | high (>~70%) | memory bound |
| high (>~70%) | any | compute bound |

---
description: Analyze one hot GPU kernel on the roofline, name its regime and route it to the right kernel specialist under a contract.
argument-hint: "[kernel name or regex]"
---

Kernel: $ARGUMENTS

1. Confirm from the latest breakdown that this kernel matters (its share of step time). If it is under 5%, say so and stop.
2. Use `kernel-analyst` with `roofline-and-warp-stalls`: Nsight Compute capture, achieved FLOPS and bandwidth as share of peak, dominant stalls, occupancy, regime, ceiling_fraction.
3. Route by regime: underutilized to `execution-efficiency` or `launch-orchestration`; latency bound to `pipelining-concurrency` or `execution-efficiency`; memory bound to `memory-access` or `arithmetic-intensity-precision`; compute bound to `arithmetic-intensity-precision`. Use `kernel-author` only if libraries and the compiler cannot reach the target.
4. Every kernel change goes through `correctness-sanitizer` and a contract, then `/perf-verify`.

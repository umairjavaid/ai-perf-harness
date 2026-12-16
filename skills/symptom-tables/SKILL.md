---
name: symptom-tables
description: Symptom-to-cause-to-fix lookup across the stack (training, kernels, communication, I/O, serving, production telemetry), pointing each symptom to its regime and owning agent. Use when a metric looks wrong and you need candidate causes fast.
---

# Symptom tables

Use these to generate candidate causes, never as a diagnosis. Diagnosis confirms with an experiment.

## Training

| Symptom | Candidate causes | Agent |
| --- | --- | --- |
| Low GPU util, gaps at step start | data loader, storage, host preprocessing | data-loader-preprocessing, storage-io |
| Gaps inside backward | exposed all-reduce, small buckets | overlap, collectives |
| One rank slower | throttled GPU, bad link, uneven shard | power-thermal-energy, topology, distributed-training |
| Scaling efficiency falls past one node | inter-node path (TCP instead of IB), no GDR | topology, collectives |
| Many tiny kernels, CPU 100% | Python overhead, no fusion, syncs | pytorch-hygiene, compiler, launch-orchestration |
| OOM at larger batch | activations, fragmentation | memory-manager |
| Loss NaN after a change | precision, fused kernel bug | correctness-numerics |
| Step time drifts upward over hours | thermal throttling, memory fragmentation, logging growth | power-thermal-energy, memory-manager |

## Serving

| Symptom | Candidate causes | Agent |
| --- | --- | --- |
| TTFT high under load | queueing, prefill blocking decode | batching-scheduling, disaggregation |
| TPOT high | memory-bound decode at small batch | decoding, inference-quantization |
| KV preemptions | KV too small, too many sequences | kv-cache |
| Low prefix hit rate | prompt variation, non-cache-aware routing | application-level, disaggregation |
| p99 spikes at traffic peaks | no admission control, cold starts | slo-admission-resilience, autoscaling-warm-capacity |
| Cost per token high at low load | over-provisioned, no consolidation | autoscaling-warm-capacity, capacity-cost-roi |

## Production telemetry thresholds (Telemetry Watcher defaults)

SM utilization < 50% sustained; KV preemptions > 0 per minute sustained; p99 above SLO for 5 minutes; prefix hit rate drop > 20% day over day; any OOM; clocks below base under load; XID or ECC errors.

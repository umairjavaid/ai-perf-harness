---
name: distributed-parallelism
description: Choosing and tuning parallelism layouts. Use when scaling across GPUs or nodes.
disable-model-invocation: true
---

# Distributed parallelism

## Choosing a layout

1. Fits on one GPU with room for the batch: DDP.
2. Parameters plus optimizer state do not fit: FSDP (ZeRO-3 style), or ZeRO-1/2 when only states overflow.
3. Single layers too large or too slow: tensor parallel (TP) inside one NVLink domain only.
4. Many layers across nodes: pipeline parallel (PP) with enough micro-batches to keep the bubble under ~10% (bubble ~ (p-1)/(m+p-1)).
5. Long sequences: context or sequence parallel.
6. MoE: expert parallel (EP), placed so all-to-all stays on the fastest links.

Rule of thumb: TP inside a node, PP and DP across nodes. Use TorchTitan, Megatron or DeepSpeed configurations as references; AsyncTP overlaps TP communication with compute.

With `torch.compile`: SimpleFSDP is FSDP written so that the compiler can bucket and reorder the communication. AutoParallel (PyTorch, built on DTensor) plans the mix of FSDP, TP and PP itself. Both are young: compare them with the hand-made layout by step time and peak memory.

## Load balance

HTA per-rank step time and idle time; a straggler (max/median > ~1.05) can be a slow GPU (clocks, thermal), an uneven data shard, a bad link or uneven experts. Diagnose before rebalancing.

## Serving

Prefill and decode may need different layouts (prefill favors TP for latency, decode favors more replicas and batch). Simulate memory per GPU (weights + KV cache at target concurrency) before choosing.

## Mechanism metrics

Scaling efficiency, exposed communication time, pipeline bubble share, per-rank step spread.

## TPU meshes (JAX and PyTorch/XLA SPMD)

On TPU the layout is a device mesh with named axes. Chips in one slice share ICI; slices share DCN, which is far slower.
Put the axes that communicate every layer (tensor, FSDP) inside a slice and data parallelism across slices. FSDP over
DCN is the most common mistake on multi-slice jobs. The collective share in the XProf table is the mechanism metric. See
the tpu-xla-performance skill.

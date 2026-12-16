---
name: kv-cache-engineering
description: Treating the KV cache as a first-class resource - size estimation, paged allocation, prefix reuse, FP8 KV, offload to CPU and storage (LMCache), disaggregated KV pools and transfer. Use on KV preemptions, low cache hit rate, or long-context serving.
---

# KV cache engineering

## Size per token

KV bytes per token = 2 (K and V) x layers x kv_heads x head_dim x bytes per element.
Example: 32 layers, 8 KV heads (GQA), head_dim 128, BF16 = 2 x 32 x 8 x 128 x 2 = 131,072 bytes = 128 KiB per token. 8,000 tokens x 64 concurrent requests = 64 GiB.

## Levers

| Lever | Effect | Guard |
| --- | --- | --- |
| FP8 KV cache | ~2x capacity | output equivalence within tolerance |
| Prefix caching | skip recompute of shared prompt prefixes | correctness of cache keys |
| Cache-aware routing | send requests to the replica holding their prefix | load balance |
| Offload to CPU/NVMe (LMCache) | larger effective cache, reuse across restarts | transfer latency |
| Disaggregated KV pools | decode replicas fetch KV from prefill | NIXL/RDMA bandwidth |
| Lower `max_num_seqs` | fewer preemptions | throughput |

## Mechanism metrics

KV usage %, preemptions per minute, prefix-cache hit rate, KV transfer ms p50/p99.

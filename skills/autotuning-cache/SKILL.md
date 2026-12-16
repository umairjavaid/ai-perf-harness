---
name: autotuning-cache
description: The six-step autotuning loop - measure workload signature, select candidates, benchmark, choose, cache, execute - with cache keys and invalidation on hardware or software change. Use to pick kernels or configs per shape or traffic pattern and reuse the choice.
---

# Autotuning cache

## Loop (chapter 19)

1. Measure the workload signature: shapes, dtypes, batch and sequence buckets, GPU SKU.
2. Select candidates: kernel variants, tile sizes, engine configs.
3. Benchmark each under the same recipe (warm-up, trials, noise check).
4. Choose the best that passes correctness.
5. Cache under the signature key.
6. Execute from cache; re-tune on a miss.

## Cache key and invalidation

Key = hash(signature, GPU SKU, driver, CUDA, library versions). Any version change invalidates matching entries; Tech Radar triggers re-validation. Store at `.perf/tuning-cache.json` with the measured gain over default for each entry.

## Metrics

Gain of cached choices over defaults; cache hit rate; tuning time spent.

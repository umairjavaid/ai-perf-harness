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

In this harness steps 2 to 4 are `perfctl sweep`: the contract declares `change.sweep` with one parameter, the environment variable the recipe reads, and at most six values. The sweep runs two trials per value under the guard and names the best; the normal before and after then prove the gain. One parameter per contract; sweep the next one in a later iteration.

With the `parallel_search` flag on, a kernel, compiler, serving or framework choice with many candidates (tile shapes, split-K factors, kernel variants, batch and KV settings together) can use `perfctl search` instead: candidates that compile to the same binary are timed once, every candidate is checked against the reference before timing, and the best few are confirmed in interleaved order (see the experiment-contract skill). In the simulated A/B (`evals/ab_search.py`) this needed 57% fewer timed runs than one candidate per contract and found the best candidate more often (97% vs 92% within 1%); not yet validated on real hardware.

## Cache key and invalidation

Key = hash(signature, GPU SKU, driver, CUDA, library versions). Any version change invalidates matching entries: the key includes the mission's context hash, which is built from machine-read facts (`perfctl inventory`). Store at `.perf/tuning-cache.json` with the measured gain over default for each entry.

## Metrics

Gain of cached choices over defaults; cache hit rate; tuning time spent.

---
name: numerical-correctness
description: Proving a faster system still gives the right answers - reference comparisons with precision-aware tolerances, loss-curve checks, eval harnesses, NaN/overflow tracing, compiler and kernel accuracy debugging. Use for any change touching precision, fusion, compilation, kernels or decoding.
---

# Numerical correctness

## Tolerances by precision (starting points, tighten when you can)

| Compute dtype | rtol | atol |
| --- | --- | --- |
| FP32 | 1e-5 | 1e-6 |
| TF32 | 1e-3 | 1e-4 |
| BF16 | 1.6e-2 | 1e-3 |
| FP16 | 1e-3 | 1e-4 |
| FP8 | compare end-task metrics, not elementwise | |

Use `torch.testing.assert_close(actual, expected, rtol=..., atol=...)` against an FP32 or eager reference on the same inputs.

## Levels of evidence

1. Unit: kernel or op output versus reference.
2. Model: logits on a fixed batch; max abs and relative error; top-1 agreement.
3. Training: loss curve within a band of the baseline run for the first K steps with the same seed.
4. Task: the user's eval metric on a fixed set.

## Beyond the benchmark's shapes

A kernel can pass at the benchmark's shapes and be silently wrong past them: a split-K attention kernel with a fixed chunk count attended to at most 2,048 tokens while the server allowed 4,096, and fused GEMV kernels hard-coded one hidden size. Check the reference at three shapes at least: the benchmark's, the largest the deployment allows (`max`), and one that is not a multiple of the tile or a power of two (`irregular`). With the `shape_coverage` flag on, a kernel contract must list them in `correctness.shapes`.

Two more failures that a short benchmark never shows:
- Races between blocks that write the same value (a shared scratch buffer, two query heads writing one KV head under GQA) are undefined behavior even when today's GPU hides them: run `compute-sanitizer --tool racecheck` and give each write one owner.
- Counters that grow every step (an atomic shared across layers) overflow after hours: check the arithmetic for the longest run the deployment allows, or reset per step.

## Token distributions for serving changes

A kernel, compiler, quantization or batching change can keep a benchmark score and still move the model's output distribution. Score the same token sequences under the stock and the changed build (vLLM `prompt_logprobs`, or greedy decode with the same prefix, top-k log probabilities per position) on a few dozen varied prompts, then:

```bash
perfctl distmatch --ref .perf/dist/stock.jsonl --cand .perf/dist/changed.jsonl          # verdict and numbers
perfctl distmatch --ref ... --cand ... --row                                             # one line for a recipe's parse.guards
```

It reports mean KL over each position's top-k tokens, its 95% bootstrap upper bound over prompts, top-1 agreement and the 99th percentile logprob difference. Defaults (`--max-kl 0.005`, `--min-top1 0.99`) suit changes that should not move numerics. With the `distribution_guard` flag on, an inference mission's kernel, compiler, quantization or serving change must carry a `dist_kl_mean`, `dist_kl_ub` or `dist_top1_agree` guard. In the simulated A/B (`evals/ab_distmatch.py`) the benchmark alone let 89% of damaged changes through and the guard caught 84% of those with no false rejects; not yet validated on a real model.

## Debugging drift

- NaN/Inf: `torch.autograd.set_detect_anomaly(True)` (slow, debugging only), forward hooks checking `isfinite`, `compute-sanitizer --tool initcheck`.
- After compile: compare eager versus compiled per submodule; Inductor minifier.
- After fusion or quantization: bisect by disabling the change per layer.

Report the result as guard values in the run capture, so `perfctl verdict` can enforce them.

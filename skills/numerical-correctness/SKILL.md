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

## Debugging drift

- NaN/Inf: `torch.autograd.set_detect_anomaly(True)` (slow, debugging only), forward hooks checking `isfinite`, `compute-sanitizer --tool initcheck`.
- After compile: compare eager versus compiled per submodule; Inductor minifier.
- After fusion or quantization: bisect by disabling the change per layer.

Report the result as guard values in the run capture, so `perfctl verdict` can enforce them.

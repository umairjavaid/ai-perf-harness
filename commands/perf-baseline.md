---
description: Design the benchmark recipe and capture a trustworthy baseline with error bars; refuses noisy baselines.
argument-hint: "[what to measure]"
---

Use the `baseline-benchmark` agent with the `baseline-benchmarking` skill. $ARGUMENTS

1. Write the recipe to `.perf/recipes/main.json` (format in the skill); the command must print one JSON line per trial.
2. Capture with `perfctl capture --recipe .perf/recipes/main.json --out .perf/runs/base.json` (at least 5 trials).
3. Run `perfctl baseline set --run .perf/runs/base.json`. If refused for noise, reduce noise and repeat.
4. If a baseline exists and the environment changed, use `--rebaseline --reason "<what changed>"`.
5. For multi-GPU jobs, also report scaling efficiency at 1 GPU, 1 node and N nodes.

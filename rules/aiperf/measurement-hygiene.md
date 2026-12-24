# Measurement hygiene (always follow)

- Warm up before timing; exclude compile, autotune and graph capture time.
- Time GPU work with CUDA events or explicit synchronization around the timed region, never host wall-clock on async calls. Synchronous CPU work may use host wall-clock; fix thread counts.
- Produce every baseline, before and after run with `perfctl capture --recipe .perf/recipes/<name>.json` so the recipe is identical by construction.
- Alternate before and after with `perfctl capture-pair` when the recipe starts from the project's files, always for gains under 5%.
- Name the program's result file in the recipe's `outputs`, so a faster wrong answer is rejected.
- At least 5 trials (`min_trials`, enforced by perfctl); report the median and robust noise (`perfctl stats`). Baselines noisier than `max_noise_pct` are refused.
- Same nodes, GPUs, clocks, inputs, shapes and environment before and after. Record them in the recipe.
- Never compare a profiled run's timing with an unprofiled one.
- Capture every mechanism and guard metric named in the contract in both runs. An unmeasured guard counts as broken.
- Track GPU-hours spent optimizing in each run capture (`gpu_hours`); the budget stop rule uses it.

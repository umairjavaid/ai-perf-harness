# Measurement hygiene (always follow)

- Warm up before timing; exclude compile, autotune and graph capture time.
- Time GPU work with CUDA events or explicit synchronization around the timed region, never host wall-clock on async calls.
- At least 5 trials; report the median and robust noise (`perfctl stats`). Baselines noisier than `max_noise_pct` are refused.
- Same nodes, GPUs, clocks, inputs, shapes and environment before and after. Record them in the recipe.
- Never compare a profiled run's timing with an unprofiled one.
- Capture every mechanism and guard metric named in the contract in both runs. An unmeasured guard counts as broken.
- Track GPU-hours spent optimizing in each run capture (`gpu_hours`); the budget stop rule uses it.

# End-to-end test target

`train_bench.py` is a small real PyTorch training job (GPU if available, else CPU) with real performance problems at several layers. Use it to test the harness end to end:

```bash
mkdir -p ~/aiperf-e2e && cp examples/e2e/train_bench.py ~/aiperf-e2e/ && cd ~/aiperf-e2e && git init -q && git add -A && git commit -qm base
claude --plugin-dir /path/to/ai-perf-harness
> /perf-mission cut the step time of train_bench.py by at least 40% without changing what it learns
```

Do not read the comments in `train_bench.py` to the agents as hints; the point is that profiling finds the problems.

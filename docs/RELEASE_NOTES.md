# Release notes: AIPERF 0.3.0-beta.1, Early Access

The first Early Access release of AIPERF for engineers testing it on real AI and systems workloads on a trusted Linux development machine. It is experimental and supervised: you approve what the agent runs.

## Highlights in `0.3.0-beta.1`

- **Deterministic measurement & rollback (`perfctl`):** runs baseline and candidate versions in turn (interleaved) under memory/CPU/GPU limits, verifies outputs (exact bytes, plain text with `--rtol/--atol`, or JSON with `--rtol/--atol`), and automatically restores files on regressions or wrong answers.
- **Real GPU profiling & goodput:** `perfctl profile --tool nsys`, PyTorch profiler support, and `perfctl goodput` (GPU working vs. copy vs. idle share + host-wait stacks), validated end to end on a local RTX 3050 6 GB and a Colab Tesla T4 15 GB.
- **Compiled CUDA/C++ & ML workflows:** `--build <cmd>` rebuilds on check and rollback without false `not_covered` warnings on `.gitignore`d binaries; plain-text `--compare text --rtol 0.05` handles small mixed-precision loss/metric drift without a JSON wrapper.
- **Safety gates & client adapters:** hooks block `sudo`, live-system changes, unguarded model servers, unattended runs (`claude -p` / auto mode), and edits to `.perf/` records. Standalone `perfctl` works with any coding agent, and `scripts/install_client.py` installs safety hooks for Codex and Cursor.
- **Full documentation:** new [HOW_IT_WORKS.md](HOW_IT_WORKS.md) (profiling tools, `goodput`, ML/CUDA/vLLM workflows, FAQ) and [MEASUREMENT_METHOD.md](MEASUREMENT_METHOD.md).

See [CHANGELOG.md](../CHANGELOG.md) for the full list of changes and [VALIDATION.md](VALIDATION.md) for measured evidence.

## What it is not

- **Not guaranteed faster than plain Claude Code:** its value is deterministic verification, automatic rollback, safety guardrails, and a reproducible record. It uses more tokens and time.
- **Not a security sandbox:** hooks prevent common accidents; run only on a trusted Linux development box without production credentials.
- **Not validated on datacenter/multi-GPU/TPU yet:** A100/H100, multi-GPU distributed training, TPU (`examples/tpu/`), AMD GPUs, Kubernetes, and edge devices have code/guides but have not yet run on real hardware. Windows is unsupported; macOS and WSL are untested.

Everything else that is known to be limited is listed in [EARLY_ACCESS.md](EARLY_ACCESS.md).

## Feedback

Open an issue using the [feedback form](https://github.com/umairjavaid/ai-perf-harness/issues/new/choose) (omit private code or credentials). Security reports: [SECURITY.md](../SECURITY.md).

# How AIPERF works: profiling, measurement, correctness, and safety

This page answers the technical questions AI systems engineers ask first: when and how profiling runs, which tools are chosen and why, how before/after gains are judged, how ML/serving/CUDA workloads are checked, and what the harness can and cannot guarantee.

---

## 1. How and when profiling runs

AIPERF follows top-down profiling: measure the whole run first, split the time into parts (and GPU goodput on GPU jobs), optimize the largest bottleneck first, and re-measure after every change.

### When profiling runs
- **GPU programs (after `/perf`):** before the first edit is allowed, hooks prompt for a real GPU profile (`perfctl profile --device gpu -- <command>` or `perfctl profile --recipe .perf/recipes/main.json --iteration 0 --phase before --tool nsys`) and `perfctl goodput <trace>` so GPU active vs copy vs idle time and top kernels are recorded before any code changes. If no profiler is available or permitted, the reason is recorded and work proceeds.
- **CPU programs:** `perfctl measure` times the baseline first, then `perfctl time -- <timed copy>` splits the run into named phases or `perfctl where` runs `py-spy` (for Python) when phase timers do not show where the time goes.
- **After a kept change:** `perfctl check --time "<timed copy>"` (or a fresh `perfctl profile --phase after`) records the new split so the next iteration targets whatever is now largest.

### Which profiling tool is used and why

| Workload / question | Tool | Command | Why this tool |
| --- | --- | --- | --- |
| Whole-run phase breakdown (any language) | Instrumented timers | `perfctl time -- <command>` | Zero dependencies, works inside containers/VMs, checks that the timed copy still produces the same answer and runs in comparable wall time |
| Python CPU hotspots | `py-spy` | `perfctl where` or `perfctl profile --tool py-spy` | Low-overhead sampling profiler; no code edits; installed without sudo via `perfctl tools --install` |
| Native C/C++/Rust CPU hotspots | `perf` / `callgrind` | `perfctl profile --tool perf` | Hardware/instruction sampling when `kernel.perf_event_paranoid <= 2` |
| GPU timeline, kernel list, CPU-GPU overlap & goodput | **Nsight Systems (`nsys`)** | `perfctl profile --recipe ... --tool nsys` + `perfctl goodput <file.sqlite>` | Captures end-to-end CUDA kernels, H2D/D2H copies, host launch/sync stalls (`cudaStreamSynchronize`, `cudaLaunchKernel`), and exports SQLite for `perfctl goodput` |
| PyTorch op-level CPU + CUDA trace & goodput | **PyTorch Profiler** | `perfctl profile --tool torch-profiler --out <trace.json> -- ...` + `perfctl goodput <trace.json>` | Maps CUDA kernels directly back to PyTorch ops (`aten::mm`, `aten::scaled_dot_product_attention`, `aten::_fused_adamw_`) without needing `nsys` |
| Single CUDA kernel roofline (FLOPS, memory bandwidth, occupancy, stalls) | **Nsight Compute (`ncu`)** | `perfctl profile --tool ncu` + `perfctl ncu-label` | Hardware SM and DRAM counter analysis for kernel-bound jobs; requires driver counter permission |
| TPU / JAX traces (unvalidated on real TPU) | **JAX / XProf** | `perfctl profile --tool jax-profiler --device tpu --out <dir> -- ...` | Captures XProf traces on `tpu-vm` hosts; see `examples/tpu/` |

### What `perfctl goodput` computes
Given an Nsight Systems `.sqlite` export or a PyTorch profiler `.json` trace, `perfctl goodput <file>` computes three shares over the span from the first to the last GPU event:
- **`gpu_working_share_pct`**: fraction of trace time where at least one compute kernel is executing on the GPU.
- **`gpu_copy_share_pct`**: fraction spent only in memory transfers (H2D/D2H/D2D) with no compute overlap.
- **`gpu_idle_share_pct`**: fraction where the GPU is idle, paired with the host-side CUDA API calls overlapping those gaps (e.g. `cudaStreamSynchronize`, `cudaLaunchKernel`, `cuLibraryLoadData`) and the largest kernels by total GPU time.

### What happens when profiler permissions are restricted
Many containers, cloud VMs, and laptops block hardware counters (`ncu` fails with `ERR_NVGPUCTRPERM`, `perf`/`nsys` CPU sampling fails when `kernel.perf_event_paranoid=4`). `perfctl doctor` detects both upfront and prints the exact host command (which AIPERF never runs itself because it requires `sudo`). On those machines, `nsys` GPU kernel tracing, PyTorch profiler, `perfctl goodput`, CUDA event timing, and `perfctl time` continue to work without root.

---

## 2. How before/after measurements and verdicts work

See [MEASUREMENT_METHOD.md](MEASUREMENT_METHOD.md) for the full statistical and attribution specification. In short:
- **Identical recipe & guard**: every trial runs the exact same command (checked by recipe hash) under the resource guard (hard cgroup RAM/CPU cap via `systemd-run --user --scope` when available, otherwise a 5 Hz watchdog; GPU VRAM and temperature limits on GPU jobs).
- **Alternating paired runs**: `perfctl check` runs the original/best version and the candidate version **in turn** (interleaved) so machine drift, thermal warm-up, or background load cannot fake a gain. Clear gains settle quickly; small gains run up to 12 paired rounds.
- **Noise & host-load checks**: a gain must beat run-to-run noise and the configured minimum effect threshold (default 5%). If other processes keep CPUs busy during timing, the report flags `not_measured_alone`.
- **GPU sanity checks**: `perfctl` monitors GPU temperature (voiding pairs where only one side thermally throttled) and checks that declared GPU jobs actually touch the GPU (voiding genuine CPU fallbacks on multi-sample runs, and emitting a low-telemetry warning on very short `< 1s` runs).
- **Automatic rollback**: any candidate that is slower, within noise, crashes, or fails the answer check is rejected and your project files are restored from `.perf/snapshots/`.

---

## 3. Handling ML training, LLM serving, and compiled CUDA workloads

### PyTorch / ML training with slight numeric drift (FP16 / BF16)
Exact byte comparison rejects valid mixed-precision changes when losses shift by 0.5% to 2%. Use `--compare text --rtol 0.05` (or `--compare json --rtol 0.05`) so non-numeric tokens must match identically while numeric values stay within tolerance:

```bash
perfctl start "speed up training" --run "python3 train.py" --output - \
  --device gpu --compare text --rtol 0.05 --keep "all 80 steps and loss within 5%"
```

For `json` outputs, supply a JSON document or JSON lines, not a blank file. By default every field and structure must match. A literal key such as `"val.loss"` is distinct from `"loss"` inside `"val"`. In both `json` and numeric `text` comparisons, NaN, infinity and overflow are not valid matches, even when both runs print the same non-finite value.

### Compiled CUDA / C++ / Rust workloads
Pass `--build "<command>"` (e.g. `--build make`) to `perfctl check` and `perfctl close`. `perfctl` rebuilds before timing, rebuilds automatically if a version is rolled back, and tracks `.gitignore`d artifacts written by `--build` so they are not flagged as unexpected edits.

### LLM inference and model servers (vLLM / SGLang)
For batch inference jobs (like running a fixed prompt set through vLLM with an accuracy check), use `perfctl start --device gpu --compare text --rtol 0.05`. For long-running HTTP servers paired with a load generator (TTFT, TPOT, p99 latency, throughput), see [examples/vllm/README.md](../examples/vllm/README.md), `scripts/bench_http.py`, and `/aiperf:perf-deploy`.

---

## 4. Preventing false gains (and what AIPERF cannot catch)

AIPERF automatically flags and challenges common LLM "reward hacks":
- **Broken output**: any mismatch against the baseline output drops the version, however fast.
- **Second-input check**: `perfctl measure --second "<command>"` runs each candidate untimed on a second input to catch hardcoded or cached answers.
- **Caching / warmup doubts**: if trial 1 is much slower than trials 2..N, or new cache files appear, or a self-printed metric improves while wall time does not, `perfctl` pauses and requires an explicit `--because "<reason>"` that is printed in the report.
- **What AIPERF cannot catch**: it only checks the output you named (and optional `--second` input). A change that silently skips work without changing that output can pass. Always read `git diff` and test the final code on fresh input before committing.

---

## 5. FAQ

- **Why use AIPERF instead of plain Claude Code?**
  Plain Claude Code can already find good optimizations, and AIPERF uses more tokens and time. What AIPERF adds is deterministic scorekeeping (`perfctl`), alternating A/B verification, automatic rollback on regressions or wrong answers, safety hooks (`sudo`, live systems, unguarded GPU servers), and a reproducible `.perf/reports/report.md`. See [VALIDATION.md](VALIDATION.md) for measured numbers.
- **Does AIPERF work with Cursor, Codex, or other coding agents?**
  Yes. `perfctl` is a standalone stdlib-only Python CLI that any coding agent (or human) can drive directly (we validated end-to-end light missions with Google Antigravity on CPU, Colab T4, and RTX 3050). For automatic safety hooks in Codex and Cursor, see [CLIENTS.md](CLIENTS.md). Full automatic turn-level recording (`/perf` hooks) is currently Claude Code only.
- **Does AIPERF send code, prompts, or metrics anywhere?**
  No. Everything stays local in `.perf/` and `~/.aiperf/`. The only network call AIPERF itself makes is when you explicitly run `perfctl tools --install` to fetch missing profilers (`py-spy`, etc.).
- **Why Linux only?**
  The resource guard relies on Linux cgroups (`systemd-run --user --scope`), `/proc`, and Linux NVIDIA/TPU tooling. Windows is unsupported; macOS and WSL are untested.
- **What if my Claude Code version is older than 2.1.295?**
  Core hooks and `perfctl` still work, but `"onFailure": "block"` (which fails closed if a hook script times out or fails to start) requires Claude Code 2.1.295 or later.

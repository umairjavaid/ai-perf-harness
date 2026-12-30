---
name: top-down-profiling
description: Top-down profiling from system timeline to kernel. Use when you need to know where the time goes.
disable-model-invocation: true
---

# Top-down profiling

In a light mission profile only when you need to: timings do not show where the time goes, a change gained less than expected, or what is left is unclear. `perfctl where` does it in one command. The team routes profile every iteration, because their verdict needs it.

Start wide and cheap, zoom only where the level above points. Aim to attribute at least 90% of step time to named causes.

## Depth ladder (cheapest first)

1. **Counters**: `nvidia-smi dmon -s pucvmet`, DCGM (`dcgmi dmon -e 1001,1002,1003,1004,1005`): SM activity, memory bandwidth, PCIe/NVLink traffic, clocks, power. Tells you if the GPU is idle.
2. **System timeline**: Nsight Systems. `perfctl guard --memory-gb N --device gpu --vram-gb V -- nsys profile -t cuda,nvtx,osrt,cudnn,cublas --cuda-memory-usage=true -o .perf/profiles/NNN python train.py`. Shows GPU gaps, CPU stalls, syncs, stream overlap, NCCL kernels.
3. **Framework view**: PyTorch profiler with `record_shapes=True, with_stack=True`, view in Perfetto; for multi-GPU use Holistic Trace Analysis (`TraceAnalysis(trace_dir=...)`: temporal breakdown, idle time, comm/compute overlap, kernel breakdown).
4. **Kernel**: Nsight Compute on a named kernel only. `perfctl guard --memory-gb N --device gpu --vram-gb V -- ncu --set full -k regex:<kernel> -c 3 -o .perf/profiles/NNN-k python ...`.
5. **CPU**: `perf record -g`, `py-spy record` for Python hot loops (outside the book). Attach to the running job with `-p <pid>`, or launch it through `perfctl guard`.
6. **Comms and I/O**: `NCCL_DEBUG=INFO`, `NCCL_DEBUG_SUBSYS=INIT,GRAPH,TUNING`; `iostat -x 1`, data loader timings.

## CPU-only workloads

- Phase timers around data, forward, backward and optimizer (`time.perf_counter`, synchronous on CPU), median over many steps, without a profiler, to get shares.
- `torch.profiler` with `ProfilerActivity.CPU` and `record_function("phase")` to split a phase; `py-spy record --native` for Python hot loops; `perf stat` for cache misses and page faults.
- Ceilings: measure GEMM throughput (a large `torch.mm` in the same dtype and thread count) and copy bandwidth (STREAM-style `a.copy_(b)` on large tensors); `ceiling_fraction` = achieved / measured ceiling. For pure Python overhead, use vectorized time / current time and say so in `evidence`.

## NVTX ranges

Wrap forward, backward, optimizer step, data loading and communication in named ranges (`torch.cuda.nvtx.range_push("fwd")`) so the timeline maps to code.

## Building the breakdown (`.perf/breakdowns/NNN.json`)

```json
{
  "iteration": 3,
  "outcome_metric": "step_time_ms",
  "total": 100.9,
  "attributed_share": 0.93,
  "items": [
    {"name": "exposed allreduce", "regime": "communication_bound", "share": 0.38, "source_tool": "nsys", "evidence_file": "profiles/003-nsys-stats.txt", "evidence": "NCCL kernels 38 ms not overlapped", "effort": 2},
    {"name": "dataloader wait", "regime": "io_bound", "share": 0.12, "source_tool": "nsys", "evidence_file": "profiles/003-nsys-stats.txt", "evidence": "GPU idle 12 ms at step start", "effort": 1},
    {"name": "attention fwd/bwd", "regime": "memory_bound", "share": 0.21, "source_tool": "ncu", "evidence_file": "profiles/003-attn-ncu.txt", "evidence": "82% of HBM peak", "ceiling_fraction": 0.82, "effort": 4}
  ]
}
```

For a py-spy or callgrind profile, `perfctl breakdown --iteration N` writes the whole file from the registered profile (for a GPU kernel table add `--busy`, the measured fraction of the step the GPU is busy); then correct the regimes. Every item needs `source_tool` (the tool that measured the share: `nsys`, `ncu`, `torch-profiler`, `perf`, `py-spy`, `timers`, `nvidia-smi`, `dcgmi`, `ceiling-benchmark`) and `evidence_file` (an existing file under `.perf/profiles/` that shows it: `nsys stats` output, an `ncu` report export, the profiler table, the timer log). **A verdict is refused unless the breakdown for its iteration has at least one share, and the share the contract targets, measured by a profiler** (`nsys`, `ncu`, `torch-profiler`, `py-spy`, `perf`, `rocprof`). Timers and benchmark numbers can fill in the rest; arithmetic from timings (bytes per step, a bandwidth microbenchmark) is a model, not a profile. Every mode profiles, quick mode included. If a profiler is missing, run `perfctl tools --install` (nsys, ncu and py-spy from conda-forge, no sudo); `perfctl tools` prints the root-only steps (GPU counter access for ncu, `perf_event_paranoid`, the perf package) for the user to run. For a vLLM server, its built-in torch profiler needs no install: set `VLLM_TORCH_PROFILER_DIR` in the serve env and call `POST /start_profile` and `/stop_profile` around one session of the recipe's load, under `perfctl guard`. After every accepted change, profile again with the same tool and load: that breakdown is the next iteration's, and `perfctl next` asks for a final one before closing, so the report shows the bottleneck before and after.

`ceiling_fraction` counts for the speed-of-light stop rule only when `source_tool` is `ncu` or `ceiling-benchmark` (a measured GEMM, STREAM, nccl-tests or fio ceiling) and the file exists. A ceiling from memory or a datasheet does not end a mission.

Optional fields: `method` (how it was measured), `unattributed` (what is left), `not_known` (open questions). `ceiling_fraction` (achieved / hardware ceiling for that regime) feeds the speed-of-light stop rule. `effort` (1 low to 5 high) feeds the Amdahl ranking. Then run `perfctl rank .perf/breakdowns/NNN.json`.

## Profilers run the workload

**Run profilers through `perfctl profile`.** `perfctl profile --iteration N --phase before|after --tool py-spy --memory-gb M --device cpu -- <workload command>` runs the profiler under preflight and the guard, writes `.perf/profiles/NNN-<phase>-py-spy.txt` plus a `.top.json` of the hottest frames, and records the file's SHA-256 in `.perf/profiles.jsonl`. For nsys, ncu, perf or the torch profiler give the full profiler command after `--` and the file it writes with `--out`. Cite the registered file as `evidence_file`: a profile perfctl recorded is one a reviewer can trust, a file typed by hand is not. Take a `before` profile for every iteration and an `after` profile for every accepted change. A run too short to sample records no profile: profile a longer run (more iterations or requests) rather than skipping it.

**Apps inside containers.** A profiler on the host that wraps `docker run` samples the Docker client, not the app. Profile inside the container: add the profiler in a derived image (`FROM app-image` plus `pip install py-spy`), run the app's own command under it with `--cap-add SYS_PTRACE`, and mount `.perf/profiles` so the output lands there; use `py-spy record --native` so time inside C libraries (BLAS threads, the allocator) shows up. For native binaries, where `perf` has no access to performance counters inside a default container, use valgrind's callgrind (`--tool callgrind`) and register its annotated output with `--tool callgrind --out`. Register either with `perfctl profile --out <file> -- <the command that runs the profiler>`. `perfctl mechanism` reads both: a py-spy or callgrind function share with `--frame`, and for callgrind the instruction count in billions with `--giga-instructions` (`--frame 'PROGRAM TOTALS'` for the whole program, the mechanism of a compiler-flag change). For GPU work, register an nsys report (`.nsys-rep`, read with `nsys stats`), its `cuda_gpu_kern_sum` CSV, or a PyTorch profiler Chrome trace (`.json`): perfctl writes a kernel-time table, and `perfctl mechanism --kernel-ms` turns it into the mechanism metric (GPU time of the kernels the change targets, or `--frame 'ALL KERNELS'`), so a GPU change is judged on measured kernel time rather than a CPU-side proxy; cite that `.top.json` (next to the registered profile) as the breakdown's `evidence_file`, not a table exported by hand, which the audit cannot trace. If `py-spy --native` fails with sampling errors on an image, drop `--native` and profile Python frames rather than editing the app without a profile.

A profiler that launches the job is as heavy as the job: hooks block `nsys profile`, `ncu`, `perf record`, `py-spy record` and `compute-sanitizer` unless they run under `perfctl profile` or `perfctl guard` (same `--memory-gb`, `--device` and `--vram-gb` as the recipe; profilers add memory, so add 1-2 GB). Reading an existing trace (`nsys stats`, `ncu --import`) needs no guard.

## Pitfalls

- Profiler overhead: never compare a profiled run's step time against an unprofiled baseline.
- Profile after warm-up; skip compile and first-iteration allocator growth.
- One rank is not the job: compare ranks for stragglers.

## Elapsed time and overlap

Kernel-duration sums and GPU busy fractions do not establish critical-path
shares. Use `perfctl timeline --trace <trace.json> --device <id> --start-us <start> --end-us <end> --frame <name>`
to inspect interval overlap within a step. Exclusive GPU coverage still
requires inspection of host work and dependencies before claiming an exposed
elapsed share. Mark each breakdown item `share_basis` as `elapsed_exposed`,
`device_time` or `unknown`. Only use `elapsed_exposed` when the share is
measured against end-to-end time with overlap accounted for. See
[measurement methodology](../../docs/MEASUREMENT_METHOD.md).

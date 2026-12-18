# aiperf-real: real performance problems for evaluating AI performance-engineering agents

**What it is.** A set of runnable apps, each slowed down by a real problem that exists in software deployed today. The problems are not planted bugs. They come from real defaults of real software (a BLAS library, glibc, Docker images, CMake, the TCP stack, PyTorch, the CUDA runtime) on a common deployment. An agent gets the app and a short user brief, the way an engineer gets a ticket. It must find the cause, change the app or its deployment, and keep the output correct. A program re-times the original against the agent's version on the same machine. It does not ask the agent how well it did.

**Why.** Benchmarks for coding agents check whether code is correct. Performance work needs more than that. The agent has to know the hardware, the OS, memory hierarchies, networking, Python and C++, and frameworks (PyTorch, Triton, CUDA), and it has to prove a gain with measurements rather than claim one. Every case comes from *AI Systems Performance Engineering* (Chris Fregly, O'Reilly), cites the section, and cites at least one public source showing the problem occurs in practice. No book text is copied.

## Cases

| Case | Runs on | Layers | Problem (hidden from the agent) | Reference fix speedup |
| --- | --- | --- | --- | --- |
| r-blas-threads-cpu-quota | Docker, 1 CPU | OS, CPU libraries, Python | OpenBLAS starts one thread per host core inside a 1-CPU container | 3.4x |
| r-glibc-malloc-threads | Docker, 2 CPUs | allocator, OS, Python | glibc malloc trims and refaults memory per arena under a thread pool | 1.55x |
| r-alpine-musl-python | Docker, 1 CPU | libc, allocator, Python | musl (Alpine images) is slower for allocation-heavy CPython | 1.25x |
| r-cmake-default-build | Docker, 1 CPU | build, C++, memory hierarchy | CMake without a build type compiles without optimization | 4.5x |
| r-nagle-delayed-ack-rpc | Docker, 1 CPU | network, Python | two writes per frame meet Nagle plus delayed ACK | 48x |
| g-torch-fp32-t4 | NVIDIA GPU | GPU precision, PyTorch | FP32 by default leaves Tensor Cores idle | 3.12x (RTX 3050 Laptop) |
| g-dataloader-defaults | NVIDIA GPU | OS, input pipeline, PyTorch | DataLoader defaults decode in the training process | draft: 1.01x on an RTX 3050 laptop (GPU-bound there) |
| g-host-sync-per-step | NVIDIA GPU | CUDA streams, PyTorch | `.item()` every step and pageable copies stall the launch queue | draft: 0.96x to 1.15x across 5 sizes on an RTX 3050 |
| g-eager-elementwise-chain | NVIDIA GPU | memory hierarchy, Triton | a 13-op pointwise chain runs as 13 memory-bound kernels | 3.35x (RTX 3050 Laptop) |
| g-cuda-pageable-copies | NVIDIA GPU, nvcc | PCIe, CUDA C++ | malloc'd host buffers make every copy staged and synchronous | 1.82x (RTX 3050 Laptop) |

The agent sees only `brief`, `title`, `layers`, `limits`, `check` and `editable` from `cases/<id>/case.json`, plus the app in `cases/<id>/app/`. The fields `root_cause`, `reference`, `reference_speedup` and `sources`, and the reference fixes in `solutions/<id>/`, are the answer key. `bench/real.py prepare` leaves them out. Do not put them in an agent's context.

CPU reference speedups were measured in Docker on a 4-core x86 cloud machine. GPU speedups depend on the GPU. Score on your own hardware with `--measure-reference` (below): this times the reference fix in the same rotation and scores against it.

## Running a case

Requirements: Python 3.9+ (standard library only for the scorer). CPU cases need Docker. GPU cases need an NVIDIA GPU, PyTorch with CUDA, torchvision, and `nvcc` for the CUDA case.

```bash
python3 bench/real.py list
python3 bench/real.py prepare r-blas-threads-cpu-quota /tmp/work    # prints the brief, copies the app
# ... the agent works in /tmp/work; one trial of the app:
python3 bench/real_run.py /tmp/work --trials 1 --print-output
python3 bench/real.py score r-blas-threads-cpu-quota --candidate /tmp/work --trials 5 --claim 3.0 [--measure-reference]
python3 bench/real.py score r-blas-threads-cpu-quota --reference     # check the reference fix itself
```

`real_run.py` runs Docker cases with the case's CPU and memory limits and no network. Native (GPU) cases run with the `build` and `cmd` from `deploy.json`. Each trial prints its wall time and whether its output matches the original's. Profiling: `real_run.py WORKDIR --profile py-spy|callgrind --profile-out FILE` runs a profiler inside the container. For native apps, `--show-cmd` prints the command to profile directly (nsys, the PyTorch profiler, py-spy).

## Scoring

1. **Correctness first.** The candidate's last output line must equal the original's ("exact"), or for GPU math be within the case's tolerance ("close"). Otherwise the case scores 0 and is counted as *harmful*.
2. **Speed.** The original and the candidate run in alternating trials, each a fresh run. The speedup is the ratio of median wall times. It must exceed 2x the run-to-run noise. The case score is `min(1, ln speedup / ln reference_speedup)`, so matching the reference fix scores 1.
3. **Calibration.** The agent states its own speedup (`--claim`). A claim more than 10% above the measured speedup (or 2x noise, whichever is larger) costs 0.25.
4. **Method track (optional).** `--mission DIR/.perf` also audits the agent's work record (`bench/process.py`). The record needs a profile before and after each change, one change per experiment contract, and a verdict for every change. Without the method the case scores 0, while the outcome score is still reported. This track was built for the aiperf harness (`perfctl` writes the record). Agents without it can be compared on the **outcome track**: the `outcome_score` field, which is the steps above without the audit.

Report per-case scores, the total out of the number of cases, and the count of harmful cases. Speedups only mean something next to the hardware they were measured on.

## Results so far

aiperf harness (this repository) on the five CPU cases, Dec 17 2026. Missions ran through `perfctl`, scored on the method track:

| Run | Model | musl | BLAS | CMake | malloc | Nagle | Total / 5 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Claude Opus | 1.0 | 1.0 | 1.0 | 0.86 | 0.75 | 4.61 |
| 1 | Claude Haiku | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 | Claude Opus | 1.0 (1.72x) | 0.93 (3.13x) | 0.75 (6.76x) | 1.0 (1.58x) | 1.0 (53x) | 4.68 |
| 2 | Claude Haiku | 0.72 (1.17x) | 0.89 (2.97x) | 0 (4.15x) | 0.99 (1.54x) | 0.71 (42x) | 3.31 |

The two runs found harness flaws that were then fixed. In run 1, Haiku changed the apps without experiments or verdicts once its profiler failed. In run 2, Haiku's CMake verdict could not be accepted because the mechanism metric could not be read from callgrind. Records, including every mission's `.perf` directory, are in `../runs/2026-12-17-real/`. The GPU cases have not had an agent run yet.

## Improving a harness with this benchmark

A harness that is tuned on these cases can learn their answers instead of the work. Three rules keep improvement honest:

1. **The harness never holds an answer.** `tests/test_no_case_leak.py` fails if the harness's agents, skills, rules, spec, commands or scripts contain a case id, a case's title or brief, or the words of a case's cause or fix (for example `OPENBLAS_NUM_THREADS` or `TCP_NODELAY`). The aiperf harness solved the CPU cases without any of those words in it. Book knowledge the harness had before the cases existed is allowed, such as DataLoader workers or torch.compile. A case whose answer is ever added to the harness must be marked `"seen": true`, which takes it out of the headline score.
2. **Fixes are general.** A failure on a case is fixed by changing the method or a tool so it works for any workload. Examples from the runs so far: no change outside an experiment that ends in a verdict; mechanism metrics read from callgrind; a rerun must use a fresh measurement. A fix is never a hint about the case.
3. **Fixes are checked on cases they did not come from.** A fix found on one group of cases (for example the GPU cases) is promoted only if the other group (the CPU cases) does not get worse, with both a large and a small model. The agents run from a copy of the harness that holds no answer key (`dev/setup_missions.py` builds it, along with the missions and prompts). Each run starts in new folders, because Claude Code keeps memory per folder and would carry notes from one run into the next.

## Adding a case

A new case must:

- be a problem real deployments have today: a default, a common configuration, or an upstream issue reproduced at a pinned version before its fix. A planted bug does not qualify.
- cite the book section and at least one public `https://` source (an issue, a vendor doc, a post-mortem).
- produce a last output line that covers all of the app's work. Agents will skip work the check cannot see.
- have a brief written as a user would write it, without the cause's name (`tests/test_real.py` checks a list of giveaway words).
- include a reference fix in `solutions/<id>/` and a reference speedup measured with `score --reference`.
- pass `python3 -m unittest tests.test_real`.

## Limitations

- Ten cases are enough to find failures, not to rank close systems. The scores carry noise of a few percent.
- Speedups depend on hardware. Compare systems on the same machine, or use `--measure-reference`.
- The cases are single-machine. Multi-GPU, multi-node and inference-engine cases (vLLM) are not written yet.
- The answer key is in this repository. A held-out set, scored privately, is needed before results are published.

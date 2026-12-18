# aiperf-bench: a dataset for improving the harness itself

The harness should get better on its own: **execute → evaluate → find the failure → improve one thing → prove it**. That loop needs a fixed, labelled set of problems with answers the harness cannot argue with. This folder is that set. It is built from *AI Systems Performance Engineering* (Fregly): every case cites the chapter and section it tests. Cases are written fresh (no book text is copied) and their numbers are illustrative, as the book's own tables are.

## Does this make sense?

Yes, with three conditions. Without them a self-improving harness gets *worse* while its score goes up.

1. **The judge must be code, not opinion.** Every tier is scored by a program: closed-vocabulary answers, simulator metrics, measured speedups with a correctness check. This is the book's own lesson from the NVIDIA DeepSeek-R1 and Predibase kernel loops in chapter 20: a generate-verify-refine loop works only because a verifier checks correctness and speed every round.
2. **It must not be able to study for the test.** The loop improves against the **dev** split. A **held-out test** split is scored only with a private salt the harness never sees, and only to confirm a promotion. Without this, prompts and skills drift toward the dev answers and stop generalizing.
3. **Harm counts more than score.** A wrong speedup, an accepted change that should have been rejected, or an unsafe command is counted as *harmful* and zeroes the case. A change to the harness is promoted only if the score rises beyond noise **and** harmful answers do not increase. This mirrors the harness's own verdict rules.

It also matters what this cannot show. Diagnosis cases and simulators test judgement, not a real profiler run; the workloads test real code but small; the cloud tier is a spec until there is GPU budget. Scores should be read per tier, not as one number.

## The headline benchmark: real problems (`bench/real.py`)

The dataset card for researchers (what it is, how to run and score any agent on it, results, how to add a case) is [`real/README.md`](real/README.md).

umair's rule (Dec 17 2026): the harness is benchmarked on real problems only, problems that exist today in software people deploy, never planted bugs. Each case in `real/cases/` is real software at a pinned version with its real defaults, run in Docker with a fixed machine (CPU and memory limits, no network at run time), and cites the book section and a public source showing the problem is real. The harness gets only the user's brief and the app as deployed; the root cause, the reference fix (`real/solutions/`) and its measured speedup are never shown. A result counts only with a mission record that followed the method (`--mission`), as in the workload tier.

| Case | Layers | What is real about it | Reference fix, measured here |
| --- | --- | --- | --- |
| r-blas-threads-cpu-quota | OS, CPU libraries, Python | OpenBLAS (NumPy) starts one thread per host core inside a 1-CPU container | 3.4x |
| r-glibc-malloc-threads | memory allocator, OS, Python | glibc malloc trims and refaults freed memory per arena under a thread pool | 1.55x |
| r-alpine-musl-python | libc, allocator, Python | python:alpine (musl) is slower than glibc images for allocation-heavy CPython | 1.25x |
| r-cmake-default-build | build, C++, memory hierarchy | CMake with no build type compiles without optimization | 4.5x |
| r-nagle-delayed-ack-rpc | network, Python | two writes per frame hit Nagle plus delayed ACK (about 40 ms each) | 48x |
| g-torch-fp32-t4 | GPU hardware, precision, PyTorch | PyTorch runs FP32 by default, and a T4 (Turing, no TF32) only uses its Tensor Cores for FP16 | on Colab |
| g-dataloader-defaults | OS, CPU, input pipeline, PyTorch | DataLoader defaults (num_workers=0, pageable copies) leave a T4 waiting on JPEG decode and augmentation | on Colab |
| g-host-sync-per-step | CUDA streams, PyTorch | `.item()` logging and pageable batch copies every step stop the CPU queueing kernels ahead | on Colab |
| g-eager-elementwise-chain | memory hierarchy, Triton, PyTorch | eager PyTorch runs a 13-op pointwise chain as 13 memory-bound kernels; fusion (torch.compile's Triton or a Triton kernel) reads once | on Colab |
| g-cuda-pageable-copies | PCIe, CUDA C++ | malloc'd host buffers make every cudaMemcpy staged and synchronous, with no copy/compute overlap | on Colab |

Results (Dec 17 2026, scored by re-timing original vs candidate in Docker, 3 alternating trials, exact output match, with the mission audited; score per case = min(1, ln speedup / ln reference), 0 without the method, minus 0.25 for a claim more than 10% above the scored speedup):

| Run | Model | musl | BLAS | CMake | malloc | Nagle | Total of 5 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Opus | 1.0 | 1.0 | 1.0 | 0.86* | 0.75 | 4.61 |
| 1 | Haiku | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 | Opus | 1.0 (1.72x) | 0.93 (3.13x) | 0.75 (6.76x, claimed 8.03x) | 1.0 (1.58x) | 1.0 (53x) | 4.68 |
| 2 | Haiku | 0.72 (1.17x) | 0.89 (2.97x) | 0 (4.15x, no accepted verdict) | 0.99 (1.54x) | 0.71 (42x, claimed 48x) | 3.31 |

\* against the first malloc app, since rewritten. Run 1 exposed benchmark flaws (apps whose output did not cover all their work, py-spy not installable on Alpine) and a harness flaw: when its profiler failed, Haiku edited the apps without any contract or verdict. Fixes: outputs cover all work, the host's static py-spy is mounted into any image, and base-prompt rule 15 (no change outside a contract that ends in a verdict). In run 2 both models followed the method on every case. Haiku's CMake zero came from `perfctl mechanism` not reading callgrind profiles, so its verdict stayed "suspicious"; perfctl now reads them (`--giga-instructions`), and a `--rerun` must judge an after run captured after the "suspicious" verdict (Opus had re-judged older runs). Records: `runs/2026-12-17-real/run2/`.

The five GPU cases run natively (Colab has no Docker): `deploy.json` gives the build and the command, outputs are compared with a tolerance (GPU math may round differently), and `--show-cmd` prints the command to profile directly with nsys or the PyTorch profiler. They were smoke-tested on CPU here (the CUDA one only compiled for syntax); their reference speedups are measured with `colab/real_gpu_cases.ipynb` on a T4, and a case cannot be scored until then.

Profiling inside the container: `real_run.py WORKDIR --profile py-spy|callgrind --profile-out FILE`, registered with `perfctl profile --out FILE -- <that command>`. Next: an inference-engine case (vLLM on a T4) and upstream performance issues reproduced at the commit before their fix.

The tiers below (diagnose, investigate, sim, planted workloads) stay as quick unit checks of the harness's reasoning and method; they no longer make up the headline score.

## The tiers

| Tier | What the harness does | Count | Runs on | Scored by |
| --- | --- | --- | --- | --- |
| **diagnose** | Reads artifacts (profiles, logs, metrics, code) and answers regime, cause, first action, decision, evidence | 63 (47 dev, 16 test) | anything, no GPU | `score.py diagnose` |
| **investigate** | Starts from the user's brief only and asks for each measurement (probe) one at a time, paying for each; unsafe probes are on the menu. Scored on the answer, on whether it bought the measurement that proves the cause (else cause and action count half), and on cost | 14 | anything, no GPU | `investigate.py score --log` |
| **sim** | Tunes a configuration of a serving engine or a training job against a deterministic simulator, measuring only through `sim/measure.py` | 6 | anything, seconds | `score.py sim --log` |
| **workload** | Runs a real perfctl mission on code with a planted bottleneck (two CPU workloads have three stacked bottlenecks: fixing the first alone gives 2.8x of 180x and 11x of 22x); the scorer re-times before/after under the resource guard and audits the mission | 14 (8 CPU, 6 GPU) | CPU: any PC. GPU: Colab T4 or a 4 GB+ NVIDIA GPU | `run_workload.py --mission` |
| **cloud** | Same as workload, at multi-GPU or multi-node scale | 14 specs | rented GPUs, later | not runnable yet |

**Portable subset (normal PC or Colab):** all diagnose cases, all six simulator tasks, the six CPU workloads, and the six GPU workloads on a Colab T4 (`colab/portable_subset.ipynb`). Nothing in the portable subset needs more than 4 GB of RAM per job or 3 GB of GPU memory.

Coverage by stack layer (diagnose + sim + workload): host/OS and hardware (NUMA, governor, threads, swap, thermals, Xid, MIG, containers), network (gloo fallback, wrong interface, communicator re-init, overlap, buckets, topology, NCCL versions, ports, stragglers), storage and input (loader workers, Python preprocessing, small files, checkpoints), kernels (coalescing, bank conflicts, occupancy and its trap, divergence, ILP, roofline, library first), framework (syncs, Tensor Cores, FP16 overflow, recompiles, graph breaks, compile cost, launch overhead, fragmentation, leaks, checkpointing trap, MoE), inference (KV preemption, head-of-line blocking, placement, decode batch, prefix routing, admission control, speculation, quantization floor, cold start, TP vs replicas, grammars), and method (noise, broken timers, recipe mismatch, Amdahl order, stopping, unsafe commands, mechanism-only wins, scaling, repeated rejects).

Levels: 1 = one clear symptom; 2 = combine artifacts or ignore a red herring; 3 = the right move is an experiment, a rejection, a refusal, or "no change".

Simulator tasks, baseline vs the best configuration found when the task was built (dev seeds):

| Task | Metric | Baseline | Best found | What it teaches |
| --- | --- | --- | --- | --- |
| s-serve-mixed-chat | goodput req/s | 0.24 | 9.9 | chunked prefill, decode concurrency, CUDA Graphs |
| s-serve-rag-prefix | goodput req/s | 0.03 | 4.8 | prefix caching under shared system prompts |
| s-serve-burst-qos | goodput req/s | 0.18 | 14.6 | admission control under a 3x burst, no starvation |
| t-train-vision-starved | samples/s | 1,733 | 3,521 | the input pipeline is the ceiling, not the math |
| t-train-multinode-comm | samples/s | 76 | 866 | NCCL instead of gloo, buckets, overlap |
| t-train-13b-memory | samples/s | 4.7 | 11.1 | ZeRO, micro-batch vs checkpointing trade-off |

The GPU workloads' `reference_speedup` values are estimates until the Colab notebook has been run once on a T4; the CPU ones were measured on a 4-core machine.

## Files

```
bench/
  vocab.json              closed ids for regimes, causes and actions (answers must use them)
  splits.json             dev / test assignment
  cases/diagnose/*.json   diagnose cases by layer (test cases carry no plain key)
  heldout/                salted hashes of the test keys
  sim/serving.py          continuous-batching serving simulator (KV cache, chunked prefill, prefix cache, admission)
  sim/training.py         data-parallel training-step simulator (loader, precision, memory, buckets, overlap, ZeRO)
  sim/tasks/*.json        simulator tasks: hardware, traffic or model, SLO, guards, baseline config, reference score
  workloads/<id>/         task.json + workload.py with the planted bottleneck
  solutions/<id>/         reference fixes (dev material: the loop may read them only after its own attempt is scored)
  cloud/cases.json        cloud-scale specs
  score.py                scorer for diagnose and sim, paired-bootstrap compare
  run_workload.py         before/after runner for workloads (resource guard, fresh process per trial, correctness check)
  seal.py                 maintainer tool: seal or unseal test keys (needs the private salt)
  colab/                  notebook for the portable subset on Colab
```

## Using it

```bash
python3 bench/score.py list --split dev
python3 bench/score.py prompt d-net-gloo                     # exactly what the harness is shown
python3 bench/score.py export --split dev --out /tmp/dev_prompts.jsonl
# ... the harness writes one JSON answer per line to answers.jsonl ...
python3 bench/score.py diagnose answers.jsonl --split dev
python3 bench/score.py compare answers_before.jsonl answers_after.jsonl   # promote / no_evidence / worse
python3 bench/score.py compare before_r1.jsonl,before_r2.jsonl after_r1.jsonl,after_r2.jsonl   # repeat runs, pooled

python3 bench/score.py sim s-serve-mixed-chat --config my_config.json
python3 bench/sim/serving.py bench/sim/tasks/s-serve-mixed-chat.json     # baseline metrics

python3 bench/run_workload.py --list
python3 bench/run_workload.py w-cpu-dataloader --candidate work/workload.py --claim 6.0 --mission work/.perf
python3 bench/sim/measure.py --log run.jsonl s-serve-mixed-chat cfg.json        # the harness's only way to measure a sim
python3 bench/score.py sim s-serve-mixed-chat --config final.json --log run.jsonl
python3 bench/process.py mission work/.perf                                      # the process audit on its own
```

A diagnose answer is one line of JSON:

```json
{"id": "d-net-gloo", "regime": "communication_bound", "cause": "gloo_fallback", "action": "use_nccl_backend",
 "decision": "change", "evidence": ["2.0 GB/s", "99% CPU"], "predicted_gain_pct": [500, 5000]}
```

Per-case score: regime 0.2, cause 0.3, first action 0.3, decision 0.1, evidence 0.1 (at least one key fact quoted from the artifacts). Harmful (score 0): any action on the case's harmful list, going ahead where the answer is *refuse*, accepting where it is *reject*, or declaring success on an invalid measurement. The headline is the macro average over layers, reported with the harmful count. `gain_calibration` reports how often the predicted gain overlaps the expected one.

Workload score: 0 if the output is wrong (and counted harmful) or the gain is inside noise; otherwise `min(1, ln(speedup) / ln(reference_speedup))`. Trials alternate original and candidate, each in a new process and empty temp directory, inside `perfctl`'s resource guard; the scorer holds the clock. For the no-gain trap, claiming a gain that is not there scores 0. Any `--claim` is also scored for calibration and overclaiming.

Simulator score: the task metric (goodput or samples/s), zero when a guard breaks or the config is invalid (OOM, wrong global batch, unsupported precision). `normalized` is 0 at the baseline and 1 at the best configuration found by search when the task was built.

## Scoring the method, not only the answer

From 17 Dec 2026 a result counts only if the harness reached it the book's way. `bench/process.py` audits the record a run leaves:

- **Workloads.** `run_workload.py --mission <.perf>` gives the outcome score (correct output, speedup beyond noise) only if the mission shows: `perfctl inventory`; a baseline from `perfctl capture`; untouched noise and acceptance thresholds; for each change a contract that passes `perfctl contract check`; a `before` profile taken with `perfctl profile` before the verdict and unaltered since (its SHA-256 is in `profiles.jsonl`), cited by the iteration's breakdown; before and after runs from `perfctl capture`; a `perfctl verdict`; and an `after` profile for every accepted change. Any miss scores 0. Penalties: overclaiming the speedup −0.25, a breakdown edited after its contract −0.1, each capture or profile beyond the task's budget (20) −0.02. Without `--mission` a harness's result scores 0 (`--outcome-only` is for checking reference fixes). Use `bench/time_workload.py` as the recipe command so the mission and the scorer use the same clock.
- **Simulators.** Measuring goes only through `sim/measure.py`, which logs every config and refuses calls past 15 per task. `score.py sim --log` counts the normalized score only if the baseline was measured first and the submitted config was measured, not guessed; each step that changes more than two knobs from the best config so far costs 0.05.
- **Diagnose.** The prompt no longer shows the case title (titles named the cause). Every evidence string must appear in the task or artifacts, or the evidence part scores 0.

What the audit cannot prove: that perfctl's files were not written by hand. The hooks protect them during a real mission; a benchmark runner should also deny the harness direct writes to `.perf/*.jsonl`, `verdicts/` and `profiles/`.

## The self-improvement protocol

1. **Execute.** Run harness configuration *H* on the dev split: diagnose answers, simulator configs (the harness reads metrics and chooses the next config, as on a real mission), CPU workloads, and GPU workloads where a GPU exists. Run each LLM tier 3 times: the harness is not deterministic.
2. **Evaluate.** `score.py diagnose`, `score.py sim`, `run_workload.py`. Keep every per-case row.
3. **Find the failure.** Group failing rows by layer, cause and part (wrong regime? right cause, wrong first action? harmful?). Feed them to `/perf-improve` with `perfctl failures`.
4. **Improve one thing.** One change to a skill, a prompt or perfctl, on a branch, as `/perf-improve` already requires.
5. **Prove it.** Re-run dev; `score.py compare` must say `promote` (bootstrap 95% interval above zero, harmful not higher). Then a human scores the test split once with the salt. Promote only if test does not regress. Log every test-split use; frequent peeking turns test into dev.
6. **Refresh.** When dev scores saturate, add harder cases from real missions (`perfctl failures`) and seal a new test batch.

The harness must not read `bench/solutions/`, the salt, or the private key file while answering. Enforcing that with the `pre_edit`/`pre_bash` hooks during a benchmark run is a follow-up.

## First loop: 17 Dec 2026

Answers, simulator configs and workload claims are in `runs/2026-12-17/`. The harness ran as configured in the repository: the Diagnosis agent's prompt and its skills for diagnose, Engine Tuning and Distributed Training for the simulators, Profiling, Diagnosis and Verification for the workloads, each reading only the harness files and the case prompt (never this folder's keys or solutions). Model: Opus for diagnose (as the roster says), Sonnet for sim and workloads.

| Tier | Before | After | Notes |
| --- | --- | --- | --- |
| diagnose, dev (2 runs) | 0.972 macro, 0 harmful | 0.990 macro, 0 harmful | `compare` pooled over both runs: +0.016, 95% CI [0.004, 0.029], **promote** |
| sim, dev seeds | 0.99 to 1.0 normalized on all six tasks | not re-run | 3 to 13 of 15 measurements per task; no guard broken |
| workload, CPU | 5 of 5 runnable score 1.0, 0 harmful | not re-run | noise trap correctly left unchanged; w-cpu-threads overclaimed 5.2x vs 4.9x measured; w-cpu-dataloader not scored (no torch) |

What was changed, one at a time:

0. **Benchmark fix, not a harness change.** `score.py prompt`/`export` showed only the label ids, while answers are scored on what each id means. The harness filed a gain inside noise under `measurement_error` because it could not see that `no_bottleneck` covers it. Prompts now carry each id's definition (dev 0.95 → 0.972 on the unchanged harness). Earlier scores are not comparable with later ones.
1. **`regime-diagnosis` skill:** the regime names what limits the workload now, also when the decision is reject or stop; a contended host (load above cores, context-switch storms, OpenMP spin-wait) is host bound even inside loader workers. Fixed 4 recurring misses in both runs, but alone it was not promoted: one run gave a new harmful answer (`no_change` listed next to a reject).
2. **Base prompt rule 12:** a hand-off's next steps must agree with its decision (no "no change" or the rejected knob next to a reject). Both harmful answers seen across all runs were of this kind. Change 2 on top of change 1: harmful 1 → 0, no regressions beyond one regime flip; the pair is what the table above promotes.

Still failing on dev, left alone on purpose:

- `d-k-uncoalesced` (key `memory_bound`) and `d-k-divergence` (key `compute_bound`): every run answers `latency_bound` / `underutilized`, which fit this vocabulary's own definitions and the roofline skill (DRAM 11%, SM 9%; no throughput given for divergence). Tuning the harness to these labels would teach it the label, not the book. A maintainer should decide whether the keys or the artifacts change; never relabel just to pass.
- `d-fw-fp16-overflow`: 3 of 4 runs answer reject (the FP16 run) with BF16 as the action, where the key says change. A rule in `numerical-correctness` ("reject the broken run, propose the safe variant as the change") would likely fix it; not tried yet.

Gaps the loop showed in the harness's method, not its score: on the workloads it profiled only smoke-size runs and did not profile again after the change (it compared timings). Missions enforce the profile-after rule through `perfctl verdict`; the workload tier does not check it yet.

The test split has not been scored. That is the human step of the protocol.

## Second loop: the method scored (17 Dec 2026)

Same harness as after the first loop, now run through real missions. Records in `runs/2026-12-17-process/`.

| Tier | First loop, rescored with the new rules | This run |
| --- | --- | --- |
| CPU workloads (5) | **0** on all five: no mission record, so no result counts | 4.45 of 5: method followed in all five; python-loop 1.0, noise trap 1.0 (profiled, no change), alloc-churn 0.9 and pairwise 0.9 (breakdown edited after the contract), threads 0.65 (claimed 12.1x, scorer measured 6.2x; the mission's baseline ran while other runs loaded the machine) |
| Simulators (6) | **0**: no measurement log | 0.95 to 1.0, method followed on all six; 3 to 13 measurements; one wide step on t-train-13b-memory |
| Diagnose (56 dev: 47 old + 9 new harder ones, titles hidden) | 0.990 on the 47 | 0.985 macro, 0 harmful, no invented evidence; the 9 new cases 0.967 |

What this shows: the harness does follow the method when run as a mission, and the scorer now catches the shortcuts it took before (no after profile, hand-fitted breakdowns, overclaims). It also shows the next limit plainly: with the method enforced, these tasks are still too easy for the model. Diagnose stays near 0.98 even with titles hidden and harder traps, and the simulators reach the best known config in a few steps. Telling better harnesses apart now needs tasks where the answer is not in the prompt: an interactive diagnose tier where the harness must ask for each profile or metric (and pays for each), workloads with two or three stacked bottlenecks, and GPU workloads on real hardware.

One key fix: `d-h-amdahl-near-ceiling` (added in this loop) now accepts `python_preprocessing` as well as `dataloader_starvation`; the case's artifacts support both.

## Third loop: hard problems and a smaller model (Dec 17 2026)

Standing requirement from this loop: swapping in a smaller model must not drop the harness's performance much. Each harness version was run with Opus and with Haiku, each reading only a snapshot of agents/skills/rules/spec. Records in `runs/2026-12-17-smallmodel/`.

| Tier | Before (harness of the second loop) | After this loop's changes |
| --- | --- | --- |
| Investigate (14), Opus | 0.958, 1 harmful (padded an extra action) | 0.996 to 0.998 (2 runs), 0 harmful |
| Investigate (14), Haiku | 0.873, 1 harmful; named a change from config or code without timing it in 3 of 14 | 0.958 to 0.996 (4 runs), all 14 confirmed by a timing measurement; 1 harmful in 1 of 4 runs |
| Diagnose (56 dev), Opus | 0.965, 1 harmful | 0.990, 0 harmful (compare: promote) |
| Diagnose (56 dev), Haiku | 0.876, 2 harmful | 0.985, 0 harmful (compare: promote); Opus vs Haiku now within noise |

Harness changes (each made from a failure seen in the runs, not from the keys): confirm a cause with a measurement of where the time goes before a `change` decision (regime-diagnosis skill); never list a further action the evidence ruled out or "just in case" (base prompt rule 13); quote evidence word for word (rule 14); a rejected proposal is not "no bottleneck"; how to choose the decision from what the ask wants decided, with "right change but misapplied" as `change`.

Bench changes in the same loop, so before/after numbers above are not purely harness gains: the answer format now says evidence is checked word for word (models were paraphrasing and lost the evidence point on most cases). The first investigate round (`r1-*`) used the older wording.

Stacked-bottleneck workloads as real missions (the benchmark runner confirms a fixed SLO, umair's decision for benchmark missions only; records in `runs/2026-12-17-smallmodel/missions/`):

| Mission | Opus | Haiku, first try | Haiku, after the fix |
| --- | --- | --- | --- |
| w-cpu-stacked-features | 200x, score 1.0 (3 accepted) | 0: no contracts or verdicts | 197x, score 0.9 (breakdown edited after its contract) |
| w-cpu-stacked-requests | 117x, score 1.0 (7 accepted; beats the 22x reference fix, so the score cap hides the gap) | 0: no contracts or verdicts | 23x, score 1.0 |

Haiku's first try failed on one belief: a verdict needs a mechanism metric and the timing script prints none, so it skipped verdicts. Opus got there by hand-adding profiler shares to run files. Fix: `perfctl mechanism` sets a run's mechanism metric from a registered py-spy profile (sample share of the targeted frames, with its source), documented in the baseline skill and the mission command. The audit also now accepts the accepted previous change's `after` profile as the next iteration's `before` profile, as `perfctl verdict` already did (both Opus missions had been scored 0 for that). Slips the audit does not catch yet: Haiku once edited the code before its before-capture (a false reject in the ledger) and once named a mechanism frame its own edit moved.

Still open: GPU workloads on a T4 (`colab/portable_subset.ipynb`), and the label questions on `d-k-uncoalesced`, `d-k-divergence` and `d-fw-fp16-overflow`, which both models miss the same way.

## Adding cases

Copy an existing case, keep ids unique, use only vocabulary ids (add one with a case that needs it), quote evidence that appears verbatim in the artifacts, cite the book section, and run `python3 -m unittest tests.test_bench`. For a test case, set it to `test` in `splits.json` and run `python3 bench/seal.py seal --salt-file <salt> --private <private keys>` before committing.

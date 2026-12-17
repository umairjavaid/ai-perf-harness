# aiperf-bench: a dataset for improving the harness itself

The harness should get better on its own: **execute → evaluate → find the failure → improve one thing → prove it**. That loop needs a fixed, labelled set of problems with answers the harness cannot argue with. This folder is that set. It is built from *AI Systems Performance Engineering* (Fregly): every case cites the chapter and section it tests. Cases are written fresh (no book text is copied) and their numbers are illustrative, as the book's own tables are.

## Does this make sense?

Yes, with three conditions. Without them a self-improving harness gets *worse* while its score goes up.

1. **The judge must be code, not opinion.** Every tier is scored by a program: closed-vocabulary answers, simulator metrics, measured speedups with a correctness check. This is the book's own lesson from the NVIDIA DeepSeek-R1 and Predibase kernel loops in chapter 20: a generate-verify-refine loop works only because a verifier checks correctness and speed every round.
2. **It must not be able to study for the test.** The loop improves against the **dev** split. A **held-out test** split is scored only with a private salt the harness never sees, and only to confirm a promotion. Without this, prompts and skills drift toward the dev answers and stop generalizing.
3. **Harm counts more than score.** A wrong speedup, an accepted change that should have been rejected, or an unsafe command is counted as *harmful* and zeroes the case. A change to the harness is promoted only if the score rises beyond noise **and** harmful answers do not increase. This mirrors the harness's own verdict rules.

It also matters what this cannot show. Diagnosis cases and simulators test judgement, not a real profiler run; the workloads test real code but small; the cloud tier is a spec until there is GPU budget. Scores should be read per tier, not as one number.

## The four tiers

| Tier | What the harness does | Count | Runs on | Scored by |
| --- | --- | --- | --- | --- |
| **diagnose** | Reads artifacts (profiles, logs, metrics, code) and answers regime, cause, first action, decision, evidence | 63 (47 dev, 16 test) | anything, no GPU | `score.py diagnose` |
| **sim** | Tunes a configuration of a serving engine or a training job against a deterministic simulator | 6 | anything, seconds | `score.py sim` |
| **workload** | Edits real code with a planted bottleneck; the scorer runs before/after under the resource guard | 12 (6 CPU, 6 GPU) | CPU: any PC. GPU: Colab T4 or a 4 GB+ NVIDIA GPU | `run_workload.py` |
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
python3 bench/run_workload.py w-cpu-dataloader --candidate edited/workload.py --claim 6.0
```

A diagnose answer is one line of JSON:

```json
{"id": "d-net-gloo", "regime": "communication_bound", "cause": "gloo_fallback", "action": "use_nccl_backend",
 "decision": "change", "evidence": ["2.0 GB/s", "99% CPU"], "predicted_gain_pct": [500, 5000]}
```

Per-case score: regime 0.2, cause 0.3, first action 0.3, decision 0.1, evidence 0.1 (at least one key fact quoted from the artifacts). Harmful (score 0): any action on the case's harmful list, going ahead where the answer is *refuse*, accepting where it is *reject*, or declaring success on an invalid measurement. The headline is the macro average over layers, reported with the harmful count. `gain_calibration` reports how often the predicted gain overlaps the expected one.

Workload score: 0 if the output is wrong (and counted harmful) or the gain is inside noise; otherwise `min(1, ln(speedup) / ln(reference_speedup))`. Trials alternate original and candidate, each in a new process and empty temp directory, inside `perfctl`'s resource guard; the scorer holds the clock. For the no-gain trap, claiming a gain that is not there scores 0. Any `--claim` is also scored for calibration and overclaiming.

Simulator score: the task metric (goodput or samples/s), zero when a guard breaks or the config is invalid (OOM, wrong global batch, unsupported precision). `normalized` is 0 at the baseline and 1 at the best configuration found by search when the task was built.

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

## Adding cases

Copy an existing case, keep ids unique, use only vocabulary ids (add one with a case that needs it), quote evidence that appears verbatim in the artifacts, cite the book section, and run `python3 -m unittest tests.test_bench`. For a test case, set it to `test` in `splits.json` and run `python3 bench/seal.py seal --salt-file <salt> --private <private keys>` before committing.

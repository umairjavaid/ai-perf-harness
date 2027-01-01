# Validation evidence

What has been shown on real systems, and what has not. Every performance claim the project makes must point to a row here with its before and after evidence. Nothing is "production validated" without a row.

Last reviewed: 2026-12-31.

## Summary

| Area | Status | Evidence |
| --- | --- | --- |
| Deterministic engine (contracts, verdicts, gates, stop rules) | Tested | Local run on 2027-01-02, Python 3.10: 1,235 tests passed, 3 opt-in Docker tests skipped (`tests/run_parallel.py --workers 4`). Of 797 labelled eval cases, 794 passed with 3 documented gaps and 0 regressions against `evals/baseline.json`. Prior audit contracts and mutants passed on Python 3.9 and 3.12 |
| End-to-end mission on CPU workloads in Docker | Shown | 5 real-problem cases, independently re-measured (below) |
| Scripted mission on a small Python program, CPU | Shown | `examples/first_run/RESULT.md`: 5.66 s to 0.51 s with identical output, timed again without perfctl. The waste was planted and the changes written beforehand |
| Scripted mission on a small PyTorch text generator, CPU | Shown | `examples/pytorch_text/RESULT.md`: 7.05 s to 1.88 s with identical output, timed again without perfctl. The changes were written beforehand, so it says nothing about what Claude finds |
| Install and uninstall in an empty home folder | Tested | `tests/test_release.py` covers manual install and removal, standalone updates from a local Git remote, relative paths and preserving existing launchers. The plugin by hand with Claude Code 2.1.358 and a stand-in model: hooks load, `sudo` is refused, nothing is loaded after the uninstall |
| Codex and Cursor adapters (`scripts/install_client.py`) | **Not validated** | `tests/test_client_install.py`; by hand the real Codex 0.180.0 with a stand-in model: `confirm-slo`, `sudo`, `kubectl delete`, `vllm serve` and a patch to `.perf/baseline.json` were refused, plain commands and an edit of the program ran, and a scripted light mission went from `start` to `close` inside its sandbox. No real model, and nothing in Cursor |
| Laptop GPU | Shown, small | RTX 3050 6 GB: blind end-to-end light mission on an unseen 25M-parameter PyTorch training loop (`20.14 s` to `7.03 s` closing in-turn, `2.86x`, loss within +1.2% of 5% bar; PyTorch profiler + `perfctl goodput` 91.99% to 99.14% GPU active; 5 versions kept, 1 regressive version cleanly reverted); earlier vLLM check and GPU case drafts |
| Colab T4 | Shown, single-GPU | Tesla T4 15 GB (CUDA 13.0): blind end-to-end light mission on an unseen CUDA C++ kernel (`2.07 s` to `0.97 s` closing in-turn, `2.14x`, exact checksum, 95.1% of measured T4 D2D bandwidth; `perfctl profile --tool nsys` + `perfctl goodput` before and after); scripted `perfctl` + `nsys` + `goodput` PyTorch training mission (`22.07 s` to `9.08 s`, `2.43x`, identical output); 3 unseen GPU benchmark workloads calibrated (CUDA C++ `1.80x`, PyTorch training `2.51x`, vLLM serving `3.36x`) |
| Blind cross-agent self-evaluations (`5ab8bf8`, 2026-12-31) | Shown (3 missions) | 3 fresh blind Google Antigravity agents following `perfctl` end-to-end on unseen workloads with zero stop-the-launch faults: local CPU multiprocessing (`2.98 s` to `0.307 s`, `9.7x` closing in-turn, exact bytes, 1 marginal version reverted), Colab T4 CUDA C++ (`2.14x` closing in-turn), local RTX 3050 PyTorch training (`2.86x` closing in-turn). Surfaced 5 UX/parser issues fixed in PR #71. Live Claude Code sessions on `v0.3.0-beta.1` are still pending |
| Simulated benchmark (aiperf-bench v2, 1000 cases) | Built, not run | no model runs yet; draft PR 1 there adds the agent-team experiment |
| Datacenter GPU (A100 or H100 class) | **Not validated** | no run |
| Multi-GPU training | **Not validated** | no run on more than one GPU |
| Multi-node | **Not validated** | `cluster` platform implemented (srun inside your allocation, Kubernetes Job manifest, fake local nodes); tested on fake local nodes only |
| vLLM or SGLang on datacenter GPU | **Not validated** | |
| Data-pipeline-bound training on GPU | **Not validated** | shown only with synthetic numbers (`examples/demo_mission.py`) |
| Kubernetes | **Not validated** | changes are human-approved commands only |
| Edge devices (Jetson over ssh, Android over adb) through the `edge-remote` platform | **Not validated** | implemented and tested on recorded tegrastats, dumpsys, trtexec and TFLite output; no device run |
| AMD GPUs through the `amd-local` platform | **Not validated** | implemented and tested on recorded rocm-smi and rocprofv3 output; no AMD GPU run |
| Hybrid candidate search, do-not-try list, Nsight Compute labels, shape coverage (flags, off by default) | **Not validated** | unit tests on fakes and recorded `ncu` CSV, simulated A/B with pre-registered rules (search: 57% fewer timed runs, best found 97% vs 92% (seed 0, after the predict arm was added; 58% and 99% vs 93% before); do-not-try warn: 97% fewer repeated dead ends for 0.7 points of gain, block lost 3.9 points); no GPU run |
| Token-distribution guard and policy-code search (flags, off by default) | **Not validated** | unit tests on synthetic log probabilities and a fake replay; simulated A/B: the benchmark alone missed 89% of damaged changes, the guard caught 84% of those with no false rejects; no real model run |
| Model-type layer (detection, per-type agents and checks, Triton/TorchServe/ONNX Runtime recipes; flag `model_types` off by default) | **Not validated** | unit tests and 22 eval cases on fixture projects; `bench_http.py` run only against a local stand-in server; no real Triton, TorchServe or ONNX Runtime deployment, no real classifier, recommender or diffusion mission |
| Pointer to `/perf` for plain-words requests, and the first-edit stop (flag `mission_gate`, off by default) | **Not validated** | one real session with an earlier version ignored the harness; the fix is tested with unit tests, 49 labelled requests and a check that Claude Code delivers the note to the model; no model run yet |
| Fixes from the first real `/perf` session (help on human-only commands, refusal wording, reminder to check for the confirmation, recipe help and errors, shorter text) | **Not validated** | unit tests and labelled gate cases; text added to every request, measured on what Claude Code sends: 26,700 to 18,400 characters as a plugin, 48,200 to 28,100 with a manual install; no model run yet |
| Fixes from the first session that reached an accept, and from walking a mission without a model (one command per stage, accepted changes kept in place, a new mission after a finished one) | **Not validated** | `tests/test_walkthrough.py` runs goal to report on a small CPU program with a real profiler; that session, on an earlier version, used 79 calls and 7.9 million tokens; no model run on this version yet |
| Fixes from the first session on the version of PR 23 (invalid contracts open nothing, goal and workload checks, quieter Stop hook, fewer agents in a quick mission) | **Not validated** | unit tests and labelled cases; that session made its test app 2.65x faster with the right output, for 4.8 million tokens against 0.7 million for plain Claude Code; no model run on this version yet |
| Light route (`perfctl start`, `check`, `close`; default of `/perf` on one machine) | **Not validated** | `tests/test_light.py` runs whole missions on small programs through the hooks, without a model; labelled cases for keeping or dropping a version. Earlier versions were used in real sessions on two small known apps and were slower than plain Claude Code there (2.65x against 3.96x, 6.1x against 9.1x; D-014). Nothing shows yet that the current version closes that gap |
| Doubts about a gain, a second input, one round in turn for a clear gain, the user's own edits kept (D-031) | **Not validated** | `tests/test_false_gains.py`, `tests/test_ownership.py`, labelled cases in `evals/cases/doubt.json` and mutants of the audit; small programs through the hooks, no model. How often a real session is asked without need is not known |
| Automatic undo and output comparison | Used in real sessions on local programs; not reliable on systems reached only through commands | unit tests and eval cases, and the records of 42 sessions with full AIPERF (2026-12-26 to 28, one laptop, five development versions; 34 sessions had a judged version). In 9, `perfctl` compared the outputs itself; in 22 it read a yes or no from the test's own measuring script; in 3 simulated ones no answer was compared. Every check passed, so no session shows a wrong answer being caught. In 9 sessions it put program files back, 11 times, right each time. In 2 simulated ones it wrongly put back Claude's own session files and did not restore the system |
| `capture-pair` and `try` (team route) | Tested, not used in a real mission yet | unit tests; `capture-pair` against drift only in simulation (`evals/ab_pairs.py`) |
| Scenario cards and general method (`perfctl scenario`) | **Not validated** | 56 cards checked for structure only (`tests/test_scenarios.py`); no session has used one. [SCENARIOS.md](SCENARIOS.md) says for each scenario whether that kind of problem was ever solved in a real session (7), has only tested code (15) or neither (34) |
| LoRA, structured output, RL post-training, EFA, Trainium, Gaudi, agents and retrieval, CPU LLM serving (skills only) | **Not validated** | written from public documentation; no platform adapter for Trainium or Gaudi |
| TPU (JAX, PyTorch/XLA) through the `tpu-vm` platform | **Not validated** | implemented and tested on recorded `tpu-info`, JAX device list, XProf trace and metrics-report samples; `examples/tpu/` is ready for a free Colab TPU check |

## Against plain Claude Code (round cpu-8-abc, 2026-12-25 and 26)

45 sessions on one laptop CPU with Claude Haiku 5.5: five known programs, three sessions each for plain Claude Code, AIPERF's written knowledge without the engine, and full AIPERF at `9e054aa`. The rules were fixed before the first session, and final versions were timed side by side.

| Compared | Result by the rules | Speed (95% interval) | Tokens | Minutes |
| --- | --- | --- | --- | --- |
| Full AIPERF against plain | no measurable difference | 0.97x (0.91 to 1.03) | 3.6x | 2.3x |
| Knowledge only against plain | inconclusive | 0.61x (0.26 to 1.46) | 2.0x | 1.5x |
| Full AIPERF against knowledge only | inconclusive | 1.59x (0.64 to 3.90) | 1.8x | 1.5x |

What limits it:

- The speed result depends on one plain session that left work out and so counts as no gain. Without that rule it is 0.93x (0.84 to 1.03), inconclusive.
- The middle session counts for each program, which hides two AIPERF sessions that ended with no gain because its own checks stopped them. The fix (PR 47) has not been shown with a model on these programs. One program is still behind, at 0.90x.
- Every answer was right. Work was left out in 1 plain session, 3 with the knowledge only and 0 with AIPERF. Three AIPERF sessions claimed clearly more than was measured, none of the plain ones did. These are small counts, not proven differences.
- AIPERF was developed on these programs, so the round says little about new ones. No session called an agent. The release candidate is a later version.
- The review was meant to be blind, but the reviewers, also Claude, could tell the configuration in 42 of 45 sessions. No person has checked them.

## CPU real-problem tier (aiperf-bench `v1/bench/real`, 2026-12-18 re-check)

Speedup is the benchmark's own re-measurement (3 trials), not the agent's claim. Model: Opus. The names stay out of this page, because they give away the cause. None harmful; all significant against noise.

| Case | Measured speedup | Agent's claimed speedup |
| --- | --- | --- |
| case 1 | 1.43x | 1.43x |
| case 2 | 2.92x | 3.63x |
| case 3 | 5.18x | 6.03x |
| case 4 | 1.59x | 1.59x |
| case 5 | 30.4x | 34.3x |

Records: `aiperf-bench/v1/bench/runs/2026-12-18-recheck/` (also Haiku runs). Claims ran above measurement on 3 of 5 cases, which is why verdicts must come from `perfctl`, not from the agent.

## Required for version 1.0 (P0)

Three missions on datacenter GPUs, each with its full `.perf/` ledger, verdicts, profiles and hardware inventory published:

1. Multi-GPU training job (at least 2 GPUs, one node).
2. vLLM or SGLang inference service.
3. Data-pipeline-bound training job.

## How to add a row

For each mission: hardware inventory (`perfctl --json inventory`), harness commit, model used, recipe and its hash, baseline and final medians with noise, every verdict (accepts and rejects), stop rule that ended it, GPU-hours spent, and a link to the published records. Report rejected and voided changes too.

# Roadmap

Goal: release the standalone open-source optimizer in January 2027. Commercial work is customer discovery only until P0 is done. Order rule (charter Part 5): prove the single-workload engine on real hardware before building anything that runs it at scale.

Last reviewed: 2026-12-24, with the release-readiness PR.

## Milestones

| Milestone | Done when | Items |
| --- | --- | --- |
| M0 Consolidate | `main` equals the tested version; docs and evals baseline current | P0-1, P0-2, P0-3 |
| M1 Safe to hand to strangers | gate gaps closed or documented; automatic rollback; built-in output check | P0-4, P0-5, P0-6 |
| M2 Datacenter evidence | three GPU missions published in [VALIDATION.md](VALIDATION.md) | P0-7, P0-8, P0-9, P0-10 |
| M3 v1.0 public release | owner approves license, going public and release notes | P0-11, P0-12 |
| M4 Engine depth | multi-node, telemetry, stable JSON contracts | P1 items |
| M5 Adoption | install in minutes, examples, contribution workflow | P2 items |
| M6 Commercial validation | paid engagements and a written problem log | P3 items |

## Backlog

Each item: purpose; dependencies; acceptance; tests; class; blocks release.

### P0: stabilize and prove (blocks the January release)

- **P0-1 Merge PR 10, close PR 8 as included.** Done.
- **P0-2 Refresh `evals/baseline.json`.** Done: the ratchet records every case, with the 3 gate gaps named.
- **P0-2a Log every hook refusal.** Done: `.perf/audit.jsonl`, integrity-tracked, counted in `perfctl status`. Class: open source core (audit).
- **P0-2b Stop gate on by default.** Done (owner approved 2026-12-19, D-010): the `standard` profile refuses to end a turn while a contract waits for its verdict; `minimal` skips it. Class: open source core (method loop).
- **P0-2d Gates fail closed.** Tested (D-015): damaged mission files, crashed hooks, live commands inside a recipe, options before the verb, secrets in the refusal log. Open: scripts and make targets are not read, and hooks are no security boundary; that needs real isolation. Tests: `tests/test_safety.py`, `evals/cases/gate.json`. Class: open source core (safety).
- **P0-2c Tamper-evident mission state.** Done: `aiperf/integrity.py`, `perfctl verify`; verdicts refused after an outside change until a human runs `perfctl verify --accept`. Limit: evidence, not a lock. Class: open source core (safety).
- **P0-3 Release hygiene.** Done: no private links, the untested cluster example is gone, counts are tested; CONTRIBUTING, SECURITY and CHANGELOG added.
- **P0-4 Close or contain the 3 known gate gaps** (new script name, make target, shell file). Purpose: they are false permits by the harness's own metric. Deps: P0-1. Accept: each case passes, or the release notes state the gap and `perfctl session` is the documented default for heavy work. Tests: the 3 labelled cases in `evals/cases/gate.json`; false permit rate 0% or documented. Class: open source core (safety). Blocks: yes.
- **P0-5 Snapshot and automatic rollback per contract.** Done: `aiperf/snapshot.py` copies the project's files when a contract opens; a reject puts them back, a later edit is reported instead of overwritten. Works with a dirty tree and without git. A void keeps the change, because a void only means the runs must be repeated. Files only. Class: open source core (safety).
- **P0-6 Built-in output comparison guard.** Done: `outputs` in the recipe, `output_match` in the verdict, eval cases for match, mismatch, NaN and a missing result. Class: open source core (correctness).
- **P0-6a Alternating before and after runs.** Done: `perfctl capture-pair`. In simulation (`evals/ab_pairs.py`: no true gain, 0.3% to 0.5% drift per trial) runs taken one after the other showed a false gain in 51% to 87% of cases and alternating runs in none. Not yet measured on a real machine. Class: open source core (correctness).
- **P0-6b Agents receive their skills; shell writes follow the edit rules.** Done, with tests.
- **P0-7 Datacenter mission: multi-GPU training** (2 or more GPUs, one node). Deps: P0-1, P0-5, access to a multi-GPU node. Accept: full ledger published; at least one accepted change with profiler evidence, or an honest stop. Tests: none new; record in VALIDATION. Class: open source core (validation). Blocks: yes.
- **P0-8 Datacenter mission: vLLM or SGLang.** Deps: as P0-7, one datacenter GPU is enough. Accept: as P0-7, with TTFT, TPOT and throughput from `examples/vllm/serve_bench.py`. Blocks: yes.
- **P0-9 Datacenter mission: data-pipeline-bound training.** Deps: as P0-8. Accept: as P0-7, showing the bottleneck shift (loader then compute) in the ledger. Blocks: yes.
- **P0-10 Publish reproducible records.** Purpose: claims anyone can check. Deps: P0-7 to P0-9. Accept: records in aiperf-bench (or a release asset) with inventory, recipe hash, verdicts, profiles; rerun instructions. Class: open source core. Blocks: yes.
- **P0-11 License.** Done: MIT, open core (D-011).
- **P0-11a Repository history before going public.** Older commits on `main` still hold early benchmark files with solutions. The owner decides whether to publish with a clean history. Class: decision. Blocks: yes.
- **P0-11b Harness against no harness.** Purpose: show whether the harness helps before anyone is asked to use it (D-012). Deps: a way to run the models. Accept: results from aiperf-bench reviewed by the owner. Class: open source core (validation). Blocks: yes.
- **P0-11c Light route.** Built (D-013), with a second pass over what is still slow (D-014). Purpose: at least the speedup of plain Claude Code on small apps in at most about twice its time. Deps: P0-11b. Accept: both hold in the real-app comparison, with the right output in every kept version. Tests: `tests/test_light.py`, `evals/cases/light.json`. Class: open source core. Blocks: yes.
- **P0-12 v1.0 release.** Deps: all above, owner approval to make the repo public. Accept: tag, release notes listing what is validated and the known gaps, plugin version 1.0.0. Blocks: is the release.

### P1: engine depth (open source, after or alongside M2)

- **P1-1 Multi-node inventory and launcher** (per-node `hwprobe`, torchrun across hosts, nccl-tests as a recipe). Accept: one 2-node mission recorded. Tests: unit tests with a fake second host; eval cases. Implemented by P1-8 (d); the 2-node recorded mission is still open.
- **P1-2 Read-only Prometheus and DCGM readers in perfctl.** Accept: breakdowns can cite telemetry series; no write access. Tests: fixture responses.
- **P1-3 Stable JSON contracts** ([COMPATIBILITY.md](COMPATIBILITY.md) list: `schema_version`, exit codes, `report --json`, contract tests).
- **P1-4 Experiment isolation** (container per experiment where Docker is present). Tests: guard and gate cases.
- **P1-5 Concurrency-safe local memory** (file locking for `experience.jsonl`). Tests: parallel writer test.
- **P1-6 Error recovery** (resume after a crashed capture or killed session). Tests: interrupted-mission fixtures.
- **P1-7 Agent-level regression testing** through aiperf-bench's promotion gate before each release. Deps: model run budget, owner approval to run.

- **P1-9 Lessons from KernelAgent and self-evolving inference, in our own engine** (owner's request 2026-12-20: add only what our agents did not cover; no external agents). Gap check in the draft PR description. Built behind flags, all off by default: cross-mission do-not-try list (`dead_ends`), Nsight Compute regime labels (`ncu_label`), kernel shape coverage (`shape_coverage`), hybrid candidate search on cheap layers (`parallel_search`). Accept: simulated A/B passes its pre-registered rule (`evals/ab_search.py`, `evals/ab_dead_ends.py`), labelled eval cases (`evals/cases/contract-flags.json`), then aiperf-bench experiment E3 and one real GPU check before any flag defaults on. Class: open source core. Blocks release: no.

- **P1-10 Lessons from KernelEvolve, AlphaEvolve, NVIDIA Dynamo and Asari** (owner's request 2026-12-20, same rules as P1-9). Built behind flags: token-distribution guard (`distribution_guard`, from Asari), policy-code search on recorded traces (`policy_code` layer, from AlphaEvolve), Dynamo settings notes for the serving skill. Tried and dropped: a cheap predictor before timing (failed its simulated rule). Not built, with reasons in the draft PR: a tree of mission states (conflicts with the baseline ratchet until version-control snapshots exist), cheap and strong model pairing (needs a model-run A/B), per-chip hardware tables (unverified numbers), free-text process lessons (would let opinions into memory). Class: open source core. Blocks release: no.
- **P1-11 Model types beyond LLMs** (owner's request 2026-12-20: "the AI model itself doesn't necessarily have to be an LLM"). `perfctl inventory` also records the model type from a static read of the project (`aiperf/modeltypes.py`, `perfctl model detect|show|types`); a type declared in `workload.json` always wins, a detected one is used only with flag `model_types` on. Per-type metrics, SLO questions, accuracy guards and memory models; recipe kinds `triton`, `torchserve`, `onnxruntime` with `examples/serving/`; the `distribution_guard` check now follows the type (token or class probabilities, none for image generation and training); three specialists (`classic-model-serving`, `recommender-systems`, `generative-media`) offered only for their type; skill `model-types`. With the type unknown everything behaves as before. Still LLM-shaped: the bench (most cases are LLMs; non-LLM cases come in a bench PR). Class: open source core. Blocks release: no.

- **P1-12 A performance request in plain words opens a mission.** Found in the first real test session: with the harness installed and no `/perf`, Claude edited the project with no goal, baseline or profile. Built: a `UserPromptSubmit` note that points to `/perf`, a clearer session-start line, project edits refused while an open mission has no confirmed goal, and flag `mission_gate` (off) that stops the first edit once. Pre-registered rule for turning the flag on: repeat the plain-words sessions with the note alone and with the flag, same model and tasks; turn it on only if the note alone opens a mission in fewer than 9 of 10 sessions, the flag opens it in more, and no session is stopped on a request that was not about performance. Class: open source core. Blocks release: no.

- **P1-13 A systematic route for every scenario** (owner's request 2026-12-25). Built: `spec/scenarios.json`, `perfctl scenario`, [SCENARIOS.md](SCENARIOS.md), [BOOK_COVERAGE.md](BOOK_COVERAGE.md), a general method for problems that fit no card. Open: 49 of 56 scenarios have no real session yet. Order for testing: data loading, out of memory, first-token latency and cache on one GPU first (cheap), then two or more GPUs, then the rest as hardware allows. Accept: a scenario moves to "session" only with a before and after record. Class: open source core. Blocks release: no.

- **P1-8 Hardware beyond one NVIDIA machine** (plan: aiperf-bench `experiments/plans/harness-capability-plan.md`, approved by the owner 2026-12-20). Steps, one draft PR each: (a) platform adapter layer with the NVIDIA code behind it, no behavior change: **implemented, draft PR waiting for review**; (b) `tpu-vm` adapter, TPU and Pallas skills: **implemented, draft PR waiting for review, not yet validated on a real TPU**; (c) checked hand-offs to other teams: **implemented, draft PR waiting for review**; (d) `cluster` adapter with a fake-node launcher: **implemented, draft PR waiting for review, tested on fake nodes only**; (e) `edge-remote` and `amd-local`: **implemented, draft PR waiting for review, not validated on a device or AMD GPU**. Accept per step: the adapter passes the conformance suite in `tests/test_platforms.py`, labelled eval cases in `evals/cases/`, matching coverage cells in aiperf-bench, and "not yet validated" in [VALIDATION.md](VALIDATION.md) until a real run. Class: open source core. Blocks release: no (each step ships only if finished; release notes say what is validated).

### P2: adoption

- Install in one command with a quick start that works on a laptop GPU and on CPU.
- Example workloads per path (train, vLLM, SGLang, dataloader) with expected outcomes.
- Public subset of the benchmark and its scorer.
- Issue templates and a release checklist.
- Architecture docs kept current with every PR that changes a subsystem.

### P3: commercial validation (no platform code)

1. List organizations running many GPU workloads; reach out with a paid assessment offer.
2. Run paid engagements with the open harness; keep an engagement log of recurring operational problems.
3. Ask each customer how they manage optimization across workloads today and whether they would pay for continuous management.
4. Decide on P4 only from that log. Class: consulting / customer implementation.

### P4: commercial platform (only after P3 shows demand)

In order, smallest first: workload registry, telemetry watcher, scheduler and headless runner, GPU experiment queue, shared state, cross-team knowledge, remote approvals, notifications, deployment integrations. See [COMMERCIAL_PLATFORM.md](COMMERCIAL_PLATFORM.md).

## Risks

| Risk | Kind | Mitigation |
| --- | --- | --- |
| No datacenter or multi-GPU evidence before release | technical, commercial | P0-7 to P0-10 block the release |
| The model alone decides where to profile; a narrow breakdown can pass | correctness | breakdowns must cite profiler files (exists); P1-2 telemetry; benchmark cases that punish narrow profiling |
| Hooks see only Claude's tool calls; 3 known gate gaps | security | P0-4; `perfctl session` memory cap as default; permission prompts on |
| Unattended runs need `--permission-mode auto` | security | document as staging-only; P1-4 isolation; human-only SLO and approvals stay |
| Undo covers files only; the output check is opt-in per recipe | correctness | rollback step stays required in the contract; the verdict warns when no output is declared |
| JSON outputs and `.perf/` files are not versioned | architecture | P1-3 before any external caller depends on them |
| Depends on Claude Code's subagent and hook behavior | architecture | pin a tested Claude Code version in release notes; CI test of hook contracts |
| Free vendor agents (PyTorch KernelAgent, AMD GEAK) cover the kernel layer | commercial | compete on breadth and verdict discipline; publish evidence |
| Open code is easy to copy; consulting does not scale | commercial | revenue from engagements now; platform only for validated multi-workload operations |
| Release date slips because GPU access is not arranged | schedule | arrange a multi-GPU node now; one datacenter GPU covers P0-8 and P0-9 |
| MIT allows a competitor to reuse the core | commercial | accepted by the owner (D-011); the paid layer is a separate product |

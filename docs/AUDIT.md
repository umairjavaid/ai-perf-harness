# Engineering audit, 2026-12-25

Phase 1 of the owner's brief of 2026-12-25. Code audited: `main` at ad5d0f5 (PR 31, merged during the audit, changes one piece of advice text only). The work that follows from it is in [ROADMAP.md](ROADMAP.md); the larger changes are described in [DESIGN_PROPOSALS.md](DESIGN_PROPOSALS.md). This is a dated record: a fix changes the roadmap, not this file.

How each statement was checked:

- **Reproduced**: a script made it happen, in a temporary project, with stub programs in place of `kubectl`, `sudo` and the like.
- **Read**: seen in the code, not run.
- **Notes**: taken from project records, not checked again here.

## Result

The core is sound and should be kept. Tests pass (406, 3 skipped), 418 of 423 labelled cases pass, and the other 5 are documented gaps. The hand-offs, the stop rules, the output comparison and the undo behaved as documented.

Five things stand between this and a release:

1. **The safety gates can be passed by accident.** One damaged state file switches the hooks off, and recipes are not checked at all (F1, F2).
2. **There is no isolation.** The hooks are the only barrier, and they read command text (F4, F6).
3. **The accept rule throws away real gains** (F16). It almost never keeps a false one, but at 5% noise it drops a true 10% gain about 7 times in 10.
4. **There is no evidence yet that the harness beats plain Claude Code.** The recorded pairs favour plain on speed and cost.
5. **None of the priority workloads has run on the hardware they are meant for.**

## What was confirmed to work

| Claim | Check | Result |
| --- | --- | --- |
| Agents are generated from one roster | `build_agents.py --check` | 44 files in sync |
| Engine and hooks behave as tested | unit tests, Python 3.13 | 406 run, 3 skipped, 0 failed |
| Gates match their labels | `evals/run.py` | 418 of 423; false permits 2%, false refusals 0% |
| The loop runs end to end | `examples/demo_mission.py` | exit 0, on synthetic numbers |
| Two verdicts at once do not both count | run together 6 times | one ledger row each time; there is still no lock. Wrong: a later test saw both counted in 10 of 10 tries. Fixed by D-019 |
| The light route rarely keeps a version that is not faster | simulated, 20,000 tries per noise level | 0.54% at 1% noise, 1.19% at 15% |
| Human-only approvals cannot be written by Claude | edit and shell attempts | refused, also with a damaged mission file |

## Findings

| Id | Finding | Severity | Evidence | Roadmap |
| --- | --- | --- | --- | --- |
| F1 | Gates fail open on a damaged state file | Critical | Reproduced, also with the real client | SAFE-1 |
| F2 | Recipes bypass the system and live gates | Critical | Reproduced | SAFE-2 |
| F3 | Claude can end or delete the mission and so switch off the method gate | High | Reproduced | SAFE-3 |
| F4 | Many destructive commands are not recognised | High | Reproduced | SAFE-4, SAFE-6 |
| F5 | Secrets can be stored in the audit log and reach every job | High | Log reproduced, environment read | SAFE-5 |
| F6 | Jobs can escape the memory guard | High | Reproduced without cgroups only | SAFE-6, SAFE-7 |
| F7 | An interrupted verdict cannot be repaired | High | Reproduced; fixed by D-020 | REL-1 |
| F8 | Cross-mission memory loses entries under parallel writes | Medium | Reproduced, 2 of 5 rounds; fixed by D-020 | REL-2 |
| F9 | Two measurements can run at once and spoil each other | High | Reproduced | REL-3 |
| F10 | The delegation gate blocks valid results and does not prove what it claims | Medium | Mostly reproduced | COR-3 |
| F11 | "Observe" agents can change files | Medium | Read | SAFE-8 |
| F12 | Runs do not record enough to be repeated | High | Read | REL-4 |
| F13 | Only one GPU is watched | High for multi-GPU | Read | REAL-1 |
| F14 | A contract can be accepted without any answer check | High | Read | COR-1 |
| F15 | A mission leaves no trace of what happened | Medium | Read | OBS-1 |
| F16 | The accept rule drops real gains, and more runs do not help | High | Simulated here; seen in one test session (notes) | COR-0 |

**F1.** With a truncated `.perf/mission.json`, `pre_bash.py` and `pre_edit.py` crash with exit code 1. Claude Code treats every exit code except 0 and 2 as "carry on", so `sudo reboot`, `kubectl delete` and `vllm serve` passed. Confirmed end to end with Claude Code 2.1.358 and a stand-in model API: the same command was refused with an intact file and ran with a damaged one. A truncated `ledger.jsonl` does the same to the edit gate and crashes `perfctl next`. Adding `"onFailure": "block"` to the hooks closed the hole in the same end-to-end test.

**F2.** A recipe holding `kubectl delete deploy prod` or `sudo reboot` passed the write hook, the shell hook and `perfctl capture`. The engine uses the live classifier only in `perfctl check-live`.

**F3.** Claude can write `mission.json` with status "done", or remove it, and then edit freely.

**F4.** Not refused, among others: `apt-get -y install` (while `apt-get install -y` is), `sysctl vm.swappiness=1`, `git -c a=b push`, `gh pr merge`, `npm publish`, `rm -rf` outside the project, `dd of=/dev/sda`, `mkfs`, a privileged `docker run`, `docker system prune`, `kill -9`, `iptables -F`, reading a credentials file, and `curl | bash`. The word order cases are plain bugs. The rest shows why a list of patterns cannot be the boundary.

**F5.** A refused command is written whole to `.perf/audit.jsonl`; a fake token in it was found there again, and `.perf/.gitignore` does not cover the file. The guard passes the full environment to the job.

**F6.** Without a systemd scope, a detached child outlived its guarded run, and a job that forked twice used 400 MB under a cap of 0.2 GB. Behaviour with cgroups was not tested. Container caps are applied only to a literal `docker run` or `podman run`, not to `docker compose up`, `docker container run` or a call through `bash -c`.

**F7.** If the process stops after the verdict file is written and before the ledger row, the verdict says accept, the ledger has no row and the baseline has not moved. A retry is refused as already final, and `perfctl verify` reports nothing.

**F8.** `memory.py` reads the whole file, changes it and writes it back without a lock. One of 8 entries was lost in 2 of 5 rounds, with no error.

**F9.** (Closed by REL-3, D-024.) Two captures at once measured 0.58 s and 0.59 s for a program that takes 0.30 s alone. Neither gave a warning.

**F10.** The full team route needs four named agents since the last final verdict: profiling-triage, diagnosis, optimization-planner and verification. The quick team needs three, which matches the text of `/perf-team`. Three problems:
- It counts agents that were started, not agents that finished or wrote anything, and an agent of the same name from another plugin counts too.
- After a reject, `perfctl next` says to reuse the breakdown, and the verdict is then refused because profiling-triage did not run again.
- Correctness contracts and first quick wins need all four agents and a profile (read), although `/perf-mission` places them before any profiling.

The light route has no such gate.

**F11.** 11 agents are labelled "observe", yet all of them have Bash and Write, and no hook looks at the label. They need Write for their hand-offs, so the label is a request in the prompt.

**F12.** (Closed by REL-4, D-025.) Runs and memory entries hold no git commit, no versions of Python, PyTorch, CUDA or the driver, and no reference to the inventory. On a machine without a GPU, `context.hardware` is whatever `workload.json` says.

**F13.** Guard and telemetry follow one GPU index. A job on 8 GPUs is protected and measured on one.

**F14.** (Closed by COR-1, D-023, for the missing check; the types of checks remain.) Without `outputs` in the recipe, a contract verdict only warned. The comparisons available are exact, text and JSON with a tolerance, plus token or class probabilities behind a flag. Nothing covers retrieval quality, training convergence or image quality.

**F15.** Only refusals are logged. There is no record of agents finishing, tool calls, tokens or cost, and `perfctl metrics` scores agents by the owner named in the contract.

**F16.** Both routes require the median gain to exceed twice the spread between single runs, even after the versions ran in turn and every round agreed (`verdict.py`, `_outcome`). Repeating a run does not shrink that spread, so more measurements never help. The comparison thread saw a change that was faster in all five rounds, 9.6% overall, being undone. Simulated with the real rule, 25 runs per version in 5 alternating rounds, 2,000 tries per cell:

| True gain | Dropped at 1% noise | 3% noise | 5% noise | 8% noise |
| --- | --- | --- | --- | --- |
| 3% | 7% | 99% | 100% | 100% |
| 5% | 0% | 86% | 99% | 100% |
| 10% | 0% | 4% | 72% | 99% |
| 15% | 0% | 0% | 15% | 84% |

With no true gain, no version was kept in any cell. A rule on the gains per round could keep far more of these; its false-keep rate has to be measured first.

## Capability matrix

"Tested" means automated tests, recorded output or stand-ins. "Real" means a run on the actual hardware, small ones included.

| Capability | Built | Tested | Real hardware |
| --- | --- | --- | --- |
| Contracts, verdicts, baseline ratchet, stop rules | yes | yes | laptop GPU and CPU |
| Light route | yes | yes | sessions on one CPU and one GPU app; the version of PR 30 has not been run with a model |
| Output comparison, undo, alternating runs | yes | yes | no recorded mission |
| Resource guard with cgroups | yes | partly | laptop |
| Isolation for unattended runs | **no** | no | no |
| Correctness checks per workload type | **partial** (F14) | partly | no |
| Cross-mission memory | **partial** (F8, F12) | yes | no |
| Traces, tokens and cost | **no** | no | no |

| Platform or workload | State | Priority in the brief |
| --- | --- | --- |
| CPU programs in Docker | Real: 5 cases, re-measured independently | |
| RTX 3050 laptop, vLLM | Real, small: one before and after | |
| Colab T4 | Reference solutions measured; team missions not published | |
| Multi-GPU training | Not validated; F13 must be fixed first | yes |
| vLLM or SGLang on A100 or H100 | Not validated | yes |
| Data-pipeline-bound training on GPU | Synthetic numbers only | yes |
| CUDA kernels on a datacenter GPU | Not validated; one small app used in test sessions | yes |
| Cluster, TPU, AMD, edge | Fake nodes or recorded output only | no expansion until the four above are done |
| 1,000-case benchmark | Simulated; no recorded model run | simulated evidence only |

## Harness against plain Claude Code so far

From the project's records, one run each, on small known apps. Too few to conclude anything, and they compare different harness versions.

| App | Harness | Plain | Harness version |
| --- | --- | --- | --- |
| CUDA app | 2.65x, 0.85M tokens | 3.96x, 0.7M tokens | first light route (d3c96fb) |
| CUDA app | 2.65x, 4.8M tokens | not repeated | team route (5ebbd77) |
| CPU app 1 | 6.1x, 0.9M tokens | 9.1x, 0.36M tokens | light route (40b8474) |
| CPU app 2 | 1.96 s after 10.7 min | 0.73 s after 3 min | light route (40b8474) |

No configuration with the agents and skills but without the engine has been run, so nothing says which part helps or hurts. That is Phase 2.

## Agents and skills

39 agents and 4 division leads, 45 skills with about 23,000 words. All are named by a command, skill or rule, and every skill is used by at least one agent.

In 9 kept sessions, agents were started 17 times: diagnosis 4, optimization-planner 4, verification 3, profiling-triage 2, intake 2, context-inventory 2 (notes). **No specialist and no lead was ever started.** Those sessions used small apps, so this shows missing evidence, not that specialists are useless.

Every agent has a role, tools, outputs, a success metric and a failure signal in `spec/roster.json`. What is missing:

- All 22 specialists carry the same first two success measures, "prediction accuracy on its fix proposals" and "regressions caused per accepted change". Nothing computes either per agent run.
- Role texts overlap little (0.24 of the words at most, for distributed-training and scale-out-inference), so merging would save few words. Shared skills show the closest pairs.

| Group | Agents | Evidence | Proposal |
| --- | --- | --- | --- |
| Method agents that were used | intake, context-inventory, profiling-triage, diagnosis, optimization-planner, verification | started in sessions, no gain attributed | keep; test one agent for diagnosis and planning, and verification without its own agent, since `perfctl` gives the verdict |
| Method agents never started | baseline-benchmark, recorder | the work is `perfctl capture` and the ledger | first candidates to fold into the engine |
| Main role | chief-performance-engineer | is the main session, not a started agent | keep as a role; shares 4 of 5 skills with optimization-planner |
| Specialists for the priority workloads | distributed-training, collectives-network, data-pipeline, engine-tuning, deployment, kernel-analyst, kernel-optimizer, kernel-author, memory-manager | none | keep until Phase 5; test kernel-optimizer and kernel-author as one |
| Other specialists | capacity-planning, power-thermal-energy, os-host-tuning, gpu-driver-runtime, container-cluster, pytorch-hygiene, compiler, quantization, scale-out-inference, serving-operations, classic-model-serving, recommender-systems, generative-media | none | keep the skill; the agent must win a comparison to stay |
| Cross-cutting | guardrails-governance, correctness-numerics, code-intelligence | none | keep correctness-numerics for COR-1; the gates in code cover most of guardrails-governance |
| On demand | regression-sentinel, incident-troubleshooter, autotuning-loop, research-scout | none | commands can load the skill directly; same test |
| Division leads | 4 | none | first candidates to remove: the main session starts every agent |

No agent is removed by this audit. The owner decides, after the ablation in VAL-3.

## Earlier reviews

The four defects of the 2026-12-24 review are fixed, with code and tests present: agents receive their skills, plugin users receive the rules, shell writes follow the edit rules, and before and after runs can alternate. Undo and output comparison were added. Still open from it: isolation, proof that each part earns its place, a datacenter mission, and the decision on Git history.

## Documentation that did not match the code

Corrected together with this audit:

- `ARCHITECTURE.md`: engine size (about 11,400 lines with hooks and adapters, not 4,800), 22 specialists instead of 19, 8 schemas instead of 7, and "ran as separate agents", which the code does not check.
- `README.md`: 8 schemas. `OPEN_SOURCE_BOUNDARIES.md`: 8 rule files.
- `ARCHITECTURE.md` and `VALIDATION.md` said no model had used the light route; D-014 reports two sessions.
- `ROADMAP.md`: steps of P1-8 were listed as waiting for review although they are merged.

## Limits of this audit

No GPU, no systemd scope and no model run were available. The guard was tested only without cgroups. Findings marked "read" were not made to happen. F16 and the false-keep rates are simulations with normally distributed noise; real noise has outliers. The five apps kept unseen for the comparison were not opened, nor was the benchmark file that names their causes.

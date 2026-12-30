# Architecture

State described: `main` at PR 31, 2026-12-25, checked by reading the code and running the test suite. Known defects are in [AUDIT.md](AUDIT.md). Labels: **Implemented** (code and tests), **Partial** (some code, gaps named), **Planned** (no code).

## The three parts

1. **Agents (reasoning).** 39 agents plus 4 division leads, each a Markdown subagent generated from `spec/roster.json` by `scripts/build_agents.py`. They profile, diagnose, plan and change code, and write hand-offs into `.perf/`. They are granted Claude Code's built-in tools only; specialised tools are shell commands listed in the roster. Each agent file preloads its skills and carries the resolved path of the engine and the hand-off rules (`tests/test_agent_context.py`). The main session starts every agent, so delegations are logged and gated in one place, and every agent has a named caller (a repo test enforces it).
2. **perfctl (deterministic engine).** `scripts/perfctl.py` plus `scripts/aiperf/*.py`, standard library Python 3.9+, about 11,400 lines with the hooks and platform adapters. It never picks a fix. It keeps mission state, checks contracts, judges runs, ratchets the baseline, applies stop rules and names the next step. `perfctl scenario` (`spec/scenarios.json`) says what to measure first for a symptom; it holds candidates, not decisions.
3. **Hooks (enforcement).** `hooks/hooks.json` registers 11 hook scripts on 8 events (`PreToolUse` Bash, Write/Edit, Agent, and `pre_other.py` for PowerShell and for tools of MCP servers whose name says that they write or run something; `PostToolUse` Write/Edit, Bash and Agent; `PostToolUseFailure` Bash; `SubagentStart`; `SubagentStop`; `UserPromptSubmit`; `SessionStart`; `Stop`). They refuse what the rules forbid, and log each refusal to `.perf/audit.jsonl`. The Stop hook (no turn ends while a contract waits for its verdict) is on in the default `standard` profile. After `/perf` it also gives the user one line from the record itself (`aiperf/ending.py`), in every profile.

Codex and Cursor get the light route and the refusals of these hooks through `scripts/install_client.py` and `scripts/clients/pre_client.py` (D-043, [CLIENTS.md](CLIENTS.md)). **Partial**: no team routes, no automatic record, not tested in Cursor.

The orchestrator is the engineer's own Claude Code session playing the Chief Performance Engineer through `/perf` or `/perf-mission`. There is no running service.

## Agent roster

| Level | Count | Agents | Caller |
| --- | --- | --- | --- |
| L0 Intake | 2 | intake, explainer-report | `/perf` |
| L1 Orchestrator | 1 | chief-performance-engineer | the main session |
| L2 Method engine | 7 | context-inventory, baseline-benchmark, profiling-triage, diagnosis, optimization-planner, verification, recorder | loop steps; `perfctl verdict` refuses unless profiling, diagnosis, planning and verification agents finished with an answer since the last final verdict (quick mode: the last three), from the SubagentStop record (D-030) |
| L3 Specialists | 22 in 7 divisions | capacity, power, OS/host, GPU driver, container/cluster, collectives, data pipeline, 3 kernel, 4 framework, 8 inference and model types | division leads or `perfctl next` |
| L4 Cross-cutting | 3 | guardrails-governance, correctness-numerics, code-intelligence | named loop steps |
| L5 On demand | 4 | regression-sentinel, incident-troubleshooter, autotuning-loop, research-scout | commands or loop conditions |

## perfctl subsystems

| Subsystem | File | Status |
| --- | --- | --- |
| Mission state, ledgers, context hash | `aiperf/state.py` | Implemented |
| Hardware inventory (CPU, NUMA, THP, GPU, PCIe, NVLink topology, storage, NICs, cgroups) | `aiperf/hwprobe.py` | Implemented, local host only |
| Platform adapters: one interface for inventory, telemetry, run, profilers and guard limits; `nvidia-local` (the original code path, unchanged), `tpu-vm` (tpu-info, JAX device list, HBM and duty cycle, gcloud TPU live patterns), `cluster` (below), `edge-remote` (Jetson over ssh, Android over adb: tegrastats, dumpsys, thermal guard, energy; flashing never allowed), `amd-local` (rocm-smi, rocprofv3) and `cpu-local` | `aiperf/platforms/`, `perfctl platform` | Implemented; conformance suite on recorded output (`tests/test_platforms.py`, `tests/test_tpu.py`); `tpu-vm` not yet validated on a real TPU. `edge-remote` and `amd-local` not yet validated on real hardware |
| Hand-offs to other teams and approval requests: exact ask, owner, risk, rollback, deadline; every claim must quote a registered profile, captured run, recorded verdict or perfctl record | `aiperf/handoff.py`, `perfctl handoff check|write`, `schemas/handoff.schema.json` | Implemented; writes `.perf/handoffs/` for a human to send, never sends. The inventory is accepted as evidence although the hooks do not protect it |
| Preflight and machine check | `aiperf/preflight.py`, `aiperf/doctor.py` | Implemented |
| Resource guard (memory cap via systemd scope, watchdog, GPU memory caps, detached processes, containers) | `aiperf/guard.py`, `aiperf/containers.py` | Implemented, one job on one host |
| Heavy-job and live-change gates | `aiperf/heavycheck.py`, `aiperf/livecheck.py`, `aiperf/destructive.py` | Implemented; 3 known gaps in the heavy-job gate |
| Capture with identical recipe hash | `perfctl capture` | Implemented |
| Profiling under the guard (nsys, ncu, torch profiler, py-spy, perf, callgrind, rocprof, JAX profiler / XProf traces, PyTorch/XLA metrics reports) with SHA-256 records | `aiperf/profiler.py`, `perfctl profile`, `perfctl mechanism` | Implemented |
| Amdahl ranking | `aiperf/stoprules.py: rank` | Implemented |
| Contract check (one change, guards no looser than the mission, no retry of a rejected change, oscillation block) | `aiperf/contract.py` | Implemented |
| Verdict (accept, suspicious, reject, void from noise, mechanism move, guards, drift) | `aiperf/verdict.py` | Implemented |
| Stop rules (target met, speed of light, diminishing returns, budget, ideas exhausted, guard conflict, void loop) | `aiperf/stoprules.py: evaluate` | Implemented |
| Next step and effort tier | `aiperf/nextstep.py` | Implemented |
| One-parameter sweep | `perfctl sweep` | Implemented, one parameter, up to six values |
| Experimental flags, all off by default until an evaluation shows a gain | `aiperf/flags.py`, `perfctl flags`, `config/flags.json` | Implemented |
| Hybrid candidate search: dedup by compiled artifact, reference check before timing, serial screening on one device, interleaved confirmation, beam across rounds; cheap layers only | `aiperf/search.py`, `perfctl search` (flag `parallel_search`) | Implemented, off by default; simulated A/B in `evals/ab_search.py`; not validated on a GPU |
| Token-distribution check against the stock model (KL over top-k, bootstrap bound, top-1 agreement) | `aiperf/distmatch.py`, `perfctl distmatch` (contract check under flag `distribution_guard`) | Implemented, off by default; simulated A/B in `evals/ab_distmatch.py`; not validated on a real model |
| Model type (LLM serving, fixed-output serving, recommender, image generation, training) and what it changes: metrics, SLO questions, accuracy guard, memory model, agents | `aiperf/modeltypes.py`, `perfctl model detect\|show\|types`, `perfctl inventory` writes `inventory/model.json`; `roster.why_not` (`applies_when.model_types`), `nextstep` and the `distribution_guard` check read it | Implemented; a declared type is always used, a detected one only with flag `model_types`; not validated on a real non-LLM deployment |
| Policy-code search on a recorded trace (batching, routing, scheduling heuristics) | `perfctl search`, layer `policy_code` (flag `parallel_search`) | Implemented, off by default |
| Cross-mission do-not-try list | `aiperf/memory.py: dead_ends`, `perfctl memory dead-ends` (flag `dead_ends`) | Implemented, off by default; simulated A/B in `evals/ab_dead_ends.py` |
| Nsight Compute counters to regime, with cited metrics | `aiperf/ncu.py`, `perfctl ncu-label` (contract check under flag `ncu_label`) | Implemented; tested on recorded CSV exports |
| Kernel correctness beyond the benchmark's shapes | `aiperf/contract.py: flagged` (flag `shape_coverage`) | Implemented, off by default; checks that the contract names the shapes, not that they ran |
| One-shot regression check (exit 3) | `perfctl regress` | Implemented, must be called by a person or an outside scheduler |
| Memory-capped Claude session | `perfctl session` | Implemented |
| Tamper evidence for ledgers, verdicts, baseline, approvals, inventory (SHA-256 per write in a hash-chained `integrity.jsonl`; verdicts refused until a human accepts) | `aiperf/integrity.py`, `perfctl verify` | Implemented; evidence, not a lock: a process that recomputes the chain can still forge it |
| What each experiment ran on, and the steps to run it again: `perfctl reproduce N` (D-025) | `aiperf/provenance.py` | Implemented; one iteration repeated from its record alone in a test |
| One measurement at a time per machine or device, across projects; load of other programs noted in each run (D-024) | `aiperf/window.py` | Implemented; tested with CPU jobs |
| A verdict as one step on disk: intent record first, finished by the next command after a kill (D-020); one judging command per mission at a time (D-019) | `aiperf/journal.py`, `aiperf/integrity.py: alone, record_problems` | Implemented; tested with a kill after every write |
| Audit log of every hook refusal, without what looks like a password or key | `scripts/hooks/_common.py: log_refusal, redact` (`.perf/audit.jsonl`) | Tested; an unusual kind of secret can still get through |
| Gates that fail closed: a hook that crashes, or cannot read a mission file, refuses the call (D-015) | `scripts/hooks/_common.py: _refuse_on_error`, `onFailure: block` in `hooks/hooks.json` and `scripts/install.py` | Tested, also with the real client and a stand-in model; a hook that times out is refused only by Claude Code 2.1.295 or later |
| Live-change gate on the commands perfctl starts itself (recipe, `--build`, `guard`, `profile`, search commands) | `aiperf/preflight.py: check`, `perfctl.py: _refuse_live` | Tested; reads the command, not what a script or make target it starts does |
| Cross-mission memory | `aiperf/memory.py` (`~/.aiperf/experience.jsonl` or `AIPERF_MEMORY_DIR`) | Partial: flat file, one user, one writer at a time |
| Scorecard and recurring failures | `aiperf/metrics.py`, `aiperf/failures.py` | Implemented |
| File snapshots per contract and automatic undo on a reject | `aiperf/snapshot.py`, `perfctl snapshot` | Implemented for project files (git or not; files over 10 MB are not copied; what is not covered is in RECOVERY.md). Moves only `change.files` when the contract names them, lists the rest, and keeps a copy of whatever it replaces. Services, kernel settings and containers still need the contract's rollback step |
| Output comparison: the recipe's result file, before against after (exact, text, JSON with tolerance) | `aiperf/outputs.py`, `output_match` guard in `perfctl verdict` | Implemented; opt-in per recipe, the verdict warns without it |
| Alternating before and after runs (ABBA order, judged by the gain per round, D-016) | `perfctl capture-pair`, `aiperf/verdict.py: _outcome` | Tested; for recipes that start from the project's files |
| Accepted changes kept in place | `snapshot.lost`, `perfctl snapshot reapply` | Implemented for project files: a file that went back to a version before an accept is reported by `perfctl next`, the edit gate and the Stop hook; a file edited into something new is left to its author |
| Light route, the default on one machine: one change per version to the largest part still open (recorded, with the reason when it is not; never refused, D-029), every version timed and its answer compared with the original, best version kept, closing comparison in turn; profiler only on request; one specialist named for the largest part, with its own brief (D-032, not tried with a model) | `aiperf/light.py`, `aiperf/specialist.py`, `perfctl start`, `measure`, `time`, `check`, `use`, `where`, `brief`, `stuck`, `mode`, `close` | Implemented; earlier versions were used in real sessions on two small apps and trailed plain Claude Code (D-014). Changes outside the project's files are measured but cannot be put back |
| Doubts about a gain on the light route: side files, a stored result, work moved out of the timed part, a second input; judged only with a reason (D-031) | `aiperf/doubts.py`, `perfctl check --because`, `measure --second` | Tested; finds signs, no proof |
| Whose work a changed file is, from what the hooks saw Claude write (D-031) | `aiperf/snapshot.py: note_call, mark_others` | Tested; needs the hooks |
| One command per stage of the quick loop | `perfctl measure`, `try`, `confirm`, `close` | Implemented; they call the single-step commands, so every gate applies. The verdict still needs the diagnosis, planner and verification agents |
| Plain-words performance requests pointed to `/perf` when no mission is open; optional one-time stop of the first edit (flag `mission_gate`) | `aiperf/intent.py`, `prompt_submit` hook | Implemented; English word list, advice only by default; effect on a model not measured yet |
| No project change while a mission is open and its goal is unconfirmed or changed after confirmation; a light mission may go on with a provisional goal, marked in the record and the report (D-037) | `pre_edit` and `pre_bash` hooks, `aiperf/shellwrite.py: unconfirmed`, `aiperf/state.py: may_work` | Implemented |
| The record that code keeps after `/perf`: opened before the first command, every command, number and version entered, closed at the end of the turn with a verdict for each change (D-038) | `aiperf/trace.py`, `perfctl finish`, `prompt_submit`, `pre_bash`, `post_bash` and `stop_gate` hooks (flags `trace`, `trace_loop`, `trace_guide`) | Implemented; tested by script, not yet in a real session |
| What perfctl's commands do while the record of `/perf` is open: a few work on a plain command, the others say what to do instead (D-040) | `aiperf/inrecord.py`, `perfctl.py: _in_record`, `trace.py: where` | Tested by script; no model run yet |
| The steps of a job with a state each, and the record as proof: sizes, order, reasons (with the source of each figure in them, `figures.py`), what was left, how sure the numbers are, the way to repeat it (D-040, `docs/COMPONENTS.md`) | flag `proof`, `aiperf/steps.py`, `aiperf/proof.py`, `perfctl steps`, `step`, `limit`, `next`, `reproduce` | Implemented; tested by script, not yet in a real session |
| Every key takeaway of the book, what brings it into a job, and the checks that fit the largest measured part (D-041) | `aiperf/settings.py`, `aiperf/takeaways.py`, `spec/takeaways.json`, `spec/checklist.json` | Tested by script, one case or more for each of chapters 2 to 20; no model session, no GPU |
| The working practices of the book beside the steps: which apply, and what the record shows (D-041) | `aiperf/practices.py`, `spec/practices.json` | Tested by script; no model session |
| A quiet route: no advice during the work; one listed agent for all 43 (D-039) | flag `quiet`, `agents/specialist.md`, `perfctl agent`, `aiperf/delegation.py: typed` | Implemented; tested by script, not yet in a real session |
| Protections stay on where others use the system | `aiperf/liveload.py: protects_others`, `pre_bash` hook | Implemented; works from a list of words |
| An agent that did not do the work reads the finished record | `perfctl review` (flag `checker`) | Implemented, off by default; not tried with a model |
| With flag `trace` off: the record of a system opens from its first benchmark: numbers in JSON or sentences, the field and the target from the user's words | `post_bash` hook, `aiperf/nudge.py`, `aiperf/fields.py` | Implemented; checked with made-up and recorded output, not yet in a real session |
| Shell writes held to the edit rules | `aiperf/shellwrite.py`, `pre_bash` hook | Implemented, including git commands that change the working tree, downloads and archives; cannot see writes made inside a program |
| Prometheus and DCGM readers | none in perfctl | Planned (agents can run `dcgmi dmon` or `curl` through Bash) |
| Multi-node inventory and launch: per-node probe and merge (odd node out), srun inside your allocation, Kubernetes Job manifest, fake local nodes; slowest-rank outcome, rank spread, node-set fingerprint in the verdict; NCCL transport per host | `aiperf/platforms/cluster.py`, `aiperf/fakelaunch.py`, `perfctl inventory --cluster`, `perfctl cluster` | Implemented; tested on fake local nodes, not validated on a cluster |

## Other parts

- **Skills:** 45 playbooks in `skills/` (method loop plus domain playbooks such as NCCL, KV cache, storage and dataloader).
- **Commands:** 11 in `commands/`, with `/perf` as the front door.
- **Rules:** 8 files in `rules/aiperf/` (a manual install loads only `always.md` into every session; the team commands read the rest). **Schemas:** 8 (breakdown, contract, hand-off, mission, proposal, recipe, run, work order) in `schemas/`. **Contexts:** 5 in `contexts/`.
- **MCP servers:** none. `.claude-plugin/plugin.json` declares skills and commands; agents and hooks load by convention.
- **Tests:** 668 unit tests, 639 labelled engine eval cases (636 pass; the 3 failures are documented gaps in the heavy-job gate), a demo mission, CI on Python 3.9 and 3.12.
- **Benchmark:** lives in the separate repo `umairjavaid/aiperf-bench` and drives this harness from outside.

## A mission

```
/perf -> perfctl doctor -> intake -> human: perfctl confirm-slo
      -> inventory -> baseline -> profile -> rank -> diagnose -> plan (contract)
      -> before run -> change -> after run -> perfctl verdict -> profile again if accepted
      -> perfctl stop-check -> next iteration or stop -> report
```

On reject, the change is recorded in `tried.jsonl` and cannot be retried in the same hardware and software context. If the mechanism metric moves but the outcome does not, the verdict flags `bottleneck_shifted` and the mission returns to profiling. `perfctl next` reads the files to resume a mission.

## Boundaries of what exists

Everything above runs inside one Claude Code session, on one machine, for one project directory. There is no workload registry, scheduler, shared state, remote approval or deployment path. Those are commercial-platform candidates, not gaps in the open engine; see [COMMERCIAL_PLATFORM.md](COMMERCIAL_PLATFORM.md).

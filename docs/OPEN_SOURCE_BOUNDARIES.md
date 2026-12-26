# Open-source boundaries

Source of truth: [CHARTER.md](CHARTER.md), Parts 2, 3 and 10. Changing a boundary on this page needs the owner's approval.

## License

This repository is MIT licensed (owner's decision, 2026-12-24, D-011). The model is open core: this repo is the complete core, and a proprietary product may be built on top of it in a separate repository. No proprietary code, no license keys and no feature switches for paying users go in here.

## The rule in one line

Anything that makes one optimization mission better, safer or more reliable belongs in this repository. Anything that coordinates many independent workloads or teams is a candidate for the separate commercial platform.

## Always open source

- **Optimization intelligence:** every agent, skill, playbook, diagnosis method and optimization strategy, across hardware, OS, containers, Kubernetes workloads, frameworks, kernels, distributed training and inference.
- **Optimization execution:** profiling, diagnosis, planning, experiments, benchmarking, evaluation, baselines, iteration, local resume and local history.
- **Deterministic infrastructure:** `perfctl`, contracts, verdicts, baseline ratchet, stop rules, resource guards, safety gates, human approvals, local audit trail, correctness checks.
- **Single-workload improvements:** multi-GPU and multi-node support for one distributed workload, telemetry readers, hardware detection, version-control snapshots, automatic rollback, built-in correctness checks, reproducible evaluation.

The engine must run locally, on the user's own machines and private repositories, with the user's own model access, with no account or hosted service from us.

## Never do

- Move an agent, skill or profiler into a paid package because it is valuable.
- Put verification, safety or correctness behind a subscription.
- Add usage limits to local optimization.
- Make an individual mission depend on the commercial platform or any hosted service.
- Fork or privately replace the optimization logic in the commercial repository.

## Classifying a request

Every feature is classified before it is built (charter Part 8):

| Class | Test | Lives in |
| --- | --- | --- |
| OPEN SOURCE CORE | improves one mission, or its safety, correctness or reliability | this repo |
| SHARED INTERFACE / INTEGRATION | a stable CLI or JSON contract another system can call | this repo, documented in [COMPATIBILITY.md](COMPATIBILITY.md) |
| COMMERCIAL PLATFORM | manages many independent workloads, teams or shared GPUs | separate repo, after validation |
| CONSULTING / CUSTOMER IMPLEMENTATION | one customer's recipes, setup or integration | engagement repo, never a private engine fork |
| NOT NECESSARY | duplicates existing work, adds a service without a validated multi-workload problem, or only re-skins local data | not built |

A dashboard that only shows local mission history is NOT NECESSARY as a paid feature (charter Rule 4).

## Current components, classified (2026-12-24)

| Component | Class | Note |
| --- | --- | --- |
| 39 agents and 4 leads (`spec/roster.json`, `agents/`) | Open source core | all have a caller |
| 45 skills, 8 rule files, 3 contexts | Open source core | |
| 11 commands, `/perf` front door | Open source core | |
| 10 hook scripts (`scripts/hooks/`, `hooks/hooks.json`) | Open source core | safety gates stay free |
| `perfctl` and `scripts/aiperf/` | Open source core | including memory, metrics, regress, session |
| `perfctl --json` output, `.perf/` layout, `schemas/`, exit codes | Shared interface | not yet versioned; see [COMPATIBILITY.md](COMPATIBILITY.md) |
| Headless run (`perfctl session -- claude -p "/perf ..."`) | Shared interface | what a future scheduler would call |
| `evals/`, `tests/`, `examples/` | Open source core | |
| `install.sh`, `scripts/install.py`, `.claude-plugin/plugin.json` | Open source core | |
| Snapshots and automatic undo, output comparison, `capture-pair`, shell-write rules | Open source core | safety and correctness of one mission |
| `aiperf-bench` (separate repo) | Open source core (benchmark) | its sealed holdout key stays private by design |
| Isolation, workload correctness checks, mission storage and traces ([DESIGN_PROPOSALS.md](DESIGN_PROPOSALS.md)) | Open source core | proposed; safety and correctness of one mission |
| Commercial platform code | none exists | correct for this stage |
| `evals/baseline.json` | Open source core | the ratchet; the 3 known gaps are named in it |

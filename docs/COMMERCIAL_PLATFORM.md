# Commercial platform (future)

Status: **Planned. Nothing is built, and nothing should be until customer validation (charter Part 5, P3) shows demand.** Source of truth: [CHARTER.md](CHARTER.md), Product B.

## The problem it would solve

An organization with, say, 100 GPUs, 15 training jobs, 10 inference services and several teams can use the open engine on any one workload. What it cannot do with the open engine is discover workloads, decide which need attention, schedule experiments on shared GPUs without collisions, notice regressions between missions, and share what worked across teams. The 2026-12-19 audit confirmed that nothing in the engine touches more than one project directory or one machine.

## Candidate capabilities, smallest useful order

| # | Capability | Why open source does not cover it | Depends on |
| --- | --- | --- | --- |
| 1 | Workload registry: jobs, services, repos, owners, hardware, SLOs, prod or staging | the engine creates one `.perf/` per directory and knows no others | nothing |
| 2 | Telemetry watcher: DCGM and Prometheus rules that run without a model | watching must be cheap; agents are expensive | 1; the open engine's telemetry readers (P1) |
| 3 | Mission scheduler and headless runner with budgets | the engine starts only when a person starts it | 1, 2; `perfctl regress`, `perfctl next`, headless `claude -p` |
| 4 | GPU experiment queue: placement, priorities, GPU-hour budgets, isolation from production | `aiperf/guard.py` caps one job on one host | 3 |
| 5 | Shared optimization state: missions, baselines, ledgers, memory | memory is one JSONL file per user | stable JSON contracts |
| 6 | Cross-team knowledge with provenance, de-duplication and per-client isolation | same | 5 |
| 7 | Remote approvals, policies, RBAC, audit export | local approvals only work at the terminal | 5; keeps the rule that only humans approve |
| 8 | Notifications | same | 7 |
| 9 | Deployment: reviewed PRs, staged rollout, post-deploy regression check | the engine stops at a verified sandbox change | 3, 7 |

Items 3 and part of 2 are thin glue around existing CLI commands. Items 1, 4, 5, 6 and 7 are a real system.

## Rules for building it

- Separate repository under a proprietary license; this repo stays MIT (D-011). It calls the open engine only through the interfaces in [COMPATIBILITY.md](COMPATIBILITY.md).
- It never forks or replaces optimization logic. A local multi-GPU mission must stay possible without it.
- Build the smallest piece that a paying customer has asked for, one at a time.
- Pricing on managed workloads, clusters or GPU spend; not per seat. No prices before discovery and unit economics.

## Gate to start

All of: the open engine has public datacenter evidence ([VALIDATION.md](VALIDATION.md)); at least a few paid engagements with organizations running many GPU workloads; those customers describe the same recurring operational problem and say they would pay for continuous management. The owner approves the start.

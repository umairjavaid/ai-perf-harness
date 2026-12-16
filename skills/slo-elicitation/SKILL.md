---
name: slo-elicitation
description: Turning a user's goal into confirmed, measurable SLO targets, guards, constraints and budget in .perf/mission.json, with persona-aware defaults for non-AI users. Use at mission intake.
---

# SLO elicitation

Every target is a number the user confirmed, measurable with a named metric and a test.

## Persona and task typing

| Persona | Talk about | Never ask about |
| --- | --- | --- |
| Non-AI user | outcomes, time, money | kernels, regimes, parallelism |
| AI engineer / researcher | metrics, profiles, trade-offs | |
| Infra / SRE | SLOs, capacity, incidents | |
| Manager | cost, timeline, risk | |

Task types: deploy, speed up training, speed up inference, cut cost, plan hardware, debug a failure, review code, monitor.

## Targets by task

- **Training**: step time or samples/s per GPU; time-to-train; scaling efficiency; guard: loss curve within tolerance at step K, peak memory.
- **Inference**: TTFT p95, TPOT p95, end-to-end p99, goodput (req/s per GPU meeting SLO), cost per million tokens; guard: eval accuracy floor, output equivalence.
- **Cost**: cost per run or per million tokens; guard: the latency SLO.
- **Energy**: performance per watt; guard: throughput.

## Defaults for non-AI users (state them and ask for a yes)

- Chat model: TTFT p95 <= 1 s, TPOT p95 <= 50 ms, accuracy unchanged on a 200-prompt golden set.
- Batch job: finish within the stated window at the lowest cost.

## mission.json fields to fill

`slo.outcome_metric`, `slo.direction`, `slo.target` (or `slo.target_ratio_to_baseline`, for example 0.6 for "40% faster"; perfctl fills in `target` when the baseline is set), `slo.unit`, `guards[]` (name, kind `max`/`min` or relative `max_increase[_pct]`/`max_decrease[_pct]`, limit; prefer relative limits for loss and accuracy), `constraints.allowed_changes`, `constraints.forbidden_changes`, `budget.max_iterations`, `budget.max_gpu_hours`, `budget.deadline`, `environment.sandbox_host`, `environment.sandbox_kube_contexts`. Then set `confirmed_by_user: true` and `status: "active"` only after the user says yes. The `post_write` hook refuses an active mission without confirmation.

---
name: slo-elicitation
description: Turning a user's goal into confirmed, measurable SLO targets, guards, constraints and budget in .perf/mission.json, with persona-aware defaults for non-AI users. Use at mission intake.
disable-model-invocation: true
---

# SLO elicitation

Every target is a number the user confirmed, measurable with a named metric and a test.

## One question at most

If the goal already states a metric and a number ("p95 under 2 s", "40% faster", "fit on my 6 GB card"), draft the mission and ask nothing. Otherwise propose the target, the guards and the budget in one plain sentence and ask for a yes. Set `task_type` (it decides which agents and checklist items apply: use a word with `train` for training, `infer`, `serve` or `deploy` for inference).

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
- **Inference**: the targets depend on the model type (`perfctl model show`, or `model_type` in `.perf/workload.json`); never assume a language model.
  - LLM serving: TTFT p95, TPOT p95, end-to-end p99, goodput (req/s per GPU meeting SLO), cost per million tokens; guard: eval accuracy floor, `perfctl distmatch` on token probabilities.
  - Classifier, detector, embedding or speech model behind Triton, TorchServe or ONNX Runtime: request latency p95 or p99 at the batch size clients send, requests or items per second; guard: top-1 accuracy or mAP on a fixed labelled set, or `perfctl distmatch` on class probabilities.
  - Recommender: ranking latency p99 at the query rate, candidates scored per request; guard: AUC or NDCG on a fixed held-out set.
  - Image, video or audio generation: seconds per image at the resolution and step count, images per second; guard: a quality score on fixed prompts with fixed seeds.
- **Cost**: cost per run or per million tokens; guard: the latency SLO.
- **Energy**: performance per watt; guard: throughput.

## Defaults for non-AI users (state them and ask for a yes)

- Chat model: TTFT p95 <= 1 s, TPOT p95 <= 50 ms, accuracy unchanged on a 200-prompt golden set.
- Image or text classifier behind an API: p95 request latency <= 100 ms at the current request rate, top-1 accuracy unchanged on a fixed labelled set.
- Image generation: seconds per image at the current resolution and steps 30% lower, quality score unchanged on a fixed prompt set.
- Batch job: finish within the stated window at the lowest cost.

## mission.json fields to fill

`slo.outcome_metric`, `slo.direction`, `slo.target` (or `slo.target_ratio_to_baseline`, for example 0.6 for "40% faster"; perfctl fills in `target` when the baseline is set), `slo.unit`, `guards[]` (name, kind `max`/`min` or relative `max_increase[_pct]`/`max_decrease[_pct]`, limit; prefer relative limits for loss and accuracy), `constraints.allowed_changes`, `constraints.forbidden_changes`, `budget.max_iterations`, `budget.max_gpu_hours`, `budget.deadline`. Leave `status` as `draft`.

You cannot confirm the SLO yourself. Show the user the targets, guards and budget in plain words and ask them to run `! perfctl confirm-slo --by <name>`. That records what they saw and activates the mission. If the SLO, guards, budget, constraints or thresholds change later, the confirmation lapses and the user must confirm again. Sandbox marks are also the user's: `! perfctl sandbox --host on` or `--kube-context <ctx>`.

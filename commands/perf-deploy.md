---
description: Get a model serving with sensible defaults (engine choice, memory fit, health checks, load test), then hand it to the tuning loop. Built for non-AI users.
argument-hint: "[model and where it should run]"
---

Request: $ARGUMENTS

1. Run `/perf-intake` first if no confirmed mission exists; for non-AI users, propose SLO defaults and get a yes.
2. Use the `deployment` agent with `inference-serving-tuning` and `workload-memory-estimation`: memory fit, engine choice with a one-line reason, first configuration, health check, streaming endpoint, all in the sandbox.
3. Use `baseline-benchmark` for a realistic load test and set the baseline.
4. Deploying to a real cluster is a live change: Guardrails, then the human's approval, then the orchestrator applies it.
5. Offer `/perf-mission` to tune against the SLO.

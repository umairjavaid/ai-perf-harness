---
description: Get a model serving with sensible defaults (engine choice, memory fit, health checks, load test), then hand it to the tuning loop. Built for non-AI users.
argument-hint: "[model and where it should run]"
disable-model-invocation: true
---

`perfctl` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perfctl.py"`.

Request: $ARGUMENTS

1. If no confirmed mission exists, call `intake` once; for non-AI users it proposes SLO defaults in one sentence. The user confirms with `! perfctl confirm-slo --by <name>`.
2. Run `perfctl doctor` and `perfctl inventory`. Use the `deployment` agent with `inference-serving-tuning` and `workload-memory-estimation`: memory fit against the RAM and VRAM budget from `perfctl preflight` (if the model does not fit the card, `quantization` proposes a smaller variant first), engine choice with a one-line reason, a recipe from `perfctl recipe init --kind vllm|sglang`, health check, streaming endpoint. The server starts only through `perfctl capture` or `perfctl guard`.
3. Use `baseline-benchmark` for a realistic load test and set the baseline.
4. Deploying to a real cluster is a live change: Guardrails, then the human's approval, then the orchestrator applies it.
5. Offer `/perf` to tune against the SLO.

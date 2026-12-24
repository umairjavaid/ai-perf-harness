---
name: structured-output-performance
description: Finding and cutting the cost of JSON-schema, regex, grammar and tool-call constrained decoding - grammar compile time in TTFT, per-token mask time in TPOT, schema design and backend choice. Use when a server is slower with structured output or tool calling than without.
---

# Structured output

Outside the book. Not yet validated on a real deployment.

## Two separate costs

1. **Compile** the schema or grammar once per distinct schema. It shows up in **TTFT**, and only for schemas not cached.
2. **Mask** the vocabulary at every token on the CPU. It shows up in **TPOT**, and on small models or large batches it can leave the GPU waiting.

So measure three runs with the same prompts and the same output length: unconstrained, constrained with one repeated schema (mask cost), constrained with a new schema per request (mask plus compile). Compare TPOT for the first two and TTFT for the last two. Compare time per token, not per request: the constraint also changes how many tokens the model writes.

Confirm with `py-spy` on the engine process (frames of the grammar library) and GPU idle gaps between decode steps in the timeline.

## Fixes by cause

| Cause confirmed | Change to test |
| --- | --- |
| compile dominates, few schemas | reuse the exact same schema text so the cache hits; warm the schemas at start |
| compile dominates, tool list differs per request | send a stable tool set in a stable order; a backend with lazy compilation |
| masking dominates | another backend (vLLM: `--structured-outputs-config.backend xgrammar` or `guidance`; the default `auto` picks per request); a newer engine version; fewer CPU-starved workers (see `host-numa-tuning`) |
| schema explodes | remove large `minItems`/`maxItems` ranges, deep nesting, wide `anyOf` and complex regex; validate those rules in the application |
| many whitespace tokens | compact JSON (the backend's option to disallow free whitespace) |

Backends differ in which schema features they support and may fall back silently: read the server log for the backend really used, and keep it fixed between before and after.

XGrammar-2's authors report large gains from lazy compilation and caching for changing tool sets; those are the developers' own benchmarks, so treat them as a reason to test, not as an expected gain.

## Guards

Share of outputs that parse and match the schema (must stay 100% when enforced), task accuracy (a constraint can lower answer quality), p99 TTFT with a cold schema.

Sources: [vLLM structured outputs](https://docs.vllm.ai/en/v0.35.0/features/structured_outputs/), [vLLM on structured decoding](https://vllm.ai/blog/2025-01-14-struct-decode-intro), [XGrammar-2](https://arxiv.org/pdf/2601.04426).

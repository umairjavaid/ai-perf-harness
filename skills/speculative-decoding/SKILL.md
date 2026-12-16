---
name: speculative-decoding
description: Producing more tokens per decode step - draft-model speculative decoding, EAGLE, Medusa, n-gram/self-speculation - plus acceptance-rate math and optimized decode kernels. Use when decode (TPOT) dominates and outputs must stay equivalent.
---

# Speculative decoding

## When it helps

Decode is memory bound at small batch: each step reads all weights for one token per sequence. Speculation verifies k draft tokens in one target pass. It helps most at low to moderate batch sizes and hurts when the GPU is already compute bound at high batch.

## Expected speedup

With acceptance rate a per token and k draft tokens, expected tokens per target step = (1 - a^(k+1)) / (1 - a). Subtract draft cost. Measure a on real prompts; it depends heavily on the domain.

## Options

- Draft model (same tokenizer, ~10-20x smaller).
- EAGLE / EAGLE-3 heads trained on the target's hidden states (high acceptance).
- Medusa multi-head decoding.
- N-gram / prompt lookup for repetitive outputs (code edits, RAG with quoting).

## Correctness

Standard speculative sampling preserves the target distribution; verify with greedy output equivalence on a golden set and distribution checks for sampling. Correctness & Numerics owns the guard.

## Mechanism metrics

Acceptance rate, mean accepted length, TPOT p50/p95, draft overhead share.

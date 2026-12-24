---
name: lora-serving
description: Serving and training with LoRA adapters fast - merged against dynamic adapters, adapter slots and rank limits, cold adapter loads, routing by adapter, prefix cache per adapter, and adapter training cost. Use when a deployment serves one or many LoRA adapters or a fine-tune uses them.
---

# LoRA adapters

Outside the book. Not yet validated on a real deployment. Check flag names against the installed engine's version.

## First question: merge or keep separate

- **One adapter, or one that takes nearly all traffic**: merge it into the weights. No adapter work per token, but the merged weights are a second full copy to store and roll out. After a merge into quantized weights, re-check accuracy.
- **Many adapters on one base model**: keep them separate and batch across adapters. Memory grows with slots x rank, not with full models.

Measure before choosing: the same load on the base model, on one adapter and on the real adapter mix. The gap between the first two is the adapter arithmetic; the gap between the last two is loading, eviction and poorer batching.

## What to look at (vLLM names)

| Symptom (measured) | Likely cause | Change to test, one contract each |
| --- | --- | --- |
| high memory, small KV cache, all adapters small | `--max-lora-rank` far above the largest rank loaded: slots are sized for it | set it to the highest rank in use |
| TTFT spikes for rarely used adapters | the adapter is loaded from disk or host memory on first use | more GPU slots (`--max-loras`), more host copies (`--max-cpu-loras`), preload the frequent ones, local disk |
| requests wait although the GPU has room | more distinct adapters in the queue than GPU slots, so a batch cannot mix them | more slots, or route each adapter to a subset of replicas |
| prefix cache hit rate falls after adding adapters | a cached prefix is only valid for the adapter that made it | sticky routing by adapter, then by session |
| adapter arithmetic visible in the profile | LoRA applied to many modules | adapters trained on fewer target modules (needs retraining and an accuracy guard) |

Loading adapters at run time (`VLLM_ALLOW_RUNTIME_LORA_UPDATING`) is a security risk by vLLM's own documentation: only in an isolated, trusted environment, and `guardrails-governance` decides.

## Training

LoRA cuts optimizer state and gradients to the adapter, so the profile changes shape: the frozen forward and backward passes dominate, and optimizer or gradient all-reduce fixes buy little. Look at the data pipeline, attention implementation, activation memory and batch size first. A higher rank or more target modules is a quality decision with its own accuracy guard, not a speed setting.

## Guards

Task accuracy per adapter (not only the base model), p99 TTFT for a cold adapter, peak GPU memory. For a merge, compare outputs with the unmerged adapter (`outputs` in the recipe, or `perfctl distmatch`).

Source: [vLLM LoRA documentation](https://docs.vllm.ai/en/v0.35.0/features/lora/).

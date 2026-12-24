---
name: rl-post-training
description: Speeding up reinforcement-learning post-training (GRPO, PPO and similar) - splitting a step into rollout, reward, training and weight sync, stragglers, colocated against separate GPUs, asynchronous rollouts and staleness. Use when a training job generates its own samples with an inference engine.
---

# RL post-training

Outside the book. Not yet validated on a real job.

## The step is a pipeline, so break it down first

`rollout (inference) -> reward or environment -> advantage -> train -> weight sync -> rollout`

Get wall time per phase and GPU idle time per role before anything else. Generation is often the largest part with long reasoning outputs, but do not assume it: slow reward code, sandboxes or tool calls can hold every GPU while no kernel runs.

The outcome metric is **time to a reward level**, or samples trained per hour at an unchanged learning curve. Tokens per second in the rollout engine is a mechanism metric only.

## Fixes by phase

| Phase that dominates | Look at | Change to test |
| --- | --- | --- |
| rollout, GPUs busy | engine settings as in `inference-serving-tuning` | larger rollout batch, prefix caching (samples of one prompt share it), quantized or speculative rollouts with a check on the policy |
| rollout, GPUs mostly idle at the end | output length spread: a synchronous step waits for the longest sample | length cap from the measured distribution, continuous refill, asynchronous rollouts |
| reward or environment | CPU profile of the reward function | parallel workers, batched reward model, timeouts, start scoring as samples finish |
| train | the normal training playbook | `distributed-parallelism`, `gpu-memory-management` |
| weight sync | bytes sent and transport | GPU-to-GPU broadcast in large buckets instead of files; adapter-only sync with LoRA |
| switching roles on the same GPUs | time to free and rebuild the KV cache, load and unload weights | keep weights resident, or separate the roles onto different GPUs |

**Colocated** (one pool switches between rollout and training) needs fewer GPUs but one role always waits. **Separate pools** overlap the phases, and the split must match the measured phase times, or the smaller pool sets the pace.

**Asynchronous rollouts** remove the wait but train on samples from older weights. Bound the staleness (maximum versions behind, or a correction), and judge by reward per hour, never by throughput alone.

## Guards

Reward or evaluation score at a fixed number of samples (several seeds: RL noise is large), KL to the reference policy, share of truncated samples, agreement between the engine's and the trainer's log probabilities. A mismatch there means the speedup changed the algorithm.

Source: [Hugging Face, lessons from 16 open-source RL libraries](https://huggingface.co/blog/async-rl-training-landscape).

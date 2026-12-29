---
name: inference-serving-tuning
description: Deploying and tuning LLM serving engines (vLLM, SGLang, TensorRT-LLM, Dynamo, llm-d) for goodput. Use for any serving deployment or latency/throughput SLO work.
disable-model-invocation: true
---

# Inference serving tuning

Every serving agent is judged on goodput: requests per second per GPU that meet the SLO.

## First deployment (Deployment agent)

1. Memory fit: weights (params x bytes per param) + KV cache at target concurrency + activations and overhead (~10-20%). See `workload-memory-estimation`.
2. Engine: vLLM or SGLang for general use and fast iteration; TensorRT-LLM for maximum NVIDIA-specific performance; Dynamo or llm-d for multi-node disaggregated serving.
3. Start from engine defaults, health check, streaming endpoint, then baseline under a realistic load test.

## Knobs by symptom (book table 16-1 style)

| Symptom | First suspects | Agent |
| --- | --- | --- |
| High TTFT under load | queueing, long prefills blocking, no prefix reuse | Batching & Scheduling, KV Cache, Disaggregation |
| High TPOT | small decode batch, memory-bound decode, no speculative decoding | Batching, Decoding, Inference Quantization |
| KV preemptions or swaps | KV memory too small, max_num_seqs too high | KV Cache, Memory fit |
| Low prefix-cache hit rate | prompts not normalized, routing not cache-aware | Application-Level, Disaggregation |
| p99 spikes | admission control missing, noisy neighbors, cold starts | SLO & Admission, Autoscaling |
| Uneven GPU load (MoE) | expert imbalance | MoE Routing |

## vLLM examples (one per contract)

`--max-num-seqs`, `--max-num-batched-tokens`, `--enable-chunked-prefill`, `--enable-prefix-caching`, `--gpu-memory-utilization`, `--tensor-parallel-size`, `--kv-cache-dtype fp8`, `--speculative-config`, `--quantization`.

## Beyond the engine

- Disaggregate prefill and decode when interference hurts the SLO; size pools by the ratio of prefill to decode work.
- Admission control and QoS tiers so overload sheds low-priority work early instead of breaking everyone's p99.
- Autoscale with warm spares; cut model load time (local weights cache, safetensors, CUDA Graph prewarm).
- Application level: shorter prompts, prefix-stable templates, model cascades (small model first), request coalescing.
- Repeated requests: debouncing waits a moment for a user's quick repeats, coalescing answers equal requests once. The wait counts towards TTFT.
- Users who left: work for a closed or timed-out request should stop. Test it on a copy: ask for a very long answer, once streamed and once not, drop the client after a second, and watch the running-requests gauge (`vllm:num_requests_running`; SGLang `sglang:num_running_reqs`, only with metrics enabled). If it stays up, look for a proxy or client that keeps the upstream connection open. Do not count cancelled requests as finished work.
- Hotspots: if TPOT rises while prefill GPUs are idle, decode is too small, and the reverse if TTFT rises. Move workers between the pools before adding any.

For Dynamo deployments (router, Planner, simulation tools), see [dynamo.md](dynamo.md).

## Measuring

Report TTFT, TPOT, p50/p95/p99 end to end, throughput, goodput and cost per million tokens at a fixed arrival rate and length mix. Engine metrics to capture as mechanisms: running/waiting requests, KV usage, preemptions, prefix hit rate, batch size, spec-decode acceptance rate.

## Serving on TPU

vLLM runs on TPU through its XLA backend, and JetStream serves JAX models. The same symptoms apply, plus two of TPU's
own: every new (batch, sequence) shape compiles, so the engine pads requests into buckets (a recompile under load shows
as a latency spike), and HBM per chip is small on v5e (16 GB), so the KV cache budget is tight. Warm every bucket before
timing and check `compiles` stays flat during the load test.

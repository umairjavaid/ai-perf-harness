---
name: workload-memory-estimation
description: Back-of-envelope memory and compute estimates for training and serving - weights, gradients, optimizer state, activations, KV cache, FLOPs per token, GPU count. Use for sizing hardware, capacity plans, deployment memory fit and SLO defaults.
---

# Workload memory and compute estimation

## Training memory per GPU (mixed precision, AdamW)

- Weights BF16: 2 bytes x P
- Gradients BF16: 2 x P
- Optimizer (FP32 master + 2 moments): 12 x P
- Total states ~16 x P bytes, divided by the FSDP/ZeRO shard count
- Activations: grows with batch x seq x hidden x layers; reduce with checkpointing

An 8B model: ~128 GB of states before sharding; across 8 GPUs with FSDP about 16 GB per GPU plus activations.

## Training compute

FLOPs ~ 6 x P x tokens (forward + backward). Time = FLOPs / (GPUs x peak FLOPS x MFU). Use MFU 35-50% for a healthy dense transformer run as a planning number, then measure.

## Inference memory

Weights: P x bytes per param (BF16 2, FP8 1, INT4 0.5). KV per token: see `kv-cache-engineering`. Add 10-20% for activations, CUDA Graphs and fragmentation.

## Inference compute

Forward FLOPs ~ 2 x P per token. Decode at small batch is memory bound: tokens/s per sequence ~ HBM bandwidth / weight bytes. Prefill is compute bound.

Always label these as estimates and replace them with measurements as soon as a baseline exists.

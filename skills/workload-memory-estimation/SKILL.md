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

## Memory for other model types

Check the model type first (`perfctl model show`); the transformer formulas above do not fit every model.

- **CNN or vision classifier**: weights plus activations, which scale with batch x resolution. Activations of the largest layer output (batch x channels x height x width x bytes) usually set the peak; at inference only one or two layers' outputs live at once.
- **Recommender**: embedding tables dominate. Each table is rows x dimension x bytes (FP32 4, FP16 2, INT8 1); a 100 M-row table at dimension 128 in FP32 is 51 GB. Dense layers are small. Sharding, a hot-row cache and reduced-precision tables decide what fits.
- **Diffusion**: every component counts: the denoiser (UNet or transformer), the text encoders and the VAE, plus activations at the resolution, which grow with height x width. Offloading the text encoders after encoding is often the first fit fix.
- **Classic ML (trees, linear models)**: model size from the library's own report (for example the booster's dump size); the request batch and feature matrix are the rest.

## Inference compute

Forward FLOPs ~ 2 x P per token. Decode at small batch is memory bound: tokens/s per sequence ~ HBM bandwidth / weight bytes. Prefill is compute bound.

Always label these as estimates and replace them with measurements as soon as a baseline exists.

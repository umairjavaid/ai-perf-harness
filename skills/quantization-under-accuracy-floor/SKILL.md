---
name: quantization-under-accuracy-floor
description: Lowering precision for speed and memory in training and inference (BF16, FP8, FP4, INT8, GPTQ, AWQ, torchao, Transformer Engine, QAT) while proving the accuracy floor holds. Use for any precision change.
disable-model-invocation: true
---

# Quantization under an accuracy floor

The accuracy floor is a guard in the contract, measured on a fixed evaluation set before and after.

## Ladder (try in order)

1. Training: BF16 autocast; FP8 with Transformer Engine (delayed or current scaling) on Hopper+; check loss curve against BF16 for the first N thousand steps.
2. Inference weights only: FP8 weights, then INT4 weight-only (AWQ, GPTQ) for memory-bound decode.
3. Weights and activations: W8A8 (FP8 or INT8 SmoothQuant), then FP4 (NVFP4/MXFP4) on Blackwell.
4. KV cache FP8 (see `kv-cache-engineering`).

## Workflow

- Calibrate on representative data (a few hundred samples from the real distribution).
- Fuse quantize/dequantize into adjacent kernels; check that the engine uses native low-precision GEMMs and not dequantize-then-BF16.
- Evaluate: task accuracy (the user's metric), perplexity on a held-out set, and output agreement on a golden prompt set.
- Tools: torchao (`quantize_`, float8 training), TensorRT Model Optimizer, llm-compressor, AutoAWQ, GPTQModel, engine-native options.

## Guard examples

`{"name": "eval_accuracy", "kind": "min", "limit": 0.712}`, `{"name": "ppl", "kind": "max", "limit": 6.05}`, `{"name": "golden_agreement", "kind": "min", "limit": 0.98}`.

For serving, also compare the token distribution with the stock model: `perfctl distmatch --ref stock.jsonl --cand quant.jsonl --row` gives `dist_kl_ub` and `dist_top1_agree` to use as guards. Loosen `--max-kl` for an intended approximation and say why in the contract; a benchmark score alone can miss a moved distribution (see numerical-correctness).

## On the device

For an edge target, calibrate INT8 on inputs captured on the device and check the accuracy floor on the device's own
outputs, not the server's: TensorRT and TFLite kernels round differently. Latency and energy per inference come from
the edge recipe (`perfctl recipe init --kind trtexec|tflite`). See the edge-deployment skill.

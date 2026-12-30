# Decode patterns at small batch

Token-by-token decode at batch 1 to 8 is usually memory bound on the weights and launch bound on everything else. These patterns come from published results on a small model (Qwen3-0.6B on one Blackwell GPU, 512 to 1,016 tokens per second over ten sessions) and from the counters that explained them. Each is a candidate to measure, never a fix to assume.

## Read fewer bytes before reading them faster

Bandwidth tuning in that study raised utilization from 58% to 68% of peak over four sessions; INT8 weights halved the bytes and gained as much in one. When the weight read is the bottleneck and the bandwidth is already near the ceiling, weight-only quantization (see quantization-under-accuracy-floor) beats more tiling. Do the arithmetic first: bytes per step divided by achieved bandwidth is the floor for the step time.

## Fusions that paid off

| Pattern | What it removes | Watch for |
| --- | --- | --- |
| RMSNorm fused into the next matrix-vector product, each block recomputing the norm | a launch and a round trip of the normalized vector | works while the vector fits one tile; a group-wise INT4 layout needed a two-phase version |
| QK norm, rotary embedding and KV-cache write in one kernel, one block per head | three launches per layer | under GQA give each KV head one writer |
| Split-K decode attention (heads x sequence chunks, then a merge) | idle SMs when there are fewer heads than SMs | size the chunk count from the maximum sequence length, never a constant |
| Argmax (greedy sampling) inside the CUDA graph | a launch and a sync per token | greedy only; keep the sampling path for other decoders |
| Several decode steps captured in one CUDA graph | per-token graph launches | any model change silently invalidates the capture; re-capture on change |
| Pre-allocated decode metadata (pinned buffers reused per step) | host allocation per token | the shapes must stay inside the buckets |

Ready-made kernels to try before writing one: FlashMLA (multi-head latent attention, DeepSeek-style models), ThunderMLA (the same attention as one fused megakernel: fewer launches, less tail effect), FlexDecoding (PyTorch FlexAttention with a KV cache). Each fits certain models and GPU generations, so check that first.

## Before a whole-model persistent kernel

A cooperative-groups kernel for the whole forward pass promised to save about 200 microseconds of launches per step and cost 700 microseconds of slower matrix-vector products plus 130 of grid syncs: throughput fell 91%. Write the cost side down before building one: parallelism lost to co-residency limits, grid-wide sync cost per layer, and register pressure. Build it only if the arithmetic says the saving wins.

## Parameter tuning comes last

In that study parameter tuning (warps, block sizes) won 1 time in 5 and CPU-side changes 0 times in 7 on a GPU-bound loop. Use `perfctl search` (or a sweep) for parameters once the structure is right, and close a within-noise result as a reject.

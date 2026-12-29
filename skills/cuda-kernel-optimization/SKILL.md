---
name: cuda-kernel-optimization
description: Regime-specific CUDA and Triton kernel fixes. Use when a profiled hot kernel has a named regime.
disable-model-invocation: true
---

# CUDA kernel optimization by regime

Only work on a kernel that Profiling showed matters, after Kernel Analyst named its regime. Prefer a library (cuBLAS, cuDNN, CUTLASS, FlashAttention, Liger, torch.compile output) before custom code.

## Underutilized

- Grid too small for the SM count: raise blocks, split-K, persistent kernel with a work queue.
- Tail effect: blocks per wave not a multiple of SMs x blocks-per-SM.
- Launch-bound tiny kernels: hand to Launch & Orchestration (CUDA Graphs, fusion).

## Latency bound

- Raise memory-level parallelism: more loads in flight per thread (unroll, multiple accumulators), more warps (occupancy into the 50-75% range is usually enough).
- Asynchronous copies: `cp.async` / CUDA Pipeline API double buffering; TMA on Hopper and later.
- Remove dependent chains; interleave independent work.
- Mix independent math and memory instructions, so a warp has something to issue while a load is on its way. Unrolling costs registers: check for spills.

## Memory bound

- Coalescing: consecutive threads touch consecutive addresses; check sectors/request in ncu (ideal 4 for 32-bit loads per warp of 32).
- Vectorized loads (`float4`, 128-bit) with aligned pointers.
- Shared-memory tiling for reuse; pad to avoid bank conflicts (`[TILE][TILE+1]`).
- Index swizzling (for example XOR of row and column) avoids the same bank conflicts without the padding's memory.
- Fuse producer and consumer kernels so intermediates stay on chip.
- Lower precision of the data moved (BF16, FP8) within the accuracy floor.

## Compute bound

- Use Tensor Cores: dimensions multiples of 8/16, BF16/FP16/TF32/FP8 types, WMMA/MMA, CUTLASS or Triton `tl.dot`.
- Lower precision with Transformer Engine for FP8 scaling; FP4 on Blackwell where accuracy allows.
- Structured 2:4 sparsity where the model supports it.
- INT8: Tensor Core MMA, or DP4A (four INT8 multiply-adds in one instruction) for dot products on the ordinary cores.
- Blackwell: tensor memory (TMEM, about 256 KB per SM) holds the Tensor Cores' accumulators. It has no pointers: TMA fills shared memory, and the `tcgen05` instructions move data on. Use it through CUTLASS before writing it by hand.
- Inspect SASS (`cuobjdump -sass`, `nvdisasm`) for unexpected conversions or spills.
- Inline PTX is the last resort, for an instruction the compiler does not emit. Compare SASS and time before and after, and keep the C++ version as the reference: it ties the code to a GPU generation.

## Triton specifics

- Autotune `BLOCK_M/N/K`, `num_warps`, `num_stages` with `@triton.autotune` keyed on shapes.
- Persistent kernels and warp specialization on Hopper+.
- Profile with Proton; compare against the torch.compile Inductor kernel before keeping yours.

## Decode at small batch

For token-by-token decode at batch 1 to 8, see [decode-patterns.md](decode-patterns.md): fused norm and matrix-vector product, fused QK norm with rotary embedding and KV write, split-K decode attention, multi-step CUDA graphs, and the cost check to make before a whole-model persistent kernel.

## Correctness gate (always)

```bash
# each under: perfctl guard --memory-gb N --device gpu --vram-gb V -- ...
compute-sanitizer --tool memcheck <cmd>; compute-sanitizer --tool racecheck <cmd>
compute-sanitizer --tool initcheck <cmd>; compute-sanitizer --tool synccheck <cmd>
```

Compare against the reference: bit-exact for integer and same-precision changes; `torch.testing.assert_close` with precision-appropriate `rtol/atol` otherwise. A faster kernel that is wrong is rejected outright.

## Kernel Author loop

Generate, compile, sanitize, compare, profile, refine. Stop at the contract target or the attempt limit (default 5 variants), and keep the best verified variant.

## AMD (HIP, Composable Kernel)

On an amd-local platform the same method holds with ROCm tools: `rocprofv3 --stats --kernel-trace` for the kernel table
(`perfctl profile --tool rocprofv3`, its kernel_stats.csv becomes the ranked table), hipBLASLt tuning for GEMMs,
Composable Kernel or Triton (ROCm backend) for custom kernels. Wavefronts are 64 wide on Instinct GPUs, so block sizes
tuned for 32-wide warps may leave lanes idle.

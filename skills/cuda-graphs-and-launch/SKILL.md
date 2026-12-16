---
name: cuda-graphs-and-launch
description: Removing launch and host overhead - CUDA Graph capture (raw and through PyTorch), static memory, graph update, fewer syncs, kernel fusion, device-side scheduling. Use when timelines show many tiny kernels or a saturated CPU launch thread.
---

# CUDA Graphs and launch overhead

## Detect

- Nsight Systems: GPU gaps between short kernels, the CPU thread at 100% in `cudaLaunchKernel`.
- Kernel count per step x ~5 us launch cost compared to step time.
- `torch.profiler`: high "Self CPU" in dispatcher ops, many `aten::` calls under 10 us of GPU time.

## Fix ladder

1. Remove syncs first: `.item()`, `.cpu()`, `print(tensor)`, `torch.cuda.synchronize()` in loops, boolean masks that need host sizes (`nonzero`).
2. Fuse: `torch.compile` (Inductor fuses pointwise and reductions).
3. Capture: `torch.compile(mode="reduce-overhead")` (CUDA Graph trees) or manual `torch.cuda.graphs.CUDAGraph` with static input buffers.
4. Raw CUDA: stream capture (`cudaStreamBeginCapture`), `cudaGraphInstantiate`, `cudaGraphExecUpdate` for parameter changes; conditional nodes for loops; device-launched graphs.
5. Persistent kernels or megakernels with device work queues when the shape of work is dynamic.

## Pitfalls

- Shapes must be static per graph; bucket dynamic shapes (pad sequence lengths to buckets) and keep one graph per bucket.
- Memory: graphs pin their pool; check peak memory as a guard.
- Captured collectives need NCCL support for graph capture and a fixed communicator.
- Any host sync inside the captured region breaks capture.

## Mechanism metrics

Kernel launches per step, CPU launch time per step, GPU idle between kernels (ms per step).

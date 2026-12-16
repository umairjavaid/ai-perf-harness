---
name: pytorch-hygiene-checklist
description: The cheapest PyTorch fixes first - hidden host syncs, Python overhead, TF32/BF16 instead of FP32, fused optimizers, SDPA/FlexAttention, channels-last, NVTX - with how to detect each. Use first on any PyTorch training or inference code.
---

# PyTorch hygiene checklist

Framework waste is the cheapest fix. Check each item with evidence from the profiler, not by reading code alone.

| Item | Detect | Fix |
| --- | --- | --- |
| Hidden syncs | `torch.cuda.set_sync_debug_mode("warn")`; nsys shows `cudaStreamSynchronize` mid-step | remove `.item()`, `.cpu()`, `print(t)`, host timing; log every N steps |
| FP32 matmuls | profiler shows `sgemm`/non-Tensor-Core kernels | `torch.backends.cuda.matmul.allow_tf32=True` or `torch.set_float32_matmul_precision("high")`; autocast to BF16 |
| BF16 vs FP16 | loss scaling overhead and overflow | prefer BF16 on Ampere and later |
| Unfused optimizer | many small `aten::add_`/`mul_` per param | `fused=True` (AdamW) or `foreach=True` |
| Attention | eager softmax/matmul kernels | `F.scaled_dot_product_attention`; FlexAttention for custom masks; FlexDecoding for decode |
| Small pointwise ops | many tiny kernels | `torch.compile` |
| Data layout | convs in NCHW on Tensor Cores | `channels_last` memory format |
| Python loops over tensors | high CPU self time | vectorize, `torch.compile`, CUDA Graphs |
| Allocations in loop | `cudaMalloc` in timeline, fragmentation | preallocate, reuse buffers, check allocator stats |
| Zero grad | `zero_grad()` writing zeros | `zero_grad(set_to_none=True)` (default in recent PyTorch) |
| Streams | serial H2D copy then compute | copy on a side stream with events; pinned memory |

Annotate with NVTX (`torch.cuda.nvtx.range("name")`) so timeline ranges map to code. Each fix is its own contract unless two only work together.

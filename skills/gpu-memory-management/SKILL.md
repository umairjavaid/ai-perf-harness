---
name: gpu-memory-management
description: Fitting model and batch into GPU memory at least speed cost. Use on OOMs, fragmentation, or when memory limits batch size.
disable-model-invocation: true
---

# GPU memory management

## Measure first

```python
torch.cuda.memory._record_memory_history(max_entries=100000)
# ... run a few steps ...
torch.cuda.memory._dump_snapshot(".perf/profiles/mem.pickle")   # view at pytorch.org/memory_viz
print(torch.cuda.memory_summary())
```

Know the split: parameters, gradients, optimizer state, activations, temporary buffers, fragmentation (reserved minus allocated).

## Options in order of speed cost

1. Allocator: `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` against fragmentation; `garbage_collection_threshold`, `max_split_size_mb` as measured.
2. Lower-precision states: BF16 params and grads, 8-bit optimizers where accuracy allows.
3. Shard: FSDP / ZeRO (optimizer, gradients, then parameters).
4. Activation checkpointing on the largest blocks only (selective), trading recompute for memory.
5. Offload: optimizer or parameters to CPU or NVMe; on superchips (Grace Hopper/Blackwell) use the fast CPU-GPU link.
6. Preallocate and reuse buffers in serving; set engine memory fractions deliberately.
7. Another allocator for one kind of buffer, when the allocation pattern shows the need: fixed-size slabs for many equal small buffers, stream-ordered (`cudaMallocAsync`) for short-lived ones, `torch.cuda.memory.CUDAPluggableAllocator` for buffers a library must own (for example NCCL's, for zero-copy reductions).
8. Managed (unified) memory whose pages move between host and GPU every step: Nsight Systems shows it with `--cuda-um-cpu-page-faults=true --cuda-um-gpu-page-faults=true` (heavy: do not time with them). Set a preferred place with `cudaMemAdvise` and prefetch once; where both sides keep touching the range, use separate host and device copies.

Each option is one contract with peak memory as the mechanism or guard and step time as the outcome.

---
name: tpu-xla-performance
description: Performance on Cloud TPU and Colab TPU with JAX or PyTorch/XLA - measuring with block_until_ready, recompiles and shape padding, host callbacks and syncs, buffer donation, MXU-friendly shapes and bf16, sharding over meshes, ICI and DCN collectives, input pipelines, and reading XProf traces and the torch_xla metrics report. Use whenever `perfctl platform` says tpu-vm or the workload runs JAX or PyTorch/XLA.
---

# TPU and XLA performance

The method loop is the same as on a GPU: one bottleneck, one contract, before and after with the same recipe, a profile
before every change. What differs is how the device is watched and what usually goes wrong. This support is
**implemented but not yet validated on a real TPU**: say so in reports until `docs/VALIDATION.md` has a TPU row.

## Measuring correctly

- JAX dispatches asynchronously. Time a step only after `jax.block_until_ready(out)`; otherwise the timer measures
  dispatch, not compute. PyTorch/XLA is lazy: call `torch_xla.sync()` (or `xm.mark_step()`) and `xm.wait_device_ops()`
  before stopping the timer.
- The first call of a jitted function compiles. Warm-up steps must include every shape the timed steps use, and the
  recipe prints `compiles` (the jitted function's cache size, or `CompileTime` TotalSamples on PyTorch/XLA) so a
  recompile during timing is visible. `perfctl recipe init --kind jax|torch_xla` writes such a recipe.
- Recipes declare `"device": "tpu"` and `limits.vram_gb` as HBM per chip (16 GB on v5e, 32 GB on v6e, 95 GB on v5p).
- A silent CPU fallback looks like a slow TPU. `perfctl verdict` voids a TPU run that the guard never saw on a chip;
  also check `jax.default_backend() == "tpu"` in the recipe's first line of output.

## Where the time goes (profile first)

| Tool | Command | Reads |
| --- | --- | --- |
| `tpu-info` | `tpu-info` | HBM use and duty cycle per chip, which process holds each chip |
| JAX profiler / XProf | `perfctl profile --tool jax-profiler --device tpu --out .perf/profiles/NNN-jax/ -- python3 run.py` (the script wraps steps in `jax.profiler.trace(dir)`) | device time per XLA op, copies, host dispatch; `perfctl mechanism --kernel-ms` works on it |
| PyTorch/XLA metrics | `perfctl profile --tool torch-xla-metrics --out .perf/profiles/NNN-xla.txt -- ...` | compiles, execute time, ops that fell back to the CPU (`aten::` counters) |
| HLO dumps | `XLA_FLAGS=--xla_dump_to=.perf/xla-dump` | what XLA fused and what it padded |

A low duty cycle with a busy host means the TPU waits for Python, data or compiles. A high duty cycle with low MXU use
means shapes or precision keep the matrix units idle.

## Symptoms and usual causes

| Symptom (measured) | Usual cause | One-change fix to test |
| --- | --- | --- |
| step time jumps every few steps; `compiles` grows | new shapes (last batch, variable sequence length, Python scalars as arguments) | pad to fixed buckets, mark static arguments, drop the last partial batch |
| PyTorch/XLA: `aten::` counters grow every step | an op with no XLA lowering, or `.item()` / printing a tensor forces a sync | replace the op, move the read out of the loop, log every N steps |
| host time between steps, duty cycle under ~70% | input pipeline on the host, host callbacks, `jax.debug.print` in the step | prefetch to device, move preprocessing off the step, remove callbacks |
| HBM full or OOM at a size that should fit | buffers not donated, activations kept | `donate_argnums` on the state, rematerialization (`jax.checkpoint`) |
| matmuls slower than the chip's peak suggests | dimensions not multiples of 128 (MXU tile), fp32 math | pad hidden and batch dims to multiples of 128 (8 for the batch on small chips), bf16 matmuls with fp32 accumulation |
| collectives dominate on a pod slice | sharding sends data over DCN instead of ICI, or one mesh axis is too large | put tensor and FSDP axes inside a slice (ICI) and data parallelism across slices (DCN); check the mesh layout |
| PyTorch/XLA FSDP slow | wrong wrapping or no `XLA_USE_SPMD` | SPMD with a mesh, wrap per layer |

Every fix is one contract: one change, a predicted effect on the outcome and on a mechanism metric (`compiles`,
`cpu_fallback_ops`, duty cycle, collective time from the XProf table), the same recipe before and after.

## Sharding and meshes

- Name the mesh axes by what they shard (`data`, `fsdp`, `model`). Within a slice chips talk over ICI; between slices over
  DCN, which is much slower. Keep the axes that communicate every layer inside a slice.
- Check the compiled program's collectives in the XProf trace (`all-reduce`, `all-gather`, `reduce-scatter`) before
  and after a sharding change; that share is the mechanism metric.

## Safety

- Creating, deleting, stopping or resizing TPU VMs, queued resources or GKE TPU node pools is live: the hooks block it
  without a human approval (`gcloud compute tpus ... create|delete|stop|start|update`).
- Only one process can hold a TPU. Do not kill another user's process to free it; report it instead.
- On a free Colab TPU, the runtime can be reclaimed: keep recipes short and record the chip type in the ledger.

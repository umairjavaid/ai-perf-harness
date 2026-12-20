---
name: pallas-kernels
description: Writing and tuning TPU kernels with JAX Pallas - when a custom kernel is worth it, block shapes that fit VMEM and the MXU, checking correctness with interpret mode on CPU, and measuring the kernel against the XLA baseline. Use when an XProf trace shows one fused op or attention block dominating TPU time and XLA's fusion cannot be steered further.
---

# Pallas kernels on TPU

Pallas is to TPU roughly what Triton is to NVIDIA GPUs: Python kernels with explicit blocking. It is the Kernel
Optimizer's tool on a `tpu-vm` platform. Support is **implemented, not yet validated on a real TPU**.

## Before writing one

1. The XProf table (`perfctl profile --tool jax-profiler`) shows one op or fusion with a large share of device time.
2. Cheaper changes were tried first: shapes padded to multiples of 128, bf16, a different sharding, `jax.checkpoint`
   placement. A kernel is the last resort because it has to be maintained.
3. A ready kernel may exist: `jax.experimental.pallas.ops.tpu` has flash attention, paged attention and matmul
   kernels. Try those before writing a new one.

## Writing it

- Blocks (`BlockSpec`) must fit VMEM with room for double buffering. Keep the last two dims of each block multiples of
  (8, 128) for fp32 and (16, 128) for bf16 so loads are dense and the MXU is fed.
- Accumulate in fp32 and cast once at the end. Use the grid for independent tiles and keep reductions inside a tile.
- Start in interpret mode: `pl.pallas_call(..., interpret=True)` runs on CPU, so correctness can be checked against the
  XLA reference (`jnp` code) with the numerical-correctness skill before any TPU time is spent.

## Measuring it

- One contract: the change is "replace op X with kernel K". Mechanism metric: device ms of the op from the XProf table
  (`perfctl mechanism --kernel-ms --frame <op name>`). Outcome: step time from the recipe.
- Guards: output tolerance against the reference on the recipe's inputs, and HBM peak.
- Sweep one block-size parameter at a time with `perfctl sweep`; record the winning shape per chip type, since v5e and
  v6e have different VMEM and MXU sizes.

---
name: cloud-fabrics-and-accelerators
description: Network and accelerator facts that differ from an NVIDIA and InfiniBand cluster - checking that NCCL really uses AWS EFA, and how to measure and tune AWS Trainium (Neuron) and Intel Gaudi, where graph compilation and buckets decide speed. Use on AWS EFA instances, Trainium, Inferentia or Gaudi.
---

# Cloud fabrics and other accelerators

Outside the book. aiperf has **no platform adapter** for Trainium, Inferentia or Gaudi: inventory, telemetry and the resource guard do not read these devices, so run them only where a crash is harmless and record the vendor tool's output as evidence yourself. Nothing here is validated on real hardware.

## AWS EFA with NCCL

The common failure is silent: the plugin is missing, NCCL falls back to TCP sockets, and the job still runs, slowly.

1. `fi_info -p efa -t FI_EP_RDM` lists the EFA interfaces. Nothing listed: the driver, or the device is not passed into the container.
2. Run the job, or `all_reduce_perf` across two nodes, with `NCCL_DEBUG=INFO`. The log must say `NET/OFI Selected Provider is efa`. A `NET/Socket` line means the fallback. `perfctl cluster nccl-log` reads the transport from the log.
3. The security group must allow all traffic to and from itself, or EFA traffic is blocked.
4. Compare `all_reduce_perf` bandwidth with the instance's rated network bandwidth before touching any NCCL variable. The plugin sets a topology file and tuning for known instance types; old hand-set `NCCL_*` and `FI_*` variables from another machine are a common cause of a bad result, so test removing them first.

Changing the security group, driver or AMI belongs to the platform team: write a hand-off (`team-handoff`).

## Compiled-graph accelerators (Trainium, Inferentia, Gaudi)

The rule from `tpu-xla-performance` applies: every new tensor shape can compile a new graph, and a compile costs far more than a step.

- **Separate compile from steady state.** Count compilations during the timed window; the target is zero. Shapes are padded to **buckets**: too few waste compute on padding, too many make warm-up long and miss at run time.
- **Mechanism metrics**: number of graphs compiled after warm-up, share of padded tokens, device utilization, host time between graphs.
- **An op the compiler does not support runs on the host.** Look for it in the vendor's trace before tuning anything else.

| | Trainium, Inferentia (Neuron) | Gaudi |
| --- | --- | --- |
| See the devices | `neuron-ls`, `neuron-top`, `neuron-monitor` | `hl-smi` |
| Profile | Neuron Profiler, Neuron Explorer (which one depends on the SDK version) | the Gaudi profiler through the PyTorch profiler |
| Shape control | static shapes and bucketing at compile time | vLLM on Gaudi: `VLLM_BUCKETING_STRATEGY` and the `VLLM_PROMPT_*` and `VLLM_DECODE_*` bucket limits; size them from `max_num_batched_tokens` and the real length distribution |
| Warm-up | keep the compile cache between runs | `PT_HPU_RECIPE_CACHE_CONFIG` on local disk; rebuild it after a software, dtype or parallelism change |

Guards: accuracy on the device's own outputs (numerics differ from CUDA), warm-up time when replicas scale up, and cost per token rather than speed when comparing with a GPU.

Sources: [AWS EFA with NCCL](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/efa-start-nccl.html), [Neuron tools](https://awsdocs-neuron.readthedocs-hosted.com/en/v2.28.0/tools/index.html), [vLLM Gaudi warm-up](https://docs.vllm.ai/projects/gaudi/en/latest/configuration/warm-up/managing_warm-up.html).

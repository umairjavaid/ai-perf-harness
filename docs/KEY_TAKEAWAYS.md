# Every key takeaway of the book, and what `/perf` does with it

Written from spec/takeaways.json with `python3 scripts/perfctl.py takeaways --markdown > docs/KEY_TAKEAWAYS.md`; do not edit it by hand. The lines are in our own words. The source is Chris Fregly, *AI Systems Performance Engineering* (O'Reilly 2025).

| Word | Meaning |
| --- | --- |
| ensured | Looked for in every job where it applies. The record shows it, or says that it is missing or why it does not apply |
| shown | Code brings it to the agent when the largest measured part, the machine or a tool's output points there, at most four at a time and three times in a job. The record says what became of each |
| known | Only in a guide or a role. The agent has to open it |
| left out | Nothing to do in one job; the reason stands beside it |

Of the 163 takeaways of the 20 chapters, 40 are ensured, 118 shown, 0 only known and 5 left out. Before D-041 it was 21 ensured, none shown, 136 only known and 6 nowhere. Of the 180 tips of the appendix, 23 are ensured, 152 shown, 1 only known and 4 left out.

**What was tested.** That the right lines come up and wrong ones stay away: by script, with made-up output, at least one case for each chapter (tests/test_takeaways.py). The steps were also in sessions with Claude, on CPU programs and simulated systems. That Claude makes good use of what is shown was not tested yet, and nothing here ran on a GPU. The last column says which hardware a real test needs; the project has single GPUs only.

**Profilers.** The step `split` accepts any printed sizes of parts, also from timers. After `/perf` a program that uses a GPU gets one real profile before its first change (D-040, `gpuprofile.py`), and that profile also decides which checks are shown first.

Where it is in the code: steps in scripts/aiperf/steps.py, practices in scripts/aiperf/practices.py, checks in spec/checklist.json shown by scripts/aiperf/settings.py, findings in scripts/aiperf/hwprobe.py, guides in SCENARIOS.md.

## Chapter 1

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1.1 | Measure the share of time that does useful work, not how busy the GPU looks | every job | Nsight Systems, PyTorch profiler | ensured (`scripts/aiperf/steps.py`) | ensured | step `goodput` | any machine |
| 1.2 | Better engineering before more hardware | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `hardware` | any machine |
| 1.3 | Small gains count when they add up | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `gains` | any machine |
| 1.4 | Let a profile choose what to work on | every job | a profiler | ensured (`scripts/aiperf/steps.py`) | ensured | step `split`, `ranking`, `choice` | any machine |
| 1.5 | Look at every layer, from the program to the network | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `layers` | any machine |
| 1.6 | Look up what current hardware and libraries can do | an answer depends on a version | vendor pages, MLPerf | ensured (`scripts/aiperf/steps.py`) | ensured | step `sources`; check `current-stack` | any machine |

## Chapter 2

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2.1 | CPU and GPU in one package: put each tensor in the right memory | the machine is a superchip | Nsight Systems | known (`spec/scenarios.json`) | shown | check `superchip-memory` | a superchip |
| 2.2 | One address space does not make far memory near | unified memory is used | Nsight Systems, cudaMemPrefetchAsync | known (`spec/scenarios.json`) | shown | check `page-moves`, `superchip-memory` | a superchip |
| 2.3 | GPUs that talk much belong on the fastest link | several GPUs, network is the largest part | nvidia-smi topo | known (`roles/collectives-network.md`) | shown | check `topology-placement`, `nccl-path`; finding of the machine `NVLINK_INACTIVE` | several GPUs |
| 2.4 | Keep a job inside one fast domain of a rack | many GPUs in several domains | nvidia-smi topo | known (`roles/capacity-planning.md`) | shown | check `topology-placement`, `model-over-gpus` | several GPUs |
| 2.5 | Heat and power decide the clock | the GPU slows down under load | nvidia-smi | known (`spec/scenarios.json`) | ensured | practice `fallback`; check `clocks-and-heat`; finding of the machine `GPU_HOT` | one GPU |
| 2.6 | New hardware gains from its lower precisions | computing is the largest part | Transformer Engine | known (`skills/quantization-under-accuracy-floor/SKILL.md`) | shown | check `mixed-precision`, `low-precision-serving` | one GPU |
| 2.7 | Libraries have to be recent enough for the hardware | a new GPU or an old stack | release notes | known (`roles/gpu-driver-runtime.md`) | shown | check `current-stack`, `container-gpu-stack` | one GPU or a service |
| 2.8 | Vendor roadmap | planning only |  | known (`roles/capacity-planning.md`) | left out | background, nothing to do in a job | - |

## Chapter 3

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 3.1 | Data close to the machine that computes | loading or starting is the largest part | fio | known (`roles/data-pipeline.md`) | shown | check `local-data` | one GPU or a service |
| 3.2 | Processes and memory on the CPU socket next to their GPU | the machine has several NUMA nodes | numactl | known (`roles/os-host-tuning.md`) | shown | check `numa-pinning`; finding of the machine `MULTI_NUMA` | one GPU |
| 3.3 | Driver kept loaded; one GPU shared or sliced on purpose | starting is slow, or several processes share a GPU | nvidia-smi, MPS, MIG | known (`spec/checklist.json`) | shown | check `gpu-persistence`, `gpu-sharing`; finding of the machine `GPU_PERSISTENCE_OFF`, `MIG_ENABLED` | one GPU |
| 3.4 | Load ahead and in batches | the GPU waits for data | PyTorch DataLoader | known (`roles/data-pipeline.md`) | shown | check `prefetch`, `dataloader-workers` | one GPU or a service |
| 3.5 | Pinned memory for copies to the GPU | copying or loading is the largest part | DataLoader pin_memory | known (`skills/host-numa-tuning/SKILL.md`) | shown | check `pin-memory`; finding of the machine `MEMLOCK_LOW` | one GPU |
| 3.6 | Large pages and locked memory for big transfers | the CPU side or copying is the largest part | ulimit, sysfs | known (`skills/system-inventory/SKILL.md`) | shown | check `thp-setting`; finding of the machine `THP_ALWAYS`, `MEMLOCK_LOW` | one GPU or a service |
| 3.7 | Communicate while computing | network is the largest part | DDP, Nsight Systems | known (`spec/scenarios.json`) | shown | check `overlap-communication` | several GPUs |
| 3.8 | Network stack set for the traffic: RDMA, MTU, buffers, interrupts | several nodes, network is the largest part | ethtool, sysctl | known (`skills/host-numa-tuning/SKILL.md`) | shown | check `network-settings`; finding of the machine `MTU_SMALL` | several machines |
| 3.9 | The same software stack on every machine | containers or several nodes | NVIDIA Container Toolkit | known (`spec/scenarios.json`) | shown | check `container-gpu-stack` | one GPU or a service |
| 3.10 | A container without cost of its own | the job runs in a container | docker, Kubernetes | known (`skills/nccl-and-collectives/SKILL.md`) | shown | check `container-overhead`; finding of the machine `CGROUP_LIMITS` | one GPU or a service |
| 3.11 | The scheduler places by hardware layout | Kubernetes or Slurm with several GPUs | Topology Manager | known (`roles/container-cluster.md`) | shown | check `topology-placement` | several GPUs |
| 3.12 | Capacity follows the load | a service with changing load | Kubernetes autoscaling | known (`roles/serving-operations.md`) | shown | check `scale-with-load` | one GPU or a service |
| 3.13 | Measure again and go on | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `check`, `next`; practice `confirmed` | any machine |
| 3.14 | Remove the narrowest point of the whole chain | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `ranking`, `layers` | any machine |

## Chapter 4

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 4.1 | Use the fastest link there is, and check that it is used | network is the largest part | NCCL_DEBUG, NCCL tests | known (`roles/collectives-network.md`) | ensured | practice `fallback`; check `nccl-path`; finding of the machine `NVLINK_INACTIVE` | several GPUs |
| 4.2 | Combine inside a node first, then between nodes | several nodes | NCCL | known (`roles/collectives-network.md`) | shown | check `model-over-gpus`, `nccl-path` | several GPUs |
| 4.3 | Tune environment and system: threads, buffers, interrupts, CPU binding | several nodes, network is the largest part | NCCL variables | known (`skills/nccl-and-collectives/SKILL.md`) | shown | check `nccl-threads-buffers`, `network-settings`, `numa-pinning` | one GPU |
| 4.4 | Reductions in the switch | InfiniBand with SHARP | NCCL SHARP plugin | known (`roles/collectives-network.md`) | shown | check `reduce-in-switch` | switches with SHARP |
| 4.5 | Large CPU memory for data and caches | a superchip, or GPU memory is short |  | known (`spec/scenarios.json`) | shown | check `superchip-memory`, `cache-in-tiers` | a superchip |
| 4.6 | Compute, network and disk all busy at once | several of them take turns | Nsight Systems | ensured (`scripts/aiperf/steps.py`) | ensured | step `goodput`; check `overlap-communication`, `own-streams` | several GPUs |
| 4.7 | Check each tuning step | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `check`; practice `confirmed` | any machine |

## Chapter 5

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 5.1 | Input grows with the number of GPUs | more GPUs, loading is the largest part | fio, DataLoader | known (`spec/scenarios.json`) | shown | check `workers-grow-with-gpus`, `dataloader-workers` | one GPU or a service |
| 5.2 | The library made for the traffic: collectives with NCCL, streams of cache with NIXL | network or cache transfer is the largest part | NCCL, NIXL | known (`roles/scale-out-inference.md`) | shown | check `nccl-path`, `cache-transfer-path` | several GPUs |
| 5.3 | Skip the copy through the CPU | reading files or moving data between nodes | GPUDirect Storage and RDMA | known (`roles/data-pipeline.md`) | shown | check `direct-storage`, `network-settings` | several machines |
| 5.4 | DistributedDataParallel, never DataParallel | training on several GPUs | PyTorch DDP | known (`spec/checklist.json`) | shown | check `ddp-not-dataparallel` | several GPUs |
| 5.5 | Profile the whole way, and name the limit: computing, communication or I/O | every job | Nsight Systems and Compute, PyTorch profiler | ensured (`scripts/aiperf/steps.py`) | ensured | step `split`; practice `limit`, `scaling` | any machine |

## Chapter 6

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 6.1 | Enough warps in flight hide latency | a GPU kernel is the largest part | Nsight Compute | known (`skills/roofline-and-warp-stalls/SKILL.md`) | shown | check `kernel-launch-size`, `kernel-regime` | one GPU |
| 6.2 | Few barriers between threads | a kernel that synchronizes | Nsight Compute | known (`skills/roofline-and-warp-stalls/SKILL.md`) | shown | check `kernel-barriers` | one GPU |
| 6.3 | Block size within the limits of registers and shared memory | own kernel, low occupancy | Nsight Compute | known (`roles/kernel-analyst.md`) | shown | check `kernel-launch-size` | one GPU |
| 6.4 | Start with 256 threads per block, then follow the profile | own kernel | Nsight Compute | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `kernel-launch-size` | one GPU |
| 6.5 | Allocate GPU memory without stopping everything | allocation in the loop | cudaMallocAsync | known (`skills/gpu-memory-management/SKILL.md`) | shown | check `gpu-allocations` | one GPU |
| 6.6 | Use data again in registers and shared memory | a kernel limited by memory | Nsight Compute | known (`skills/roofline-and-warp-stalls/SKILL.md`) | shown | check `kernel-reuse-on-chip` | one GPU |
| 6.7 | Fetch managed memory ahead | unified memory is used | cudaMemPrefetchAsync | known (`roles/kernel-optimizer.md`) | shown | check `page-moves` | one GPU |
| 6.8 | Roofline tells computing from memory | a kernel is the largest part | Nsight Compute | known (`roles/kernel-analyst.md`) | shown | check `kernel-regime` | one GPU |
| 6.9 | Lower precision raises the work per byte | a kernel limited by memory | Tensor Cores | known (`spec/scenarios.json`) | ensured | practice `precision`; check `mixed-precision`, `tensor-cores-used` | one GPU |

## Chapter 7

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 7.1 | Neighbouring threads read neighbouring addresses | low load efficiency | Nsight Compute | known (`roles/kernel-optimizer.md`) | shown | check `kernel-access-pattern` | one GPU |
| 7.2 | Wide, aligned loads | many small loads in a kernel | Nsight Compute | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `kernel-access-pattern` | one GPU |
| 7.3 | No bank conflicts in shared memory | the profiler reports them | Nsight Compute | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `kernel-bank-conflicts` | one GPU |
| 7.4 | Tile into shared memory and use it again | a kernel limited by memory | Nsight Compute | known (`roles/kernel-optimizer.md`) | shown | check `kernel-reuse-on-chip` | one GPU |
| 7.5 | Small constant tables on the read-only path | a kernel with lookup tables | Nsight Compute | known (`roles/kernel-optimizer.md`) | shown | check `kernel-read-only` | one GPU |
| 7.6 | Copies overlap with kernels | copying is the largest part | Nsight Systems | known (`spec/scenarios.json`) | shown | check `own-streams`, `pin-memory` | one GPU |
| 7.7 | Load the next tile while computing this one | a kernel limited by memory | TMA, CUDA pipeline API | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `kernel-async-load` | one GPU |
| 7.8 | Let kernel metrics lead, and check each step | a kernel is the largest part | Nsight Compute and Systems | known (`roles/kernel-analyst.md`) | ensured | practice `confirmed`; check `kernel-regime` | one GPU |

## Chapter 8

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 8.1 | Timeline first, then the single kernel | a GPU job | Nsight Systems, then Nsight Compute | ensured (`scripts/aiperf/steps.py`) | ensured | step `split`; check `kernel-regime` | one GPU |
| 8.2 | Occupancy high enough, not as high as possible | low occupancy | Nsight Compute | known (`skills/roofline-and-warp-stalls/SKILL.md`) | shown | check `kernel-launch-size` | one GPU |
| 8.3 | Threads of a warp on one path | low warp efficiency | Nsight Compute | known (`spec/scenarios.json`) | shown | check `kernel-divergence` | one GPU |
| 8.4 | Four states: too little work, latency, memory, computing | a kernel is the largest part | Nsight Compute | known (`skills/regime-diagnosis/SKILL.md`) | ensured | practice `limit`; check `kernel-regime` | one GPU |
| 8.5 | Instructions that do not wait for each other | dependency stalls | Nsight Compute | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `kernel-dependencies` | one GPU |
| 8.6 | Profile again after each change | every job | the same profiler | ensured (`scripts/aiperf/steps.py`) | ensured | step `check`; practice `confirmed` | any machine |
| 8.7 | Compare the numbers with full precision | precision was lowered | asserts, tolerances | ensured (`scripts/aiperf/steps.py`) | ensured | step `check`; practice `precision` | any machine |
| 8.8 | Counted FLOPS come from the GPU's counters, not from the framework's formula | a claim about FLOPS or the use of the matrix units | Nsight Compute | nowhere | shown | check `tensor-cores-used`, `kernel-regime` | one GPU |

## Chapter 9

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 9.1 | More work per byte: tiling and joined kernels | memory limits a kernel | Nsight Compute | known (`spec/scenarios.json`) | shown | check `kernel-reuse-on-chip`, `fuse-small-operations` | one GPU |
| 9.2 | Lower precision and the matrix units | computing is the largest part | autocast, Transformer Engine | known (`spec/scenarios.json`) | shown | check `mixed-precision`, `tensor-cores-used`, `tf32` | one GPU |
| 9.3 | CUTLASS and cuBLAS before own matrix kernels | an own matrix kernel | CUTLASS | known (`roles/kernel-optimizer.md`) | ensured | practice `kernel`; check `library-kernel` | one GPU |
| 9.4 | The framework's own operations first | PyTorch code, computing is the largest part | torch.matmul, fused attention | known (`spec/scenarios.json`) | ensured | practice `kernel`; check `library-kernel`, `sdpa-attention` | any machine |

## Chapter 10

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 10.1 | Two stages, or three when computing dominates | a kernel limited by memory | CUDA pipeline API | known (`spec/scenarios.json`) | shown | check `kernel-async-load` | one GPU |
| 10.2 | Warps with one role each | computing is the larger phase of a kernel | TMA | known (`roles/kernel-author.md`) | shown | check `kernel-warp-roles` | one GPU |
| 10.3 | One long-lived kernel instead of many launches | the same short kernel starts again and again |  | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `work-from-the-gpu` | one GPU |
| 10.4 | Blocks in a cluster share data | blocks read the same tiles | TMA multicast | known (`roles/kernel-optimizer.md`) | shown | check `kernel-clusters` | one GPU |
| 10.5 | Every block reaches the same barrier | cluster or grid synchronization |  | known (`spec/scenarios.json`) | shown | check `kernel-barriers` | one GPU |
| 10.6 | Decide by profile: memory first gets a pipeline, computing gets roles or clusters | a kernel is the largest part | Nsight Compute | known (`roles/kernel-optimizer.md`) | shown | check `kernel-regime`, `kernel-async-load` | one GPU |
| 10.7 | Look at what the compiler already made | before an own kernel | torch.compile, nvcc | known (`roles/kernel-author.md`) | ensured | practice `kernel`; check `kernel-async-load` | one GPU |

## Chapter 11

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 11.1 | Own streams, not the default one | copies and kernels run one after the other | Nsight Systems | known (`spec/scenarios.json`) | shown | check `own-streams` | one GPU |
| 11.2 | Allocation that follows the stream | allocation in the loop | cudaMallocAsync | known (`skills/gpu-memory-management/SKILL.md`) | shown | check `gpu-allocations` | one GPU |
| 11.3 | Upload, compute and download at the same time | copying is the largest part | Nsight Systems | known (`spec/scenarios.json`) | shown | check `own-streams` | one GPU |
| 11.4 | Events instead of a full wait | streams that depend on each other | CUDA events | known (`spec/scenarios.json`) | shown | check `own-streams`, `no-sync-in-loop` | one GPU |
| 11.5 | Several staged kernels side by side | batches in a row on one GPU |  | known (`spec/scenarios.json`) | shown | check `kernel-warp-roles`, `own-streams` | one GPU |
| 11.6 | Clusters together with streams | an own kernel that uses clusters |  | known (`roles/kernel-optimizer.md`) | shown | check `kernel-clusters`, `own-streams` | one GPU |
| 11.7 | The next kernel starts before the last one ends | short kernels that follow closely | programmatic dependent launch | known (`roles/kernel-optimizer.md`) | shown | check `overlapping-kernels` | one GPU |
| 11.8 | The host prepares that early start | the same | cudaLaunchKernelExC | known (`roles/kernel-optimizer.md`) | shown | check `overlapping-kernels` | one GPU |

## Chapter 12

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 12.1 | Uneven work shared out on the GPU | blocks finish at different times | atomic counters | known (`roles/kernel-optimizer.md`) | shown | check `spread-uneven-work` | one GPU |
| 12.2 | Record a fixed sequence once and replay it | launching is the largest part | CUDA Graphs | known (`roles/kernel-optimizer.md`) | shown | check `replay-the-graph` | one GPU |
| 12.3 | Fewer calls from the CPU for each round | launching is the largest part | CUDA Graphs, Nsight Systems | known (`spec/scenarios.json`) | shown | check `replay-the-graph`, `fuse-small-operations` | one GPU |
| 12.4 | The GPU starts its own work | irregular or repeated small work | device launch, dynamic parallelism | known (`spec/scenarios.json`) | shown | check `work-from-the-gpu` | one GPU |
| 12.5 | Exchange between GPUs while they compute | several GPUs | NCCL, peer copies | known (`spec/scenarios.json`) | ensured | practice `scaling`; check `overlap-communication` | several GPUs |
| 12.6 | Let the roofline choose the kind of fix | a kernel is the largest part | Nsight Compute | known (`roles/kernel-analyst.md`) | ensured | practice `limit`; check `kernel-regime` | one GPU |

## Chapter 13

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 13.1 | Profile first, with several tools | every job | PyTorch profiler, Nsight | ensured (`scripts/aiperf/steps.py`) | ensured | step `split`, `baseline` | any machine |
| 13.2 | Compiled instead of eager | PyTorch, computing or launching is the largest part | torch.compile | known (`skills/torch-compile-debugging/SKILL.md`) | shown | check `torch-compile`, `fuse-small-operations` | one GPU or a service |
| 13.3 | The highest compiler mode that the shapes allow | compiled PyTorch | torch.compile modes | known (`skills/torch-compile-debugging/SKILL.md`) | shown | check `compile-mode` | one GPU or a service |
| 13.4 | Keep compiled code for the next start | compiling or starting is slow | compile cache | nowhere | shown | check `keep-compiled` | one GPU or a service |
| 13.5 | No hidden waiting for the GPU | .item() and the like in the loop | a profiler | known (`skills/torch-compile-debugging/SKILL.md`) | shown | check `no-sync-in-loop` | one GPU |
| 13.6 | Time GPU work with events, not with the wall clock alone | the program times itself | torch.cuda.Event | known (`spec/checklist.json`) | ensured | practice `timing`; check `sync-timing` | one GPU |
| 13.7 | The matrix units have to be in use | matrix products in full precision | autocast | known (`skills/cuda-kernel-optimization/SKILL.md`) | ensured | practice `fallback`; check `mixed-precision` | one GPU |
| 13.8 | TF32 where full precision is asked for | FP32 matrix products | set_float32_matmul_precision | known (`spec/checklist.json`) | ensured | practice `precision`; check `tf32` | one GPU |
| 13.9 | See the matrix units at work | computing is the largest part | Nsight Compute | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `tensor-cores-used` | one GPU |
| 13.10 | BF16 before FP16 | mixed precision on a recent GPU | autocast | known (`spec/checklist.json`) | shown | check `mixed-precision` | one GPU |
| 13.11 | Join small operations | long rows of tiny kernels | PyTorch profiler, torch.compile | known (`roles/lead-framework-compiler.md`) | shown | check `fuse-small-operations`, `fused-optimizer` | one GPU |
| 13.12 | Little fragmentation of GPU memory | long runs, changing sizes, out of memory | memory_summary, allocator settings | known (`skills/gpu-memory-management/SKILL.md`) | shown | check `steady-allocations` | one GPU or a service |
| 13.13 | Compute activations again when memory is short | training, memory is the limit | torch.utils.checkpoint | known (`roles/memory-manager.md`) | shown | check `recompute-activations` | one GPU or a service |
| 13.14 | Move rarely used tensors out | the model does not fit | CPU memory, NVMe | known (`spec/scenarios.json`) | shown | check `offload-cold-tensors` | one GPU |
| 13.15 | No waiting for input | the GPU waits for data | DataLoader workers, prefetch_factor | known (`skills/experiment-contract/SKILL.md`) | shown | check `dataloader-workers`, `prefetch`, `pin-memory`, `prepare-ahead` | one GPU or a service |
| 13.16 | Host transforms in bulk or on the GPU | preprocessing is the largest part | DALI, compiled libraries | known (`roles/data-pipeline.md`) | shown | check `prepare-ahead` | one GPU or a service |
| 13.17 | Exchange buckets of the right size | DDP, network is the largest part | bucket_cap_mb | known (`skills/cloud-fabrics-and-accelerators/SKILL.md`) | shown | check `overlap-communication`, `ddp-not-dataparallel` | several GPUs |
| 13.18 | Watch the network's load, send less if it is full | network is the largest part | network counters | known (`spec/scenarios.json`) | shown | check `fewer-larger-syncs`, `network-health` | several GPUs |
| 13.19 | Guard the speed against slow decay | the job goes on after this work | CI benchmarks | known (`roles/regression-sentinel.md`) | shown | check `keep-the-gain` | one GPU or a service |
| 13.20 | A new baseline for new hardware | the machine changed |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `baseline`; check `keep-the-gain` | any machine |
| 13.21 | Benchmarks in an automatic run, and watch those of the library | library upgrades | TorchBench | known (`roles/regression-sentinel.md`) | shown | check `keep-the-gain`, `current-stack` | one GPU or a service |

## Chapter 14

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 14.1 | torch.compile, warmed up, where the run is long enough | PyTorch, computing is the largest part | torch.compile | known (`skills/torch-compile-debugging/SKILL.md`) | shown | check `torch-compile`, `compile-mode` | one GPU or a service |
| 14.2 | Set the fast paths for matrix products and attention early | PyTorch in FP32 | TF32, SDPA | known (`spec/checklist.json`) | shown | check `tf32`, `sdpa-attention` | one GPU |
| 14.3 | Few breaks in the compiled model | compiled PyTorch | TORCH_LOGS, dynamo.explain | known (`skills/torch-compile-debugging/SKILL.md`) | ensured | practice `fallback`; check `graph-breaks` | any machine |
| 14.4 | Changing shapes in buckets, dynamic only where needed | inputs of many sizes | mark_dynamic | known (`spec/scenarios.json`) | shown | check `no-recompiles` | one GPU or a service |
| 14.5 | Find what triggers compiling again | the compiler starts again | TORCH_LOGS=recompiles,guards | known (`spec/scenarios.json`) | ensured | practice `fallback`; check `no-recompiles` | any machine |
| 14.6 | No compiling after the first steps | compiled PyTorch | TORCH_LOGS=recompiles | known (`spec/scenarios.json`) | ensured | practice `fallback`; check `no-recompiles` | any machine |
| 14.7 | Watch memory of the compiled model | memory is short after compiling | PyTorch memory tools | known (`spec/scenarios.json`) | shown | check `compile-by-block`, `steady-allocations` | one GPU or a service |
| 14.8 | Compile and distribute block by block | DDP or FSDP with torch.compile | FSDP | known (`skills/distributed-parallelism/SKILL.md`) | shown | check `compile-by-block` | one GPU or a service |
| 14.9 | Read the compiler's own hints | compiled PyTorch | TORCH_LOGS=perf_hints | known (`roles/compiler.md`) | shown | check `graph-breaks` | one GPU or a service |
| 14.10 | Small inputs first when a kernel is new | an own kernel is written |  | known (`spec/scenarios.json`) | shown | check `triton-settings` | one GPU |
| 14.11 | Own kernels only for the true bottleneck | before an own kernel | PyTorch profiler | known (`spec/scenarios.json`) | ensured | practice `kernel`; check `library-kernel` | one GPU |
| 14.12 | Triton's tuner for warps and stages | a Triton kernel | triton.autotune | known (`skills/cuda-kernel-optimization/SKILL.md`) | shown | check `triton-settings` | one GPU |
| 14.13 | No undocumented cache hints | a kernel with cache hints |  | nowhere | shown | check `triton-settings` | one GPU |
| 14.14 | Newer compiler versions bring speed | PyTorch or Triton is old | release notes | known (`roles/research-scout.md`) | shown | check `current-stack` | one GPU or a service |

## Chapter 15

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 15.1 | Prefill and decode apart | long prompts disturb running answers, several GPUs | Dynamo, vLLM | known (`skills/inference-serving-tuning/SKILL.md`) | shown | check `split-prefill-decode` | several GPUs |
| 15.2 | Several ways of splitting a model together | the model does not fit one GPU | tensor, pipeline, expert, data parallel | known (`spec/scenarios.json`) | shown | check `model-over-gpus` | several GPUs |
| 15.3 | Guess several tokens and check them | the time per token is the largest part | EAGLE, Medusa, draft models | known (`roles/engine-tuning.md`) | shown | check `speculative-decoding` | one GPU or a service |
| 15.4 | Forced output formats have a price | JSON or grammar output | compiled grammars | known (`skills/structured-output-performance/SKILL.md`) | shown | check `cost-of-constraints` | one GPU or a service |
| 15.5 | Even load for experts | a mixture-of-experts model |  | known (`spec/scenarios.json`) | shown | check `even-experts` | several GPUs |
| 15.6 | Engines that know the hardware | serving with an own loop | vLLM, SGLang, Dynamo | known (`roles/deployment.md`) | shown | check `tuned-engine` | one GPU or a service |
| 15.7 | Weigh the gain against the added complexity | every job |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `next`, `ranking` | any machine |

## Chapter 16

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 16.1 | Profile the whole request, step by step | serving | tracing, profilers | ensured (`scripts/aiperf/steps.py`) | ensured | step `split`; practice `tail` | any machine |
| 16.2 | Watch the service all the time | a service in production | Prometheus, DCGM | known (`skills/incident-triage/SKILL.md`) | shown | check `watch-in-service` | one GPU or a service |
| 16.3 | From symptom to cause, layer by layer | sudden slowdowns |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `split`, `layers`; check `watch-in-service` | any machine |
| 16.4 | Check that a faster system still answers the same | every change | tests, memory checkers | ensured (`scripts/aiperf/steps.py`) | ensured | step `check`; practice `precision` | any machine |
| 16.5 | Cheaper for each request | cost is named |  | ensured (`scripts/aiperf/steps.py`) | ensured | step `hardware`; check `cost-per-work` | any machine |

## Chapter 17

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 17.1 | Long prompts must not delay short ones | prefill or decode is the largest part | chunked prefill, split pools | known (`spec/checklist.json`) | shown | check `chunked-prefill`, `split-prefill-decode` | one GPU or a service |
| 17.2 | Tune prefill for computing, decode for memory bandwidth | the two are split | FP8, continuous batching | known (`spec/scenarios.json`) | shown | check `split-prefill-decode`, `low-precision-serving`, `continuous-batching` | one GPU or a service |
| 17.3 | Use the cache again | prompts repeat | prefix caching | known (`spec/scenarios.json`) | shown | check `prefix-caching` | one GPU or a service |
| 17.4 | Routing that knows cache, queue and load | several replicas | Dynamo, llm-d | known (`skills/inference-serving-tuning/dynamo.md`) | shown | check `cache-aware-routing` | one GPU or a service |
| 17.5 | First and later tokens tracked apart, p50 to p99 | serving language models | genai-perf | known (`skills/inference-serving-tuning/SKILL.md`) | ensured | practice `tail` | any machine |
| 17.6 | Refuse early instead of being late for all | overload | admission control | known (`spec/scenarios.json`) | shown | check `shed-load-early` | one GPU or a service |

## Chapter 18

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 18.1 | Faster decode kernels | time per token is the largest part | fused attention in the engine | known (`roles/engine-tuning.md`) | shown | check `sdpa-attention`, `tuned-engine` | one GPU or a service |
| 18.2 | The cache as a shared pool | memory is short, prompts repeat | Mooncake, LMCache, Dynamo | known (`roles/engine-tuning.md`) | shown | check `cache-in-tiers`, `prefix-caching` | one GPU or a service |
| 18.3 | Transfer of the cache at almost no cost | prefill and decode are split | NIXL, RDMA | known (`roles/scale-out-inference.md`) | shown | check `cache-transfer-path` | several GPUs |
| 18.4 | Its own hardware for each phase | prefill and decode are split |  | known (`spec/scenarios.json`) | shown | check `split-prefill-decode`, `cost-per-work` | several GPUs |
| 18.5 | Scheduling and refusal that follow the latency target | changing load |  | known (`roles/serving-operations.md`) | shown | check `settings-by-load`, `shed-load-early`, `scale-with-load` | one GPU or a service |

## Chapter 19

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 19.1 | Compiled inference after a warm-up | serving with PyTorch | torch.compile reduce-overhead | known (`roles/kernel-optimizer.md`) | shown | check `compile-mode`, `warm-before-traffic`, `replay-the-graph` | one GPU |
| 19.2 | Let tuners find tile sizes | an own kernel | Triton, CUTLASS | known (`skills/torch-compile-debugging/SKILL.md`) | shown | check `triton-settings`, `library-kernel` | one GPU |
| 19.3 | Precision that fits the need | serving, quality has room | Transformer Engine, FP8, FP4 | known (`skills/quantization-under-accuracy-floor/SKILL.md`) | ensured | practice `precision`; check `low-precision-serving` | one GPU |
| 19.4 | Split phases and route by the state of the system | several GPUs, mixed prompts | Dynamo | known (`skills/inference-serving-tuning/dynamo.md`) | shown | check `split-prefill-decode`, `cache-aware-routing` | several GPUs |
| 19.5 | The layout may change with the load | traffic differs through the day |  | known (`spec/scenarios.json`) | shown | check `settings-by-load`, `model-over-gpus` | several GPUs |
| 19.6 | Batches reshaped while they run | many users at once | vLLM, SGLang, TensorRT-LLM | known (`roles/engine-tuning.md`) | shown | check `continuous-batching`, `speculative-decoding` | one GPU or a service |
| 19.7 | Cold cache pages outside the GPU | memory is short | cudaMemAdvise, GPUDirect Storage | known (`roles/scale-out-inference.md`) | shown | check `cache-in-tiers`, `page-moves`, `direct-storage` | a disk and driver with GPUDirect Storage |
| 19.8 | Signals at run time lead the tuning | a service in production | NVML, Nsight, Prometheus | known (`roles/container-cluster.md`) | shown | check `watch-in-service` | one GPU or a service |

## Chapter 20

| No. | Takeaway | Needed when | Tool | Before | Now | By | Real test needs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 20.1 | Hardware and software designed together | research and planning |  | nowhere | left out | background; in a job it is the step `layers` | - |
| 20.2 | AI that writes and tests kernels | an own kernel is worth it |  | known (`roles/kernel-author.md`) | left out | outlook; for an own kernel the practice `kernel` applies | - |
| 20.3 | Several kinds of splitting for the largest models | models beyond one rack |  | known (`skills/distributed-parallelism/SKILL.md`) | shown | check `model-over-gpus` | several GPUs |
| 20.4 | Data centres keep growing | planning only |  | nowhere | left out | background, nothing to do in a job | - |
| 20.5 | Models that improve themselves | outlook only |  | nowhere | left out | background, nothing to do in a job | - |
| 20.6 | AI that finds faults while a system runs | a service in production |  | known (`roles/incident-troubleshooter.md`) | shown | check `watch-in-service` | one GPU or a service |
| 20.7 | Work per watt | energy or a power limit is named | nvidia-smi | known (`roles/power-thermal-energy.md`) | shown | check `work-per-watt` | one GPU |

## Appendix

The appendix repeats much of the chapters, so only what brings each tip up is listed.

| No. | Part | Tip | Now | By |
| --- | --- | --- | --- | --- |
| A.1 | Mindset | Largest costs first | ensured | step `ranking` |
| A.2 | Mindset | Profile before and after | ensured | step `baseline`, `check`; practice `confirmed` |
| A.3 | Mindset | Automatic tuning with feedback | shown | check `triton-settings`, `settings-by-load`; guide `best-setting-unknown` |
| A.4 | Mindset | A budget for the work | ensured | step `next` |
| A.5 | Mindset | Newer framework versions | shown | check `current-stack` |
| A.6 | Mindset | Exchange with vendors and the community | ensured | step `sources` |
| A.7 | Mindset | Cloud prices and machine types | shown | check `cost-per-work` |
| A.8 | Mindset | Watch how busy everything is | ensured | step `goodput`; check `watch-in-service` |
| A.9 | Mindset | Batch size and other settings of the model | shown | check `gradient-accumulation` |
| A.10 | Mindset | Write down what was done and use it again | ensured | step `record`, `repeat` |
| A.11 | Mindset | The simplest change that is enough | ensured | step `choice`; practice `kernel` |
| A.12 | Mindset | Models that predict bottlenecks | left out | needs the telemetry of many runs and learning across jobs, which this harness leaves to a separate product (D-026) |
| A.13 | Reproducible | Versions of all configuration | ensured | step `record`, `repeat` |
| A.14 | Reproducible | Performance tests in CI | shown | check `keep-the-gain` |
| A.15 | Reproducible | The whole chain, not one part | ensured | step `layers` |
| A.16 | Reproducible | Automatic monitoring | shown | check `watch-in-service` |
| A.17 | Reproducible | Recovery after failures | shown | check `resume-after-failure`; guide `lost-training-time`, `serving-failures` |
| A.18 | Reproducible | Compiler flags and profile-guided builds | shown | check `build-flags`; guide `ordinary-program` |
| A.19 | Reproducible | Security together with speed | shown | check `protections-kept`; guide `serving-failures` |
| A.20 | Reproducible | Knowledge shared in the team | ensured | step `record` |
| A.21 | Reproducible | Designs that can grow | known | guide `size-or-buy`. Stays there: a design question about the system as a whole: no measurement of one job points to it, so it stays in the guide |
| A.22 | Hardware planning | Useful work per price and watt | ensured | step `goodput`; check `cost-per-work` |
| A.23 | Hardware planning | The right accelerator | shown | check `cost-per-work`; guide `size-or-buy` |
| A.24 | Hardware planning | Fast links between GPUs | shown | check `topology-placement`, `nccl-path` |
| A.25 | Hardware planning | CPU, memory and disk in balance with the GPUs | shown | check `workers-grow-with-gpus`, `threads-fixed` |
| A.26 | Hardware planning | Work that talks much stays together | shown | check `topology-placement` |
| A.27 | Hardware planning | The slowest link of the chain | ensured | step `ranking`, `layers` |
| A.28 | Hardware planning | No more GPUs than pay off | ensured | step `hardware`; practice `scaling` |
| A.29 | Hardware planning | Cooling and power | shown | check `clocks-and-heat` |
| A.30 | Superchips | One memory for CPU and GPU | shown | check `superchip-memory` |
| A.31 | Superchips | Hot data near the GPU | shown | check `superchip-memory` |
| A.32 | Superchips | Direct access, fetched ahead | shown | check `superchip-memory`, `page-moves` |
| A.33 | Superchips | Use the CPU cores | shown | check `superchip-memory`, `prepare-ahead` |
| A.34 | Superchips | Models larger than GPU memory | shown | check `offload-cold-tensors`, `superchip-memory` |
| A.35 | Superchips | Offload methods made for superchips | shown | check `superchip-memory` |
| A.36 | Many GPUs | All GPUs reach each other at full speed | shown | check `model-over-gpus` |
| A.37 | Many GPUs | Scheduling by layout | shown | check `topology-placement` |
| A.38 | Many GPUs | Use the bandwidth that is there | shown | check `nccl-path` |
| A.39 | Many GPUs | Current collective algorithms | shown | check `nccl-path`, `current-stack` |
| A.40 | Many GPUs | Finer splits on fast links | shown | check `model-over-gpus` |
| A.41 | Many GPUs | Watch for a full link | shown | check `network-health` |
| A.42 | Many GPUs | Two levels between racks | shown | check `model-over-gpus` |
| A.43 | Many GPUs | Mixed clouds and edges | left out | coordination of many sites, not one job |
| A.44 | Host | A lean system with the performance governor | shown | finding of the machine `CPU_GOVERNOR` |
| A.45 | Host | No swapping | shown | check `swap-and-paging`; finding of the machine `MEMORY_PRESSURE`, `SWAP_IN_USE` |
| A.46 | Host | Large blocks allocated once | shown | check `steady-allocations` |
| A.47 | Host | Threads of the CPU libraries | shown | check `threads-fixed` |
| A.48 | Host | NUMA binding | shown | check `numa-pinning`; finding of the machine `MULTI_NUMA` |
| A.49 | Host | Interrupts on the near cores | shown | check `network-settings` |
| A.50 | Host | Large pages | shown | check `thp-setting`; finding of the machine `THP_ALWAYS` |
| A.51 | Host | Locked memory | shown | finding of the machine `MEMLOCK_LOW` |
| A.52 | Host | Recent driver and CUDA everywhere | shown | check `current-stack`, `container-gpu-stack` |
| A.53 | Host | Persistence, also with MIG | shown | check `gpu-persistence`; finding of the machine `GPU_PERSISTENCE_OFF` |
| A.54 | Host | Cores set aside for the system | shown | check `cores-for-the-system`; guide `host-interference` |
| A.55 | Host | Disk scheduler, read-ahead, noatime | shown | check `file-system-settings` |
| A.56 | Host | Firmware kept current | shown | check `current-stack` |
| A.57 | Host | Container limits and shared memory | shown | check `container-overhead`; finding of the machine `MEMLOCK_LOW` |
| A.58 | Sharing GPUs | Placement by layout | shown | check `topology-placement` |
| A.59 | Sharing GPUs | MPS | shown | check `gpu-sharing` |
| A.60 | Sharing GPUs | MIG | shown | check `gpu-sharing`; finding of the machine `MIG_ENABLED` |
| A.61 | Sharing GPUs | Persistence keeps MIG | shown | check `gpu-persistence`; finding of the machine `GPU_PERSISTENCE_OFF` |
| A.62 | Sharing GPUs | Fixed clocks for steady numbers | shown | check `clocks-and-heat` |
| A.63 | Sharing GPUs | Error correction stays on | shown | finding of the machine `ECC_OFF`; guide `slow-or-sick-gpu` |
| A.64 | Sharing GPUs | A scheduler that knows GPUs | shown | check `topology-placement` |
| A.65 | Sharing GPUs | No more jobs than the CPU can feed | shown | check `threads-fixed`, `dataloader-workers` |
| A.66 | Sharing GPUs | Fabric manager runs | shown | check `fabric-manager`; guide `weak-multi-gpu-scaling` |
| A.67 | Sharing GPUs | Jobs packed well | shown | check `cost-per-work`; guide `shared-gpu` |
| A.68 | Input | Load in parallel | shown | check `dataloader-workers` |
| A.69 | Input | Pinned buffers | shown | check `pin-memory` |
| A.70 | Input | Copies while computing | shown | check `own-streams`, `pin-memory` |
| A.71 | Input | Fast disks, GPUDirect Storage | shown | check `local-data`, `direct-storage` |
| A.72 | Input | Several readers and stripes | shown | check `packed-shards` |
| A.73 | Input | Small files packed | shown | check `packed-shards` |
| A.74 | Input | Cache on the client | shown | check `local-data` |
| A.75 | Input | Light compression | shown | check `light-compression`; guide `slow-storage` |
| A.76 | Input | Measure what the input delivers | ensured | step `split`; check `workers-grow-with-gpus` |
| A.77 | Input | Storage that grows with the nodes | shown | check `workers-grow-with-gpus` |
| A.78 | Input | Checkpoints and logs aside | shown | check `checkpoint-aside` |
| A.79 | Data | Binary formats | shown | check `packed-shards` |
| A.80 | Data | File system settings | shown | check `file-system-settings` |
| A.81 | Data | Hyperthreading off for CPU-bound input | shown | check `smt-for-input`; guide `host-interference` |
| A.82 | Data | Priority for loader threads | shown | check `loader-priority`; guide `host-interference` |
| A.83 | Data | Often used data in RAM | shown | check `local-data` |
| A.84 | Data | Load ahead | shown | check `prefetch` |
| A.85 | Data | Parallel transforms | shown | check `prepare-ahead`, `dataloader-workers` |
| A.86 | Data | Cached model states | shown | check `prefix-caching` |
| A.87 | Data | A shard for each node | shown | check `workers-grow-with-gpus` |
| A.88 | Data | Batch size against waiting | shown | check `gradient-accumulation` |
| A.89 | Data | Augmentation on the GPU | shown | check `prepare-ahead` |
| A.90 | Data | Whole chain in items per second | ensured | step `goal`, `check` |
| A.91 | Profiling | Bottleneck and root cause | ensured | step `split`; practice `limit` |
| A.92 | Profiling | Less Python in the loop | shown | check `fuse-small-operations`, `no-sync-in-loop` |
| A.93 | Profiling | Gaps in the GPU's work | ensured | step `goodput` |
| A.94 | Profiling | Named ranges in the timeline | shown | check `named-ranges`; guide `gpu-waits-for-data` |
| A.95 | Profiling | Kernel tools beyond the framework's | shown | check `kernel-regime` |
| A.96 | Profiling | Divergence | shown | check `kernel-divergence` |
| A.97 | Profiling | Even load over ranks | ensured | practice `scaling`; check `slowest-rank` |
| A.98 | Profiling | Memory over time | shown | check `steady-allocations`, `swap-and-paging` |
| A.99 | Profiling | Network and disk against their rated speed | shown | check `network-health`, `workers-grow-with-gpus` |
| A.100 | Profiling | Alerts | shown | check `watch-in-service` |
| A.101 | Profiling | Regression tests | shown | check `keep-the-gain` |
| A.102 | CUDA | Levels of GPU memory | shown | check `kernel-reuse-on-chip` |
| A.103 | CUDA | Neighbouring reads | shown | check `kernel-access-pattern` |
| A.104 | CUDA | Shared memory for reuse | shown | check `kernel-reuse-on-chip`, `kernel-bank-conflicts` |
| A.105 | CUDA | Alignment | shown | check `kernel-access-pattern` |
| A.106 | CUDA | Few, large transfers | shown | check `own-streams`, `page-moves` |
| A.107 | CUDA | No allocation in the loop | shown | check `gpu-allocations` |
| A.108 | CUDA | Threads against registers | shown | check `kernel-launch-size` |
| A.109 | CUDA | Registers and shared memory in the profile | shown | check `kernel-launch-size` |
| A.110 | CUDA | Transfers during computing | shown | check `own-streams`, `kernel-async-load` |
| A.111 | CUDA | Fetch in bulk | shown | check `kernel-async-load` |
| A.112 | CUDA | Small groups synchronize | shown | check `kernel-barriers` |
| A.113 | CUDA | Uniform warps | shown | check `kernel-divergence` |
| A.114 | CUDA | Exchange inside a warp | shown | check `warp-exchange`; guide `uneven-work-inside-gpu` |
| A.115 | CUDA | Streams side by side | shown | check `own-streams` |
| A.116 | CUDA | Library functions | ensured | practice `kernel`; check `library-kernel` |
| A.117 | CUDA | CUDA Graphs | shown | check `replay-the-graph` |
| A.118 | CUDA | How a kernel grows with its input | shown | check `kernel-regime` |
| A.119 | CUDA | The generated code | shown | check `generated-code`; guide `slow-kernel` |
| A.120 | CUDA | The PyTorch compiler | shown | check `torch-compile` |
| A.121 | CUDA | Changing shapes | shown | check `no-recompiles` |
| A.122 | CUDA | Triton inside compiled models | shown | check `triton-settings` |
| A.123 | CUDA | cuDNN's own tuner | shown | check `cudnn-benchmark` |
| A.124 | CUDA | Read-only path | shown | check `kernel-read-only` |
| A.125 | Launching | Few full waits | shown | check `no-sync-in-loop`, `own-streams` |
| A.126 | Launching | Small kernels joined | shown | check `fuse-small-operations` |
| A.127 | Launching | Kernels that start kernels | shown | check `work-from-the-gpu` |
| A.128 | Launching | Long-lived kernels | shown | check `work-from-the-gpu` |
| A.129 | Launching | Clusters | shown | check `kernel-clusters` |
| A.130 | Precision | Mixed precision in training | ensured | practice `precision`; check `mixed-precision` |
| A.131 | Precision | Accumulation and checkpointing | shown | check `gradient-accumulation`, `recompute-activations` |
| A.132 | Precision | BF16 before FP16 | shown | check `mixed-precision` |
| A.133 | Precision | FP8 and FP4 | ensured | practice `precision`; check `low-precision-serving` |
| A.134 | Precision | Matrix units and TMA | shown | check `tensor-cores-used`, `library-kernel` |
| A.135 | Precision | TF32 | shown | check `tf32` |
| A.136 | Precision | Structured sparsity | shown | check `structured-sparsity` |
| A.137 | Precision | Gradients and activations in fewer bits | shown | check `fewer-larger-syncs` |
| A.138 | Precision | Quantized inference | shown | check `low-precision-serving`, `quantized-when-vram-bound` |
| A.139 | Precision | Scaling inside the operation | ensured | practice `precision`; check `library-kernel` |
| A.140 | Algorithms | Tuners for kernels | shown | check `triton-settings` |
| A.141 | Algorithms | Joined operations of the libraries | shown | check `fused-optimizer`, `sdpa-attention` |
| A.142 | Algorithms | Memory-saving attention | shown | check `sdpa-attention` |
| A.143 | Algorithms | Exchange while computing | shown | check `overlap-communication` |
| A.144 | Algorithms | Pipeline stages | shown | check `model-over-gpus` |
| A.145 | Algorithms | Optimizer states over GPUs | shown | check `model-over-gpus` |
| A.146 | Algorithms | Asynchronous training | shown | check `async-training`; guide `straggler` |
| A.147 | Algorithms | Pruning | shown | check `structured-sparsity`; guide `quality-floor-shrink` |
| A.148 | Network | RDMA | shown | check `network-settings`, `nccl-path` |
| A.149 | Network | TCP buffers and MTU | shown | check `network-settings`; finding of the machine `MTU_SMALL` |
| A.150 | Network | Interrupts near the card | shown | check `network-settings` |
| A.151 | Network | NCCL variables | shown | check `nccl-threads-buffers`, `reduce-in-switch` |
| A.152 | Network | Accumulate on slow networks | shown | check `fewer-larger-syncs` |
| A.153 | Network | Reduction in two levels | shown | check `model-over-gpus`, `nccl-path` |
| A.154 | Network | Enough network cards | shown | check `nccl-threads-buffers` |
| A.155 | Network | Compressed exchange | shown | check `fewer-larger-syncs` |
| A.156 | Network | Health of the network | shown | check `network-health` |
| A.157 | Serving | Scaling by load | shown | check `scale-with-load` |
| A.158 | Serving | Serverless | shown | check `scale-with-load`, `warm-before-traffic` |
| A.159 | Serving | Batching and concurrency | shown | check `continuous-batching`, `concurrency-limit` |
| A.160 | Serving | NIXL | shown | check `cache-transfer-path` |
| A.161 | Serving | Cache outside the GPU | shown | check `cache-in-tiers` |
| A.162 | Serving | Serving engines | shown | check `tuned-engine` |
| A.163 | Serving | Slow requests | ensured | practice `tail`; check `shed-load-early` |
| A.164 | Serving | Warm-up | shown | check `warm-before-traffic` |
| A.165 | Serving | A guaranteed share for the service | shown | check `gpu-sharing` |
| A.166 | Serving | Preprocessing on a superchip's CPU | shown | check `superchip-memory` |
| A.167 | Serving | Edge devices | shown | check `edge-budget`; guide `edge-device` |
| A.168 | Serving on many nodes | Prefill and decode apart | shown | check `split-prefill-decode` |
| A.169 | Serving on many nodes | Continuous batching | shown | check `continuous-batching` |
| A.170 | Serving on many nodes | Models over GPUs | shown | check `model-over-gpus` |
| A.171 | Serving on many nodes | Memory in tiers for long texts | shown | check `cache-in-tiers` |
| A.172 | Power | Energy as a cost | shown | check `work-per-watt` |
| A.173 | Power | Temperature and clocks | shown | check `clocks-and-heat`; finding of the machine `GPU_HOT` |
| A.174 | Power | Limits that follow the energy price | left out | coordination of a data centre, not one job |
| A.175 | Power | Work per watt | shown | check `work-per-watt` |
| A.176 | Power | Heavy work in cool hours | left out | coordination of a data centre, not one job |
| A.177 | Power | Full GPUs instead of many half empty ones | shown | check `cost-per-work` |
| A.178 | Power | Fans and cooling | shown | check `clocks-and-heat` |
| A.179 | Power | Power of each GPU | shown | check `work-per-watt`, `clocks-and-heat` |
| A.180 | Power | A little below the limit for long runs | shown | check `clocks-and-heat` |

# The book, section by section

Where each topic of the source book (Chris Fregly, *AI Systems Performance Engineering*, O'Reilly 2025, 20 chapters and an appendix) leads in the harness. Topics are named in our own words. Each points to a scenario card (`perfctl scenario <id>`, all in [SCENARIOS.md](SCENARIOS.md)), to `general` (the method for any problem), or to `left out` with the reason below. A test checks that every id exists. Being covered means there is a written route, not that it was tested: the test state is in SCENARIOS.md.

| Ch. | Topic | Leads to |
| --- | --- | --- |
| 1 | Benchmarking, profiling, working in small proven steps | `general`, `unstable-measurement` |
| 1 | Scaling training and serving, using resources well | `weak-multi-gpu-scaling`, `low-serving-throughput`, `shared-gpu` |
| 1 | Reproducible, documented results | `unstable-measurement`, `slower-after-change` |
| 1 | Share of time that does useful work | `lost-training-time` |
| 1 | Better engineering before more hardware | `size-or-buy` |
| 1 | Team roles, company case studies, model size trends | left out: background |
| 2 | CPU and GPU in one package, shared memory | `data-in-wrong-memory` |
| 2 | Matrix units and low-precision hardware, processors, threads and warps | `slow-model-step`, `slow-kernel` |
| 2 | Links between GPUs, multi-GPU programs | `weak-multi-gpu-scaling`, `large-model-layout` |
| 2 | Reductions inside the network, several racks, storage traffic | `weak-multi-node-scaling`, `slow-storage` |
| 2 | Power, heat, cooling as limits on speed | `slow-or-sick-gpu`, `energy-use` |
| 2 | Watching utilization, sharing and scheduling | `early-warning`, `shared-gpu` |
| 2 | Return on new hardware | `size-or-buy` |
| 2 | Rack design, optics, vendor roadmap | left out: hardware design |
| 3 | Driver, toolkit, libraries and their compatibility | `gpu-not-used` |
| 3 | Binding to the near CPU socket, near and pinned memory | `host-interference`, `host-device-copies` |
| 3 | Large pages, scheduler, interrupts, CPU sleep states, host allocator | `host-interference` |
| 3 | Swapping | `host-interference`, `container-slower` |
| 3 | File cache and write bursts | `checkpoint-stalls`, `slow-storage` |
| 3 | Driver kept loaded | `slow-start`, `host-interference` |
| 3 | Sharing one GPU between processes or in slices | `shared-gpu` |
| 3 | Clocks and error correction | `slow-or-sick-gpu` |
| 3 | GPU memory over-use, fragmentation, out of memory | `out-of-memory` |
| 3 | Container runtime, layered file system, image size | `container-slower`, `slow-start` |
| 3 | Placement by topology, job schedulers | `shared-gpu`, `weak-multi-gpu-scaling` |
| 3 | Pod network, orchestration noise, guaranteed resources, memory and I/O isolation | `container-slower`, `slow-storage` |
| 4 | Hiding communication behind compute, asynchronous streams | `weak-multi-gpu-scaling`, `gpu-work-in-series` |
| 4 | Sending less, less often | `weak-multi-gpu-scaling`, `weak-multi-node-scaling` |
| 4 | Direct GPU network transfers, tuning several nodes | `weak-multi-node-scaling` |
| 4 | Wrong backend, too little bandwidth, badly set network cards | `weak-multi-gpu-scaling`, `weak-multi-node-scaling` |
| 4 | Library versions that differ, ports used up at start | `hang-or-crash` |
| 4 | Slow nodes or processes | `straggler` |
| 4 | Memory fragments from registered network buffers | `out-of-memory` |
| 4 | Topology, choice of collective algorithm, reduction in switches | `weak-multi-gpu-scaling`, `weak-multi-node-scaling` |
| 4 | Data-parallel variants | `weak-multi-gpu-scaling`, `large-model-layout` |
| 4 | Communicators created too often, too many forced settings, CPU affinity of network threads | `weak-multi-gpu-scaling`, `weak-multi-node-scaling`, `host-interference` |
| 4 | Ignored warnings, hanging communicators | `hang-or-crash` |
| 4 | Registered buffers, zero copy | `weak-multi-node-scaling` |
| 4 | Moving the key-value cache between prefill and decode, transfer library, offloading | `split-prefill-decode`, `kv-cache-full` |
| 5 | Fast and near storage, sequential against random reads, disk and file system settings | `slow-storage` |
| 5 | Reading straight into GPU memory and measuring it | `slow-storage` |
| 5 | Saving the state of a GPU process | `slow-start`, `checkpoint-stalls` |
| 5 | Parallel file systems, object stores, striping, copies, compression | `slow-storage` |
| 5 | Watching storage | `slow-storage`, `early-warning` |
| 5 | Loading and preprocessing, workers per GPU, decoding on the GPU | `gpu-waits-for-data` |
| 5 | Data set quality | `lost-training-time` |
| 5 | Repeated profiling, communication-bound against compute-bound | `general` |
| 6 | Threads, blocks and grids, launch sizes, occupancy | `slow-kernel` |
| 6 | Asynchronous allocation and memory pools | `gpu-work-in-series`, `out-of-memory` |
| 6 | Memory levels on the GPU | `slow-kernel` |
| 6 | Unified memory | `data-in-wrong-memory` |
| 6 | Code that runs on several GPU generations | `gpu-not-used`, `wrong-custom-kernel` |
| 6 | Checking kernels for errors and races | `wrong-custom-kernel` |
| 6 | Roofline: limited by compute or by memory | `slow-kernel` |
| 7 | Access patterns, wide loads, reuse on chip, bank conflicts, read-only cache | `slow-kernel` |
| 7 | Exchange between threads of a warp | `slow-kernel`, `uneven-work-inside-gpu` |
| 7 | Asynchronous loads, overlapping copies | `slow-kernel`, `host-device-copies` |
| 8 | Timeline, data pipeline and kernel profiling | `general`, `gpu-waits-for-data`, `slow-kernel` |
| 8 | Reasons for stalls, achieved occupancy, distance to the peaks, the four regimes | `slow-kernel` |
| 8 | Warp divergence, predication | `uneven-work-inside-gpu` |
| 8 | Instruction-level parallelism, unrolling, register pressure | `slow-kernel` |
| 9 | Tiling, prefetch, clusters of blocks, kernel fusion | `slow-kernel`, `many-small-operations` |
| 9 | Structured sparsity | `quality-floor-shrink` |
| 9 | Recompute against memory | `slow-model-step`, `out-of-memory` |
| 9 | Mixed and low precision, matrix units | `slow-model-step`, `quality-floor-shrink`, `wrong-after-speedup` |
| 9 | Tuned matrix libraries, assembly-level tuning | `slow-kernel` |
| 10 | Pipelines inside a kernel, warps with separate roles | `slow-kernel` |
| 10 | Long-running kernels and one kernel for the whole model | `many-small-operations`, `uneven-work-inside-gpu`, `slow-token-rate` |
| 10 | Cooperating blocks, clusters, shared memory between them | `slow-kernel` |
| 10 | Deadlock at a barrier | `wrong-custom-kernel`, `hang-or-crash` |
| 11 | Streams, default stream, events, stream-ordered allocation | `gpu-work-in-series` |
| 11 | Overlapping copies and compute, on one or several GPUs | `host-device-copies`, `weak-multi-gpu-scaling` |
| 11 | Starting a dependent kernel early | `gpu-work-in-series` |
| 12 | Work queues on the GPU, conditional and device-started work, dynamic parallelism | `uneven-work-inside-gpu` |
| 12 | Recorded graphs of kernel launches | `many-small-operations` |
| 12 | One-sided memory sharing between GPUs, recorded collectives | `weak-multi-gpu-scaling` |
| 12 | Choosing the technique from the roofline | `slow-kernel` |
| 13 | Markers, framework, system, kernel and CPU profilers | `general` |
| 13 | Compiling: modes, block by block, debugging | `compile-not-helping` |
| 13 | Fused attention | `slow-model-step` |
| 13 | Quantization, sparsity, pruning | `quality-floor-shrink` |
| 13 | Streams, events, streams for expert models | `gpu-work-in-series` |
| 13 | Launch overhead and recorded graphs | `many-small-operations` |
| 13 | Allocator, checkpointing of activations, offload, sharding with offload | `out-of-memory`, `data-in-wrong-memory`, `large-model-layout` |
| 13 | Direct transfers between GPUs, symmetric memory | `weak-multi-gpu-scaling` |
| 13 | Input pipeline | `gpu-waits-for-data` |
| 13 | Distributed training, also with the compiler | `weak-multi-gpu-scaling`, `large-model-layout`, `compile-not-helping` |
| 13 | Profiling all ranks | `straggler` |
| 13 | Performance tests in continuous integration, public benchmarks | `early-warning`, `slower-after-change`, `unstable-measurement` |
| 14 | Compiler stages, changing shapes, going back to eager mode, graph breaks, recompiles | `compile-not-helping` |
| 14 | Wrong numbers after compiling | `wrong-after-speedup` |
| 14 | Writing, tuning and profiling custom kernels | `slow-kernel`, `wrong-custom-kernel`, `best-setting-unknown` |
| 14 | XLA and TPU | `tpu-and-other-accelerators` |
| 15 | Separate prefill and decode, scaling and moving the cache | `split-prefill-decode` |
| 15 | Tensor, pipeline, expert, data and sequence layouts for serving | `served-model-over-gpus` |
| 15 | Speculative decoding and several tokens per step, their quality and cost | `decoding-feature-slow`, `slow-token-rate` |
| 15 | Mixing decode steps of several requests | `low-serving-throughput` |
| 15 | Output that must follow a format | `decoding-feature-slow` |
| 15 | Expert routing, communication, replication | `served-model-over-gpus` |
| 16 | Metrics, counters and alerts | `early-warning` |
| 16 | Table of symptoms: low activity, preemptions, tail latency, low hit rate, memory errors, uneven clocks | `low-serving-throughput`, `kv-cache-full`, `tail-latency`, `low-cache-reuse`, `out-of-memory`, `slow-or-sick-gpu` |
| 16 | Finding wrong results, leaks and silent communication failures | `wrong-after-speedup`, `out-of-memory`, `hang-or-crash` |
| 16 | Batching and scheduling, prefill in pieces, latency-aware routing | `fixed-output-serving`, `low-serving-throughput`, `slow-first-token`, `slow-token-rate`, `tail-latency` |
| 16 | Overlap, throughput against latency, power and heat | `gpu-work-in-series`, `low-serving-throughput`, `slow-or-sick-gpu` |
| 16 | Handling of errors | `serving-failures` |
| 16 | Offloading the cache, memory pools | `kv-cache-full`, `data-in-wrong-memory` |
| 16 | Quantization for serving | `quality-floor-shrink` |
| 16 | Shorter and cleaner prompts, small model first, merged requests, length limits | `unneeded-model-work` |
| 16 | Prefix caching | `low-cache-reuse` |
| 16 | Streaming answers | `slow-first-token` |
| 17 | Why and how to separate prefill and decode, pools, routing | `split-prefill-decode` |
| 17 | Priorities and early refusal | `tail-latency` |
| 17 | Scaling the pools | `load-changes` |
| 18 | Decode kernels | `slow-token-rate`, `slow-kernel` |
| 18 | Shared cache pool, reuse, layout, size | `kv-cache-full`, `low-cache-reuse` |
| 18 | Cache transfer without copies | `split-prefill-decode` |
| 18 | Different hardware for each phase, CPU help for prefill | `split-prefill-decode`, `size-or-buy` |
| 18 | Refusal, service classes, failures | `tail-latency`, `serving-failures` |
| 18 | Moving capacity as load changes, hot spots | `load-changes`, `tail-latency` |
| 19 | Changing layout, precision, batch or chunk size while running | `load-changes` |
| 19 | Tuning kernels automatically, choosing kernels by available memory | `best-setting-unknown`, `slow-kernel` |
| 19 | Preparing the cache early, warming graphs ahead of demand | `slow-first-token`, `slow-start` |
| 19 | Compressing the cache while running | `kv-cache-full` |
| 19 | Learned controllers for settings | `load-changes`, `best-setting-unknown` |
| 19 | Switching memory allocators, replacing kernels at run time | `out-of-memory`, `load-changes` |
| 19 | Placement by link load, link telemetry, scheduling around congestion | `served-model-over-gpus`, `weak-multi-node-scaling`, `load-changes` |
| 19 | Rebalancing experts, predicting experts | `served-model-over-gpus` |
| 19 | Stopping early, skipping layers, dropping tokens | `quality-floor-shrink` |
| 19 | Expert models in little memory | `edge-device`, `data-in-wrong-memory` |
| 20 | Kernels written or tuned by AI, smart compilers | `best-setting-unknown` |
| 20 | AI help in running clusters | `early-warning`, `hang-or-crash` |
| 20 | Very large clusters and models, new algorithms found by AI | left out: research outlook |
| App. | Mindset, cost, documentation | `general`, `size-or-buy`, `early-warning` |
| App. | Hardware planning, balance of CPU, memory and storage per GPU | `size-or-buy` |
| App. | Shared CPU and GPU memory | `data-in-wrong-memory` |
| App. | Scaling, links, network health, network settings, gradient compression | `weak-multi-gpu-scaling`, `weak-multi-node-scaling` |
| App. | Operating system, driver, containers | `host-interference`, `gpu-not-used`, `container-slower` |
| App. | Firmware and switch service | `slow-or-sick-gpu`, `weak-multi-gpu-scaling` |
| App. | Sharing, packing, CPU cores per job | `shared-gpu` |
| App. | Storage, small files, caching, compression, formats, augmentation | `slow-storage`, `gpu-waits-for-data` |
| App. | Profiling, load balance, alerts, regression tests | `general`, `straggler`, `early-warning`, `slower-after-change` |
| App. | GPU programming, precision, fusion | `slow-kernel`, `uneven-work-inside-gpu`, `many-small-operations`, `slow-model-step` |
| App. | Serving on one and on several nodes, warm-up, bursts, edge | `low-serving-throughput`, `served-model-over-gpus`, `slow-start`, `edge-device` |
| App. | Power, heat, packing work for energy | `energy-use`, `slow-or-sick-gpu` |
| App. | Resilience, heat and memory fragments in long jobs | `lost-training-time`, `slows-down-over-time` |
| App. | Asynchronous training | left out: changes the training itself |
| App. | Security and compliance, adaptive cooling, energy price scheduling | left out: other owners |

## Left out on purpose

- **Background and outlook**: company stories, team roles, vendor roadmaps, optics and rack design, clusters of millions of GPUs. There is nothing to measure or change in a user's workload.
- **Data center work**: cooling, power supply, buying energy when it is cheap. The harness reports heat and power limits and hands them to the owner.
- **Asynchronous training on old weights**: it changes what is trained, not only how fast. The user must decide that. The same holds for early exit, layer skipping and pruning: the card names them, and says that they need training and a quality floor.
- **Advice the harness does not follow without the owner**: turning off error correction, raising power limits, changing kernel, network or thread priorities on a shared machine. Cards name the cause; the change needs an approval.
- **Security and compliance**: not a performance topic. A performance change must not weaken them.
- **Numbers for one GPU generation**: peaks, bandwidths and best sizes age quickly. Cards ask for a measurement on the machine at hand.

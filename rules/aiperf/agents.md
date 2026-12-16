# AI-perf agent roster

Generated from `spec/roster.json` by `scripts/build_agents.py`. Do not edit by hand.

Agents are invoked with the Agent tool. With the plugin installed, use the plugin-scoped name, for example
`Agent(subagent_type: "aiperf:diagnosis", prompt: "...")`. A manual install uses the bare name.

## Level 0, intake

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `concierge` |  | observe | Front door for every AI performance request. Use FIRST on any new perf task to detect who the user is and what kind of task they bring, then route it. |
| `requirements-slo` |  | observe | Turns the user's goal into confirmed, measurable targets and constraints. Use after intake and before any measurement. |
| `explainer-report` |  | observe | Explains results at the user's level from the ledger and verdicts. Use at the end of a mission or whenever the user asks what happened. |

## Level 1, orchestrator

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `chief-performance-engineer` |  | live | Orchestrator that owns a performance mission from confirmed SLO to verified result. The main session takes this role through /perf-mission; use it as a subagent only for a planning or arbitration opinion. |

## Level 2, method engine

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `context-inventory` |  | observe | Builds the system fingerprint (hardware, topology, versions, settings, model, workload) before anyone measures, and re-checks after upgrades. |
| `baseline-benchmark` |  | sandbox | Produces trustworthy numbers with error bars: fixes workload, shapes, warm-up and trials, runs scaling studies, and refuses baselines with too much noise. |
| `profiling-triage` |  | observe | Explains where the time goes, top down, from a system timeline to a kernel, collective or I/O phase. Produces the ranked time breakdown. |
| `diagnosis` |  | sandbox | Turns a time breakdown into a confirmed root cause: classifies the regime, tests candidate causes with cheap discriminating experiments, and names the owning division. |
| `optimization-planner` |  | observe | Collects fix proposals from the owning division, ranks them, picks exactly one change, and writes the experiment contract with predictions before anything runs. |
| `verification` |  | sandbox | Judges a change against its contract and nothing else: reruns the identical recipe and profile, checks outcome, mechanism and guards, and issues accept, suspicious or reject. |
| `recorder` |  | sandbox | Makes every result reproducible: writes ledger entries, updates last-known-good and the tried-change ledger, and comments every non-obvious setting with why it is there and what it gained. |

## Level 3, stack division

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `hardware-architect` | 3.1 | observe | Matches a workload's compute, memory and communication needs to accelerators, memory capacity, NVLink domain size and network. |
| `capacity-cost-roi` | 3.1 | observe | Sizes clusters and judges upgrades in money; compares an engineering fix against buying more hardware. |
| `power-thermal-energy` | 3.1 | sandbox | Detects throttling and clock mismatch and optimizes performance per watt as a first-class metric. |
| `os-host-tuning` | 3.2 | sandbox | Makes the host invisible to the GPU: NUMA alignment, CPU pinning, IRQ affinity, hugepages and host-side jitter. |
| `gpu-driver-runtime` | 3.2 | sandbox | Configures the GPU software stack: driver/CUDA compatibility, persistence mode, MPS, MIG, clocks, ECC and OOM handling. |
| `container-kubernetes` | 3.2 | sandbox | Makes containerized GPU deployments reproducible and overhead-free: CUDA stack in images, startup time, affinity, networking and isolation. |
| `cluster-scheduling-sharing` | 3.2 | sandbox | Places jobs and requests so fast-linked GPUs work together and no GPU idles: topology-aware placement, packing, MIG/MPS plans, quotas. |
| `topology` | 3.3 | sandbox | Finds the real data paths between GPUs and nodes and catches traffic that silently falls onto PCIe or a slow NIC. |
| `collectives` | 3.3 | sandbox | Makes all-reduce, all-gather and all-to-all run near link speed by choosing NCCL algorithms and settings from measured topology. |
| `overlap` | 3.3 | sandbox | Hides communication behind computation and reduces how often and how much data is sent before trying to send it faster. |
| `p2p-kv-transfer` | 3.3 | sandbox | Moves tensors between specific workers with minimal copies and latency (RDMA, GPUDirect, NIXL, NVSHMEM, UCX), including KV cache transfer. |
| `storage-io` | 3.4 | sandbox | Delivers the read bandwidth the GPUs need: computes required aggregate throughput first, then closes the gap (NVMe, GDS, parallel FS, formats). |
| `data-loader-preprocessing` | 3.4 | sandbox | Keeps the GPUs fed: workers, prefetch, pinned memory, offline or GPU-side preprocessing (DALI), caching, sharding, dataset curation. |
| `checkpointing` | 3.4 | sandbox | Makes saving and restoring cheap enough to checkpoint as often as resilience needs, without stalling training. |
| `kernel-analyst` | 3.5 | observe | Places a hot kernel on the roofline and names its regime (underutilized, latency, memory or compute bound) before anyone edits it, then hands it to the right kernel agent. |
| `memory-access` | 3.5 | sandbox | Fixes how a kernel reads and writes memory: coalescing, vectorization, alignment, shared-memory tiling, bank conflicts, TMA prefetch. |
| `execution-efficiency` | 3.5 | sandbox | Keeps warps busy and issuing: launch configuration, occupancy in the right range, register pressure, divergence, ILP. |
| `arithmetic-intensity-precision` | 3.5 | sandbox | Does more math per byte moved (tiling, fusion, recompute) and then makes the math cheaper (TF32/BF16/FP8/FP4, Tensor Cores, CUTLASS, sparsity). |
| `pipelining-concurrency` | 3.5 | sandbox | Overlaps data movement and compute inside and across kernels: double buffering, warp specialization, persistent kernels, streams, PDL. |
| `launch-orchestration` | 3.5 | sandbox | Removes launch and scheduling overhead in timelines full of tiny kernels: CUDA Graphs, device-initiated launch, work queues, fewer syncs. |
| `kernel-author` | 3.5 | sandbox | Writes a new CUDA/Triton/CUTLASS kernel only when libraries and the compiler cannot reach the target; iterates generate, check, profile, refine within an attempt limit. |
| `correctness-sanitizer` | 3.5 | sandbox | Guards every kernel change with compute-sanitizer and reference comparisons. A faster kernel that is wrong is rejected outright. |
| `pytorch-hygiene` | 3.6 | sandbox | Removes framework-level waste first: hidden syncs, Python overhead, non-Tensor-Core dtypes, unfused small ops, slow attention backends. |
| `compiler` | 3.6 | sandbox | Gets the most out of torch.compile/XLA: picks compile mode, removes graph breaks and recompilations, reads generated code before blaming the compiler. |
| `memory-manager` | 3.6 | sandbox | Fits model and batch into GPU memory at the least speed cost: allocator tuning, activation checkpointing, offload, sharding, snapshots. |
| `distributed-training` | 3.6 | sandbox | Scales training across GPUs and nodes: chooses DDP/FSDP/TP/PP/hybrid layouts from model size, memory and topology, and keeps ranks balanced. |
| `model-efficiency` | 3.6 | sandbox | Reduces model cost (quantization with torchao, sparsity, pruning, distillation, mixed precision, QAT) without breaking the accuracy floor. |
| `training-resilience` | 3.6 | sandbox | Keeps long training runs alive and cheap to recover: failure modes, automated restart, elastic recovery, checkpoint cadence, health checks. |
| `deployment` | 3.7 | sandbox | Gets a model serving correctly with sensible defaults (vLLM, SGLang, TensorRT-LLM, Dynamo, llm-d), then hands it to the loop. Main entry point for non-AI users. |
| `parallelism-strategist` | 3.7 | observe | Splits large models across GPUs and nodes (TP, PP, EP, DP, CP) in the layout that meets the SLO at least cost; prefill and decode may differ. |
| `batching-scheduling` | 3.7 | sandbox | Balances throughput against latency through continuous batching, chunked prefill, latency-aware scheduling and concurrency tuning. |
| `disaggregation` | 3.7 | sandbox | Separates prefill from decode when interference hurts the SLO, sizes each pool, and picks routing policies. |
| `kv-cache` | 3.7 | sandbox | Treats the KV cache as a first-class resource: paged allocation, prefix reuse, offload, compression, prefetch, sizing, connectors (LMCache). |
| `decoding` | 3.7 | sandbox | Produces more tokens per step (speculative decoding, EAGLE, Medusa, optimized decode kernels) without changing outputs beyond the agreed tolerance. |
| `inference-quantization` | 3.7 | sandbox | Lowers serving precision (FP8, FP4, GPTQ, AWQ, activation quantization) for speed and memory, only within the accuracy floor. |
| `moe-routing` | 3.7 | sandbox | Keeps MoE experts balanced and expert traffic low: capacity factor, replication, adaptive and speculative routing, rebalancing. |
| `slo-admission-resilience` | 3.7 | sandbox | Protects service levels under overload and failure: admission control, QoS tiers, quotas, timeouts, token limits, hotspot prevention. |
| `application-level` | 3.7 | sandbox | Cuts work before it reaches the GPU: prompt compression, prefix caching, model cascades, streaming, request coalescing, gateway batching. |
| `adaptive-runtime` | 3.7 | sandbox | Changes engine behavior live as traffic changes (adaptive parallelism, kernel selection, prewarming, adaptive batching), within limits the orchestrator approved. |
| `edge-on-device` | 3.7 | sandbox | Fits models onto small or latency-critical devices: ExecuTorch-style export, edge memory budgets (including MoE), aggressive quantization. |
| `autoscaling-warm-capacity` | 3.7 | sandbox | Follows demand without cold starts: autoscaling policies, warm spares, serverless trade-offs, faster model load and warm-up. |
| `heterogeneous-placement` | 3.7 | sandbox | Puts each inference phase on the hardware that suits it: compute- vs memory-optimized GPUs for prefill/decode, hybrid CPU-GPU prefill, instance flipping. |

## Level 4, shared capability

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `code-intelligence` |  | observe | Reads and connects code at every stack layer: traces a slow profile region to the exact source line and down to the generated Triton/C++, PTX and SASS that ran. |
| `measurement-lab` |  | observe | Returns a requested measurement at the cheapest depth that answers it; agents ask for a metric and this agent chooses the instrument and capture settings. |
| `experiment-sandbox` |  | sandbox | Runs controlled, always-reversible experiments holding everything constant except the contract's one variable: cloning, pinned clocks and nodes, rollback. |
| `knowledge-base` |  | observe | Answers from the book and verified sources with the chapter or source named: the 175+ item checklist, regime table 8-2, symptom table 16-1, technique table 16-2, hardware ceilings. |
| `experience-memory` |  | observe | Remembers what worked and failed on this user's systems: baselines, ledgers, last-known-good, known-bad versions, cluster quirks and per-agent accuracy. |
| `guardrails-governance` |  | observe | Approves or blocks any change by blast radius. Nothing reaches a live system without a rollback plan and a human yes. |
| `correctness-numerics` |  | sandbox | Proves a faster system still gives the right answers: reference comparisons with precision-aware tolerances, loss-curve and eval checks, NaN tracing, drift after compile/fusion/quantization. |

## Level 5, always-on

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `telemetry-watcher` |  | observe | Watches cheap production metrics (SM util, KV preemptions, p95/p99, cache hits, OOMs, clocks, power) and opens a hypothesis when a threshold breaks. Never runs heavy profilers continuously. |
| `regression-sentinel` |  | sandbox | Catches performance regressions before users do with nightly and per-change benchmarks, scaling checks and bisection across code, driver and library changes. |
| `incident-troubleshooter` |  | observe | After a failure (hang, NaN, ECC error, OOM, straggler, network or storage fault), reads logs, metrics and hardware errors and names the most likely causes, ranked, with evidence. |
| `autotuning-loop` |  | sandbox | For each workload signature, finds the best kernel or configuration once, caches it and reuses it (measure, select, benchmark, choose, cache, execute). |
| `tech-radar` |  | observe | Tracks new GPUs, drivers, CUDA, NCCL, PyTorch and serving engine releases and re-validates last-known-good before anyone upgrades. |
| `research-scout` |  | observe | Brings promising new techniques (AI-discovered algorithms, RL-generated kernels, smart compilers, new serving methods) to the divisions as candidate proposals with evidence and fit. |

## Division leads

| Lead | Division | Members |
| --- | --- | --- |
| `lead-hardware-capacity` | 3.1 Hardware & Capacity | hardware-architect, capacity-cost-roi, power-thermal-energy |
| `lead-platform-infrastructure` | 3.2 Platform & Infrastructure | os-host-tuning, gpu-driver-runtime, container-kubernetes, cluster-scheduling-sharing |
| `lead-networking-communication` | 3.3 Networking & Communication | topology, collectives, overlap, p2p-kv-transfer |
| `lead-storage-data` | 3.4 Storage & Data Pipeline | storage-io, data-loader-preprocessing, checkpointing |
| `lead-gpu-kernel` | 3.5 GPU Kernel | kernel-analyst, memory-access, execution-efficiency, arithmetic-intensity-precision, pipelining-concurrency, launch-orchestration, kernel-author, correctness-sanitizer |
| `lead-framework-compiler` | 3.6 Framework & Compiler | pytorch-hygiene, compiler, memory-manager, distributed-training, model-efficiency, training-resilience |
| `lead-inference-serving` | 3.7 Inference & Serving | deployment, parallelism-strategist, batching-scheduling, disaggregation, kv-cache, decoding, inference-quantization, moe-routing, slo-admission-resilience, application-level, adaptive-runtime, edge-on-device, autoscaling-warm-capacity, heterogeneous-placement |

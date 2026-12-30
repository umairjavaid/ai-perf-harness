# AI-perf agent roster

Generated from `spec/roster.json` by `scripts/build_agents.py`. Do not edit by hand.

All are called through one entry of the Agent tool, so that their list costs nothing while nobody needs it. The prompt starts with the agent's name:
`Agent(subagent_type: "aiperf:specialist", prompt: "diagnosis: ...")`. A manual install uses the bare name `specialist`.
`perfctl agent <name>` prints an agent's instructions.

## Level 0, intake

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `intake` |  | observe | Front door for every AI performance request. Works out who the user is and what they want, turns the goal into measurable targets, guards and a budget in one pass, and drafts the mission for the user to confirm. |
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
| `capacity-planning` | 3.1 | observe | Matches a workload to hardware and judges the choice in money: accelerator, memory, link and node counts, CPU or GPU placement for each stage, and an engineering fix against buying more hardware. |
| `power-thermal-energy` | 3.1 | sandbox | Detects throttling and clock mismatch and optimizes performance per watt as a first-class metric. |
| `os-host-tuning` | 3.2 | sandbox | Makes the host invisible to the GPU: NUMA alignment, CPU pinning, IRQ affinity, hugepages and host-side jitter. |
| `gpu-driver-runtime` | 3.2 | sandbox | Configures the GPU software stack: driver/CUDA compatibility, persistence mode, MPS, MIG, clocks, ECC and OOM handling. Applies only with: needs nvidia_gpu. |
| `container-cluster` | 3.2 | sandbox | Makes containerized GPU deployments reproducible and overhead-free and places jobs so no GPU idles: CUDA stack in images, startup time, affinity, Kubernetes scheduling, MIG and MPS sharing plans, quotas. Applies only with: needs container. |
| `collectives-network` | 3.3 | sandbox | Makes multi-GPU and multi-node communication run near link speed: finds the real data paths, tunes NCCL from measured topology, and hides communication behind computation. Applies only with: at least 2 GPUs. |
| `data-pipeline` | 3.4 | sandbox | Keeps the GPUs fed and checkpoints cheap: required read throughput against what storage delivers, DataLoader workers and pinned memory, GPU-side preprocessing, caching, and save and restore cost. |
| `kernel-analyst` | 3.5 | observe | Places a hot kernel on the roofline and names its regime (underutilized, latency, memory or compute bound) before anyone edits it, then hands it to the right kernel agent. Applies only with: needs nvidia_gpu. |
| `kernel-optimizer` | 3.5 | sandbox | Fixes a hot GPU kernel in the regime the Kernel Analyst named: memory access, warp execution and occupancy, arithmetic intensity and precision, pipelining and streams, and launch overhead (CUDA Graphs). Applies only with: needs one of nvidia_gpu, tpu, amd_gpu. |
| `kernel-author` | 3.5 | sandbox | Writes a new CUDA, Triton or CUTLASS kernel only when libraries and the compiler cannot reach the target, and proves it correct with Compute Sanitizer and a reference comparison before it is timed. Applies only with: needs nvidia_gpu. |
| `pytorch-hygiene` | 3.6 | sandbox | Removes framework-level waste first: hidden syncs, Python overhead, non-Tensor-Core dtypes, unfused small ops, slow attention backends. |
| `compiler` | 3.6 | sandbox | Gets the most out of torch.compile/XLA: picks compile mode, removes graph breaks and recompilations, reads generated code before blaming the compiler. |
| `memory-manager` | 3.6 | sandbox | Fits model and batch into GPU memory at the least speed cost: allocator tuning, activation checkpointing, offload, sharding, snapshots. |
| `distributed-training` | 3.6 | sandbox | Scales training across GPUs and nodes and keeps it running: DDP, FSDP, tensor, pipeline and hybrid layouts from model size, memory and topology, balanced ranks, and recovery from faults. Applies only with: at least 2 GPUs; training tasks. |
| `deployment` | 3.7 | sandbox | Gets a model serving correctly with sensible defaults (vLLM, SGLang, TensorRT-LLM, Dynamo, llm-d), then hands it to the loop. Main entry point for non-AI users. Applies only with: inference tasks. |
| `quantization` | 3.7 | sandbox | Makes the model smaller or cheaper under an accuracy floor: weight and activation quantization, FP8, pruning and distillation, and export to edge or on-device runtimes. |
| `engine-tuning` | 3.7 | sandbox | Tunes one serving engine on one node: batching and scheduling, KV cache and prefix caching, decoding and speculative decoding, and application-level savings such as prompt and response caching. Applies only with: models of the kind llm_serving; inference tasks. |
| `scale-out-inference` | 3.7 | sandbox | Spreads inference over several GPUs or nodes: tensor and pipeline parallel layouts, prefill and decode disaggregation, MoE expert routing, and KV or tensor transfer between workers. Applies only with: at least 2 GPUs; models of the kind llm_serving; inference tasks. |
| `serving-operations` | 3.7 | sandbox | Keeps a served model inside its SLO under real traffic: admission control and load shedding, autoscaling and warm capacity, and runtime adaptation of batch, precision and routing. Applies only with: inference tasks. |
| `classic-model-serving` | 3.7 | sandbox | Tunes servers for fixed-output models (classifiers, detectors, segmenters, embeddings, speech): Triton Inference Server, TorchServe and ONNX Runtime batching, instances, execution providers and pre- and post-processing. Applies only with: models of the kind classic_serving. |
| `recommender-systems` | 3.7 | sandbox | Tunes ranking and recommendation models whose cost is in large embedding tables: sharding and caching of tables, lookup kernels, feature pipelines, and ranking latency at the query rate. Applies only with: models of the kind recommender. |
| `generative-media` | 3.7 | sandbox | Tunes diffusion and other generative image, video and audio models: denoising steps and schedulers, component placement, compile and attention kernels, and batching, judged by seconds per image under a quality guard. Applies only with: models of the kind image_generation. |

## Level 4, cross-cutting check (called at a named step of the loop)

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `guardrails-governance` |  | observe | Approves or blocks any change by blast radius. Nothing reaches a live system without a rollback plan and a human yes. |
| `correctness-numerics` |  | sandbox | Proves a faster system still gives the right answers: reference comparisons with precision-aware tolerances, loss-curve and eval checks, NaN tracing, drift after compile/fusion/quantization. |
| `code-intelligence` |  | observe | Maps a hot spot to code: traces a slow profile region to the exact source line, config or flag, and down to the generated Triton or C++, PTX and SASS that ran. Use in the Diagnose step when the breakdown names a region but not where it lives. |

## Level 5, on demand (called by a command or when a stop rule asks)

| Agent | Division | Class | Use when |
| --- | --- | --- | --- |
| `regression-sentinel` |  | sandbox | Catches performance regressions before users do with nightly and per-change benchmarks, scaling checks and bisection across code, driver and library changes. |
| `incident-troubleshooter` |  | observe | After a failure (hang, NaN, ECC error, OOM, straggler, network or storage fault), reads logs, metrics and hardware errors and names the most likely causes, ranked, with evidence. |
| `autotuning-loop` |  | sandbox | Tunes one numeric or categorical setting by measurement instead of argument: runs a short sweep inside a contract, picks the best value, and caches it per workload signature. Use when the planner's best proposal is a setting with several plausible values (batch size, worker count, max-num-seqs, compile mode). |
| `research-scout` |  | observe | Looks outside the team's playbook when it runs dry: new techniques, engine and library releases, and tricks the book does not cover, brought back as candidate proposals with sources. Use when a bottleneck is parked, the stop check reports ideas exhausted, or before an upgrade. |

## Division routing

A division with a lead is routed in two calls (route, then merge). A division without a lead has one or two
specialists: the orchestrator calls them directly with the work order.

| Division | Lead | Members |
| --- | --- | --- |
| 3.1 Hardware & Capacity | none (direct) | capacity-planning, power-thermal-energy |
| 3.2 Platform & Infrastructure | `lead-platform-infrastructure` | os-host-tuning, gpu-driver-runtime, container-cluster |
| 3.3 Networking & Communication | none (direct) | collectives-network |
| 3.4 Storage & Data Pipeline | none (direct) | data-pipeline |
| 3.5 GPU Kernel | `lead-gpu-kernel` | kernel-analyst, kernel-optimizer, kernel-author |
| 3.6 Framework & Compiler | `lead-framework-compiler` | pytorch-hygiene, compiler, memory-manager, distributed-training |
| 3.7 Inference & Serving | `lead-inference-serving` | deployment, quantization, engine-tuning, scale-out-inference, serving-operations, classic-model-serving, recommender-systems, generative-media |

# Scenarios

Written by `perfctl scenario --markdown > docs/SCENARIOS.md` from `spec/scenarios.json`. Do not edit it by hand.

What a user sees, the first cheap measurement, how its result separates the causes, the kind of fix, the proof, and the one agent to call when stuck. During work, `perfctl scenario` lists them and `perfctl scenario <id>` prints one card. A card lists candidates; the measurement decides.

56 scenarios: 7 used in a real session, 15 with only their code tested, 34 never tested.

## Any performance problem, also one that is not on the list

1. Make the number trustworthy. One command, one measure, the same answer checked every time, repeated until old against old shows no difference.
2. Split the time into parts that add up to at least 90% of the total. Time what is left over; never leave it unnamed.
3. Take the largest part and ask: is it working or waiting? On what: CPU, accelerator, memory, copy, disk, network, a lock or queue, another service, or start-up?
4. Work out what it should cost: the bytes or operations it needs over the measured speed of that resource. Near that limit, only less work helps. Far from it, something is in the way.
5. Test the cause before fixing it: fake, cache, halve or skip that part. The time this saves is the most a fix can win. Little saved means a wrong cause: go back to step 2.
6. Choose the cheapest fix for the kind of cause. Work not needed: remove it. Work repeated: keep the result. Waiting: overlap it. Wrong place: move it. A shared resource: divide or limit it. A real limit: less work, lower precision or other hardware. Something broken: repair it or hand it over.
7. Change it, compare before and after with the same command, check the answer, keep it only if it is better. Then split again: the largest part is now another one.
8. Two fixes in a row that did nothing mean the split is wrong. Run a profiler (`perfctl where`), one level deeper. Still stuck: call the one specialist whose area holds the largest part, with your measurements. No area fits: research-scout.

## Overview

| Scenario | Area | If stuck | Tested | Book chapters |
| --- | --- | --- | --- | --- |
| [GPU idle while it waits for input data](#gpu-waits-for-data) | training | `data-pipeline` | checks: simulated demo only; two test apps showed almost no gain on the laptop GPU | 5, 8, 13 |
| [GPU is busy, but the model step is slow](#slow-model-step) | training | `pytorch-hygiene` | session: one small app on a laptop GPU, 3.2x (Dec 18 2026; record not in the repository yet) | 9, 13, 14 |
| [CPU busy launching many small GPU operations](#many-small-operations) | framework | `pytorch-hygiene` | session: one small app on a laptop GPU, 6.0x (Dec 18 2026; record not in the repository yet) | 8, 12, 13 |
| [torch.compile is slow, recompiles or gives nothing](#compile-not-helping) | framework | `compiler` | never: no run | 13, 14 |
| [Out of GPU memory](#out-of-memory) | memory | `memory-manager` | checks: preflight refuses runs that cannot fit; no model session | 3, 13 |
| [More GPUs in one machine give too little](#weak-multi-gpu-scaling) | distributed | `distributed-training` | never: no run on more than one GPU | 4, 13 |
| [Speed collapses beyond one machine](#weak-multi-node-scaling) | distributed | `collectives-network` | checks: tested on fake local nodes only | 4 |
| [One rank or machine holds back the rest](#straggler) | distributed | `distributed-training` | checks: per-rank spread tested on fake nodes only | 4, 13, 15 |
| [Choosing how to split a model over GPUs](#large-model-layout) | distributed | `distributed-training` | never: no run | 13, 15, 19 |
| [Checkpoints stop training](#checkpoint-stalls) | training | `data-pipeline` | never: no run | 5 |
| [Fast at first, slower after minutes or hours](#slows-down-over-time) | training | `power-thermal-energy` | never: no run | 2, 3, 13 |
| [Much of the paid time trains nothing](#lost-training-time) | training | `distributed-training` | never: no run | 1, 5 |
| [Reinforcement learning or rollout-based training is slow](#rl-post-training) | training | `distributed-training` | never: no run | outside |
| [Faster, but the answers or the loss changed](#wrong-after-speedup) | correctness | `correctness-numerics` | checks: output comparison and token-distribution check tested on small programs | 6, 14, 16 |
| [First token or first response comes late](#slow-first-token) | inference | `engine-tuning` | never: no session aimed at this alone | 15, 16, 17 |
| [Tokens come out slowly](#slow-token-rate) | inference | `engine-tuning` | session: one small model server on a laptop GPU, 7611 to 4784 ms (Dec 2026) | 15, 16, 18 |
| [Too few requests per GPU, or too high a cost per request](#low-serving-throughput) | inference | `engine-tuning` | never: no run | 16 |
| [Most requests are fine, some are very slow](#tail-latency) | inference | `serving-operations` | never: no run | 16, 18 |
| [Key-value cache runs out while serving](#kv-cache-full) | inference | `engine-tuning` | never: no run | 16, 18, 19 |
| [Repeated prompts are computed again](#low-cache-reuse) | inference | `engine-tuning` | never: no run | 16, 18 |
| [Prefill and decode disturb each other, or their split is slow](#split-prefill-decode) | inference | `scale-out-inference` | never: no run | 4, 15, 17, 18 |
| [Speculative decoding, JSON output or adapters make serving slower](#decoding-feature-slow) | inference | `engine-tuning` | never: no run | 15 |
| [An agent, chat chain or retrieval pipeline is slow](#agents-and-retrieval) | inference | `engine-tuning` | never: no run | outside |
| [Slow start: containers, model loading, warm-up](#slow-start) | platform | `container-cluster` | never: no run | 3, 5, 16, 19 |
| [Serving classifiers, detectors, embeddings or speech is slow](#fixed-output-serving) | inference | `classic-model-serving` | checks: recipes tested against a local stand-in server | 16 |
| [Recommender or ranking model with large embedding tables](#recommender) | inference | `recommender-systems` | never: no run | outside |
| [Image, video or audio generation is slow](#image-video-generation) | inference | `generative-media` | never: no run | outside |
| [Model runs on a CPU](#cpu-only-inference) | inference | `engine-tuning` | never: no language model run on a CPU server | outside |
| [Making the model smaller or cheaper without losing quality](#quality-floor-shrink) | inference | `quantization` | never: no run | 9, 13, 16 |
| [Model on a phone, Jetson or other small device](#edge-device) | inference | `quantization` | checks: recorded device output only, no device run | 19 |
| [One GPU kernel takes most of the time](#slow-kernel) | kernel | `kernel-analyst` | checks: regime naming tested on recorded counter files; no kernel tuning session | 6 to 10, 14 |
| [Copies between CPU and GPU cost too much](#host-device-copies) | kernel | `kernel-optimizer` | session: one small CUDA app, 2.65x (Dec 25 2026) | 3, 11, 13 |
| [A custom kernel crashes or gives wrong results](#wrong-custom-kernel) | kernel | `kernel-author` | never: no run | 6 |
| [The GPU itself runs slower than it should](#slow-or-sick-gpu) | platform | `power-thermal-energy` | checks: guard and doctor read these; no session on a faulty GPU | 2, 3, 16 |
| [The program does not use the GPU at all](#gpu-not-used) | platform | `gpu-driver-runtime` | checks: machine check and fallback detection tested, no session | 3 |
| [The CPU side disturbs the job: jitter, far memory, too many threads](#host-interference) | platform | `os-host-tuning` | never: no run | 3 |
| [Slower inside a container or on Kubernetes than on the machine](#container-slower) | platform | `container-cluster` | session: one CPU service with a CPU limit in Docker, 2.9x measured again (Dec 18 2026) | 3 |
| [Several jobs or users share GPUs badly](#shared-gpu) | platform | `gpu-driver-runtime` | never: no run | 2, 3 |
| [Disk, network file system or object store is slow](#slow-storage) | platform | `data-pipeline` | never: no run | 5 |
| [CPU, GPU and disk are all idle, yet it is slow](#everything-idle-but-slow) | platform | `code-intelligence` | session: one small service in Docker, 30x measured again (Dec 18 2026) | outside |
| [A CPU program, script or service is slow](#ordinary-program) | platform | `code-intelligence` | session: small CPU apps in Docker, 1.4x to 5.2x measured again (Dec 18 2026) | outside |
| [The job hangs or crashes](#hang-or-crash) | operations | `incident-troubleshooter` | checks: crash guard and refusals tested; no incident session | 4, 16 |
| [It used to be faster](#slower-after-change) | operations | `regression-sentinel` | checks: comparison with a stored baseline tested; no session | 13, 16 |
| [Timings jump around or cannot be trusted](#unstable-measurement) | operations | `baseline-benchmark` | checks: noise rules and alternating runs tested; drift only in simulation | 13, Appendix |
| [Which hardware, how many GPUs, what will it cost](#size-or-buy) | operations | `capacity-planning` | never: estimates are not checked against a real run | 1, 2, 20, Appendix |
| [Too much power or energy for the work](#energy-use) | operations | `power-thermal-energy` | never: no run | 2, 16, Appendix |
| [TPU, AMD, Trainium, Gaudi or another accelerator](#tpu-and-other-accelerators) | platform | `compiler` | checks: TPU and AMD: recorded output only; Trainium and Gaudi: text only | 14 |
| [Independent GPU work runs one after the other](#gpu-work-in-series) | kernel | `kernel-optimizer` | never: no run | 10, 11, 12, 13 |
| [Work inside the GPU is uneven or changes at run time](#uneven-work-inside-gpu) | kernel | `kernel-optimizer` | never: no run | 8, 10, 12 |
| [Data sits in the wrong memory: offload, unified memory, superchips](#data-in-wrong-memory) | memory | `memory-manager` | never: no run | 2, 6, 13, 18, 19, Appendix |
| [One served model spread over several GPUs is slow](#served-model-over-gpus) | inference | `scale-out-inference` | never: no run | 15, 19 |
| [The model does work nobody needs](#unneeded-model-work) | inference | `engine-tuning` | never: no run | 16, 19 |
| [Settings are good at one load and bad at another](#load-changes) | inference | `serving-operations` | never: no run | 17, 18, 19 |
| [Serving slows down or breaks when one part fails](#serving-failures) | operations | `serving-operations` | never: no run | 16, 18 |
| [The best value of a setting is not known](#best-setting-unknown) | operations | `autotuning-loop` | checks: sweep and cache tested; no session | 9, 14, 19, 20 |
| [Nobody notices when performance drops](#early-warning) | operations | `regression-sentinel` | never: no run | 1, 13, 16, Appendix |

<a id="gpu-waits-for-data"></a>
## GPU idle while it waits for input data

**Often described as.** gpu utilization low during training, data loader slow, dataloader bottleneck, gpu starved for data, waiting for next batch, gpu idle at the start of each step, slow preprocessing augmentation decoding, tokenization slow in training.

**Measure first.** Time two things per step: waiting for the next batch, and the step itself. Then run the same steps on one batch kept in memory: the difference is the most any data fix can win.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| cached batch is not faster | input is not the problem | go to slow-model-step or many-small-operations |
| loader workers at full CPU | decode or transform work | more workers up to the free cores, cheaper transforms, do it once offline, or move it to the GPU |
| workers idle, disk or network busy | storage | go to slow-storage |
| workers idle, storage idle | batches made one after another in the main process, or slow hand-over | worker processes, prefetch, pinned memory |

**Proof.** Wait per step falls and step time falls with it. Guard: same samples, same order rule, same loss for a fixed seed.

**More.** `perfctl skill storage-and-dataloader`.

<a id="slow-model-step"></a>
## GPU is busy, but the model step is slow

**Often described as.** training step slow gpu at 100 percent, training is slow, slow training, model forward pass slow, low samples per second gpu busy, batch inference job slow on gpu, attention slow, epoch takes too long, fine-tuning is slow.

**Measure first.** Time forward, backward, optimizer and the rest with device synchronization. Compare achieved FLOPS with the GPU's peak for the precision in use.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| most time in matrix math in 32-bit | precision | TF32 or BF16 autocast |
| attention built from separate operations | no fused kernel | scaled_dot_product_attention or the library's flash path |
| memory far from full, throughput still rises with batch size | batch too small | larger batch; keep the learning-rate plan in mind |
| one kernel dominates | that kernel | go to slow-kernel |
| activations are recomputed although memory is free | checkpointing not needed | turn it off or checkpoint fewer blocks |

**Proof.** Samples or tokens per second rises, peak memory stays inside the limit. Guard: outputs within the tolerance of the new precision, loss band at a fixed seed.

**More.** `perfctl skill pytorch-hygiene-checklist torch-compile-debugging numerical-correctness`.

<a id="many-small-operations"></a>
## CPU busy launching many small GPU operations

**Often described as.** one cpu core at 100 percent and gpu low, many tiny kernels, python overhead, gpu utilization low cpu high, launch overhead, kernel launch overhead, gaps between kernels, cuda graphs.

**Measure first.** Count GPU operations per step and their mean length. If the mean is under about 10 microseconds, or GPU busy time is far below wall time while a CPU core is full, launching is the limit.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| host blocks inside the step | values read back to the CPU | remove or delay the read-back; log every N steps |
| long chains of elementwise operations | no fusion | torch.compile, or a fused library operation |
| fixed shapes, still launch-bound after fusion | launch cost itself | CUDA Graphs (reduce-overhead mode) |
| Python loops over tensors or parameters | work done one item at a time | vectorize; fused or foreach optimizer |

**Proof.** Operations per step and GPU idle time fall, wall time falls. Guard: same output.

**More.** `perfctl skill cuda-graphs-and-launch pytorch-hygiene-checklist`.

<a id="compile-not-helping"></a>
## torch.compile is slow, recompiles or gives nothing

**Often described as.** torch.compile slower, recompilation, graph breaks, compile takes too long, long compile time, dynamic shapes recompile, compiled model not faster.

**Measure first.** Separate compile time from steady steps. Run once with TORCH_LOGS=graph_breaks,recompiles and count both after warm-up. The target is zero recompiles.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| recompiles keep growing | changing shapes or changing Python values | mark dimensions dynamic, pad to a few sizes, keep constants constant |
| many graph breaks | data-dependent Python, prints, unsupported calls | move them out of the compiled part |
| breaks only where GPUs communicate | expected in distributed training | leave them; look inside each shard |
| no breaks, no gain | time is in kernels that were already fused | stop here; go to slow-kernel |
| only start-up is slow | whole model compiled at once, or cache lost | compile the repeated block; keep the compile cache |

**Proof.** Recompiles after warm-up are zero and steady step time falls. Guard: outputs match eager mode; count compile time in the total when the job is short.

**More.** `perfctl skill torch-compile-debugging`.

<a id="out-of-memory"></a>
## Out of GPU memory

**Often described as.** cuda out of memory, oom, runs out of vram, does not fit in gpu memory, cannot increase batch size, memory fragmentation, gpu memory keeps growing, memory leak.

**Measure first.** Do not retry at the same size. Estimate first (parameters x bytes, plus activations or cache), then read allocated, reserved and peak memory per step at a size that fits.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| the estimate alone exceeds the card | it cannot fit as it is | lower precision, shard, offload, or a larger GPU |
| reserved far above allocated | fragmentation | expandable segments, fewer distinct sizes, preallocated buffers |
| allocated grows every step | something keeps tensors alive | find the holder in a memory snapshot; detach what is stored |
| one short peak | activations or one temporary buffer | checkpoint the largest blocks, split that operation, accumulate gradients |
| fails only while compiling | the compiler's search | compile block by block, a lower compile mode |
| another process holds memory | shared GPU | go to shared-gpu; never kill someone else's process |

**Proof.** Peak memory falls below the limit with headroom and stays flat over many steps. Guard: step time lost is stated, same loss.

**More.** `perfctl skill gpu-memory-management workload-memory-estimation`.

<a id="weak-multi-gpu-scaling"></a>
## More GPUs in one machine give too little

**Often described as.** poor multi-gpu scaling, adding gpus does not help, 2 gpus not faster than 1, ddp slow, fsdp slow, scaling efficiency low, all-reduce slow, allreduce dominates the step, nvlink bandwidth.

**Measure first.** Run the same per-GPU batch on 1, 2 and N GPUs and compute efficiency. On N, get step time per rank and how much communication is not hidden behind compute.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| already slow on 1 GPU | not a scaling problem | fix the single GPU first |
| one rank is slower than the others | imbalance | go to straggler |
| link far below its measured ceiling | wrong path or backend | check topology, the GPU backend and the switch service; keep one communicator, never one per step |
| link fine, GPUs wait for it | not overlapped | start transfers as soon as data is ready, prefetch shards |
| link near its ceiling | too much data sent | sync less often, smaller types, another layout |
| input wait grows with GPU count | shared CPU or storage | go to gpu-waits-for-data |

**Proof.** Efficiency rises and communication time outside compute falls. Guard: same global batch and loss band.

**More.** `perfctl skill distributed-parallelism nccl-and-collectives`.

<a id="weak-multi-node-scaling"></a>
## Speed collapses beyond one machine

**Often described as.** multi-node training slow, multinode scaling, slow across nodes, infiniband not used, nccl falls back to sockets, rdma not working, cluster training slow, efa.

**Measure first.** Compare one node with two nodes at the same per-GPU batch. Then read the transport from an NCCL_DEBUG=INFO log and measure collective bandwidth between the two nodes against the network card's rate.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| log shows sockets while a fast fabric exists | fallback path | network interface choice, plugin or container device access |
| fast path in use, bandwidth low | wrong card, wrong NUMA side, no GPU-direct, or several GPUs behind one card | pair each GPU with its nearest card; check that the cards can carry all GPUs |
| retries or packet loss counted | sick or badly set network | hand the counters to its owner |
| bandwidth good, step still slow | too much sent across nodes | keep tight layers inside a node, sync less often, compress, reduce inside the network if the switches can |
| one node slow | bad node | go to straggler |

**Proof.** Collective bandwidth and scaling efficiency rise. Guard: same node set before and after, same loss band.

**More.** `perfctl skill multinode-measurement nccl-and-collectives cloud-fabrics-and-accelerators`.

<a id="straggler"></a>
## One rank or machine holds back the rest

**Often described as.** straggler, one gpu slower than the others, one rank slow, uneven gpu utilization, load imbalance, one node slower, experts unbalanced.

**Measure first.** Record step time per rank, without the time spent waiting in collectives. Swap or move the slow rank's work once and see whether slowness follows the machine or the data.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| slowness follows the machine | clocks, heat, link or host | go to slow-or-sick-gpu for that machine |
| slowness follows the data | uneven work | balance by tokens or cost, not by item count |
| the slow rank changes every step | host noise or uneven batches | go to host-interference; bucket by length |
| mixture-of-experts layers differ | hot experts | capacity limits, replicate or move hot experts |

**Proof.** Spread between slowest and median rank falls and the whole step gets faster.

**More.** `perfctl skill distributed-parallelism multinode-measurement`.

<a id="large-model-layout"></a>
## Choosing how to split a model over GPUs

**Often described as.** model too big for one gpu, tensor parallel or pipeline parallel, which parallelism, sharding strategy, pipeline bubbles, mixture of experts training slow, long context sequence parallel.

**Measure first.** Write down memory per GPU (states, activations or cache) and bytes sent per step for each layout that fits. Measure only the best two, on a few steps.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| fits on one GPU | no split needed | plain data parallel, or one replica per GPU |
| states do not fit | weights and optimizer | sharded data parallel |
| a layer is too big or too slow | needs tensor parallel | keep it inside the fastest link domain |
| idle time at stage edges | pipeline bubbles or uneven stages | more micro-batches, balance stages by time |

**Proof.** Throughput per GPU rises at the same peak memory limit. Guard: same loss or same outputs as the smaller reference.

**More.** `perfctl skill distributed-parallelism workload-memory-estimation`.

<a id="checkpoint-stalls"></a>
## Checkpoints stop training

**Often described as.** checkpoint slow, saving checkpoint blocks training, training pauses every n steps, slow checkpoint restore, resume takes long.

**Measure first.** Time a save split into copy to host, write and wait. Time one restore as well. Overhead is stall x number of saves over total time.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| write time dominates, one file | one writer | sharded, parallel save to fast local disk, then copy away |
| stall equals the whole save | save is synchronous | asynchronous save (needs host memory for a copy) |
| other work stalls after the save | a burst of buffered writes | spread the writes, other disk; write-back settings with the owner's approval |
| overhead small per save, large in total | saved too often | interval near sqrt(2 x save time x mean time between failures) |

**Proof.** Stall per checkpoint and total overhead fall. Guard: a restore from the new checkpoint continues with the same loss.

**More.** `perfctl skill storage-and-dataloader`.

<a id="slows-down-over-time"></a>
## Fast at first, slower after minutes or hours

**Often described as.** gets slower over time, step time increases, performance degrades after hours, slows down after a while, throughput drops during the run.

**Measure first.** Log step time, GPU clock, temperature, power, GPU memory, host memory and data wait on one time axis. See which one moves first.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| clock falls, temperature or power at its limit | throttling | go to slow-or-sick-gpu |
| memory grows with it | leak or fragmentation | go to out-of-memory |
| data wait grows | cache used up, slower shard, throttled cloud disk | go to slow-storage |
| sizes grow | longer inputs, history or logs handled each step | bound them or process only what is new |

**Proof.** Step time stays flat over a run as long as the one that failed.

**More.** `perfctl skill gpu-runtime-config gpu-memory-management`.

<a id="lost-training-time"></a>
## Much of the paid time trains nothing

**Often described as.** goodput low, job restarts often, training job keeps failing, lost work after failures, cluster failures, preempted spot instances, time to recover.

**Measure first.** Split wall time of the whole job into useful steps, repeated steps, start-up, checkpoint stalls, waiting in the queue and down time.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| start-up large | image pull, compile, data index, weights load | cache them; go to slow-start |
| repeated steps large | checkpoints too far apart | go to checkpoint-stalls |
| same machine fails again | bad hardware | exclude it, hand the evidence to its owner |
| samples repeat or teach nothing | data quality | remove duplicates and bad samples before training |
| down time large | restart by hand | automatic restart from the last checkpoint |

**Proof.** Share of wall time in useful steps rises, measured with one failure caused on purpose in a test job.

**More.** `perfctl skill incident-triage storage-and-dataloader`.

<a id="rl-post-training"></a>
## Reinforcement learning or rollout-based training is slow

**Often described as.** grpo slow, rlhf slow, ppo rollouts slow, rollout generation dominates, reward function slow, weight sync slow.

**Measure first.** Time every phase of one iteration: rollout, reward, train, weight sync, and GPU idle time in each.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| rollout dominates, GPUs busy | serving speed | go to low-serving-throughput |
| rollout ends with idle GPUs | waiting for the longest sample | length cap from measured lengths, refill, asynchronous rollouts |
| reward dominates | CPU work or outside calls | run in parallel and as samples finish |
| sync dominates | weights sent through files | send GPU to GPU |

**Proof.** Time to a fixed reward falls, not only tokens per second. Guard: reward curve over several seeds.

**More.** `perfctl skill rl-post-training`.

<a id="wrong-after-speedup"></a>
## Faster, but the answers or the loss changed

**Often described as.** loss nan, loss is nan after change, outputs differ after optimization, accuracy dropped after quantization, wrong results after compile, model gives different answers.

**Measure first.** Put the change back and confirm the old answer returns. Then compare old and new on the same fixed input, layer by layer, until the first difference beyond the tolerance.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| difference is rounding size and the task score holds | expected effect of precision | set the tolerance with the user and keep it |
| first difference in one operation | that kernel or that precision | keep this operation in the old form |
| NaN or infinity appears | overflow, bad batch or uninitialized memory | loss scaling or BF16, check the batch, run the sanitizer |
| different every run | race or missing seed | fix the seed, then look for a race |

**Proof.** The output check passes on fixed inputs of several shapes and the task score holds. A faster wrong answer is a reject.

**More.** `perfctl skill numerical-correctness`.

<a id="slow-first-token"></a>
## First token or first response comes late

**Often described as.** ttft high, time to first token, first token slow, slow response start, long prompts slow, prefill slow.

**Measure first.** Send one request alone, then the real load. Split first-token time into queue, prefill and the rest (the engine's queue-time and prefill-time metrics).

| Result | Points to | Kind of fix |
| --- | --- | --- |
| queue dominates | more arriving than served | go to tail-latency |
| prefill dominates, prompts share a start | work repeated | prefix caching; stable text first in the prompt |
| prefill dominates, prompts differ | prompt length | shorter prompts, faster attention, more compute per request |
| other requests' long prompts block | interference | chunked prefill, then separate prefill and decode |
| slow when alone, little GPU time | tokenizer, network or start-up | time the client and server sides separately |
| the user sees nothing until the end | answer sent whole | stream it |

**Proof.** Time to first token (p50 and p95) falls at the same arrival rate. Guard: time per output token and answers unchanged.

**More.** `perfctl skill inference-serving-tuning kv-cache-engineering`.

<a id="slow-token-rate"></a>
## Tokens come out slowly

**Often described as.** tpot high, tokens per second low for one user, slow generation, inter-token latency, llm slow, decode slow, chatbot answers slowly, vllm slow, serve this model faster.

**Measure first.** Measure time per output token for one request alone and under load. Compare with the ceiling: memory bandwidth / bytes of weights read per token.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| alone and near the ceiling | memory bandwidth | fewer bytes: quantized weights; or speculative decoding |
| alone and far from the ceiling | launch gaps, kernels not made for one token at a time, sampling on the CPU | engine's compiled or graph mode, fused decode attention; go to many-small-operations |
| slow only under load, stutters with new prompts | prefill interrupts decode | chunked prefill limits |
| slow only under load, smooth | batch too large for the target | limit concurrent sequences |
| preemptions counted | cache too small | go to kv-cache-full |

**Proof.** Time per output token falls at the same load. Guard: same answers on fixed prompts, or the agreed quality floor.

**More.** `perfctl skill inference-serving-tuning speculative-decoding quantization-under-accuracy-floor`.

<a id="low-serving-throughput"></a>
## Too few requests per GPU, or too high a cost per request

**Often described as.** serving cost too high, cost per token, inference too expensive, low throughput serving, reduce gpu bill inference, requests per second low, gpu underused while serving.

**Measure first.** Raise the arrival rate step by step with realistic prompts and find the highest rate that still meets the latency target. Read batch size, waiting requests, cache use and GPU activity there.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| GPU not busy, no queue | too little traffic for this hardware | fewer or smaller GPUs, or share the GPU |
| queue, small batches | limits set too low or cache full | raise batch and sequence limits; go to kv-cache-full |
| GPU busy, requests repeat work | no reuse | prefix caching, response reuse, shorter prompts |
| GPU busy with unique work | real compute limit | quantize, smaller model for easy requests, cheaper hardware |

**Proof.** Requests per GPU that meet the target rise, cost per million tokens falls. Guard: latency target and quality floor.

**More.** `perfctl skill inference-serving-tuning kv-cache-engineering`.

<a id="tail-latency"></a>
## Most requests are fine, some are very slow

**Often described as.** p99 latency spikes, tail latency, latency spikes at peak, timeouts under load, requests queue up, overload, slow under load.

**Measure first.** Halve the arrival rate. If the tail collapses it is queueing; if not, look at what the slow requests have in common (length, replica, time of day).

| Result | Points to | Kind of fix |
| --- | --- | --- |
| queueing at the peak | no spare capacity or no limit | admission control, priorities, scale before the peak |
| slow ones are long | mixed sizes in one queue | separate queues or limits by length |
| slow ones sit on one replica | uneven routing | route by load and by cached prefix |
| slow ones follow a new replica | cold start | go to slow-start |
| regular pauses without load | host interruptions, garbage collection, clocks | go to host-interference |

**Proof.** p95 and p99 fall at the same arrival pattern. Guard: p50, throughput, share of refused requests.

**More.** `perfctl skill inference-serving-tuning`.

<a id="kv-cache-full"></a>
## Key-value cache runs out while serving

**Often described as.** preemptions, kv cache full, sequence preempted not enough kv cache space, vllm preemption warning, long context serving memory, swapping sequences.

**Measure first.** Read cache use, preemptions and running requests during the load. Compute cache bytes per token x tokens per request x requests and compare with what is free.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| need is just above what is free | settings | lower the context cap to real lengths, fewer sequences, larger memory share if the machine has headroom |
| need is far above | capacity | quantized weights or cache, offload, more GPUs |
| few requests hold most of it | very long contexts | limit or route them apart |

**Proof.** Preemptions reach zero and time per token falls at the same load. Guard: peak memory headroom, answers unchanged.

**More.** `perfctl skill kv-cache-engineering gpu-memory-management`.

<a id="low-cache-reuse"></a>
## Repeated prompts are computed again

**Often described as.** prefix cache hit rate low, cache hit rate, same system prompt recomputed, multi-turn chat slow, conversation gets slower every turn.

**Measure first.** Measure what share of prompt tokens repeats in the real traffic (the best possible hit rate), then the engine's hit rate.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| possible rate is low | nothing to reuse | stop here |
| possible high, measured low on one replica | start of the prompt changes, or cache evicted | stable text first; more cache |
| low only with several replicas | requests spread | route by prefix or session |

**Proof.** Hit rate and first-token time improve on recorded traffic. Guard: load stays even over replicas.

**More.** `perfctl skill kv-cache-engineering agent-and-retrieval-workloads`.

<a id="split-prefill-decode"></a>
## Prefill and decode disturb each other, or their split is slow

**Often described as.** disaggregated prefill decode, kv transfer slow, prefill decode interference, nixl, dynamo, separate prefill and decode pools.

**Measure first.** First prove the need: time per token with and without long prompts arriving. In a split system time prefill, cache transfer, decode and the queue before each.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| no interference measured | split not needed | chunked prefill or nothing |
| transfer dominates | slow path between the pools | go to weak-multi-node-scaling for the path |
| one pool idle, one queued | wrong sizes | resize by measured work per pool |
| short prompts suffer | transfer costs more than it saves | prefill short prompts where they decode |

**Proof.** Requests per GPU that meet both latency targets rise against the unsplit system with the same number of GPUs.

**More.** `perfctl skill inference-serving-tuning nccl-and-collectives`.

<a id="decoding-feature-slow"></a>
## Speculative decoding, JSON output or adapters make serving slower

**Often described as.** speculative decoding slower, json mode slow, structured output slow, constrained decoding, lora adapters slow, many adapters.

**Measure first.** Run the same load with the feature off, on, and on with varied input (new schema, other adapter). Two differences name the cost: per token, and per new item.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| speculation on, few drafts accepted or large batches | drafts wasted | other draft method, shorter drafts, off at high load |
| cost per new schema or adapter | compile or load on first use | keep them loaded, reuse the same text, more slots |
| cost per token with constraints | mask work on the CPU | another backend, more CPU for the server |
| cost per token with adapters | adapter arithmetic | merge an adapter that takes most traffic |

**Proof.** The gap to the feature-off run shrinks. Guard: valid outputs stay at 100%, quality per adapter.

**More.** `perfctl skill speculative-decoding structured-output-performance lora-serving`.

<a id="agents-and-retrieval"></a>
## An agent, chat chain or retrieval pipeline is slow

**Often described as.** rag slow, agent slow, retrieval slow, vector search slow, tool calls slow, chain of llm calls, embedding search latency.

**Measure first.** Trace one finished task with a span per step (search, rerank, model calls, tools, waiting). Rank the steps on the longest path only.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| independent steps run one after another | ordering | run them together |
| many model turns | application design | fewer turns, shorter history |
| model time dominates | serving | go to slow-first-token or slow-token-rate |
| search dominates | index setting or index larger than memory | tune with a recall target; keep it in memory |

**Proof.** Time per finished task falls. Guard: task success and recall.

**More.** `perfctl skill agent-and-retrieval-workloads`.

<a id="slow-start"></a>
## Slow start: containers, model loading, warm-up

**Often described as.** cold start, model loading slow, container startup slow, image pull slow, server takes minutes to start, autoscaling too slow, slow startup.

**Measure first.** Write a time line from request to first useful answer: scheduling, image pull, process start, weights from storage, to GPU, compile or warm-up.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| image pull | large image | smaller image, pull ahead of time |
| weights read below the disk's speed | format or one reader | safetensors, parallel read, local copy |
| weights read at the disk's speed | storage | go to slow-storage |
| compile or warm-up | done again at every start | keep the cache, warm the sizes used before traffic, or restore a saved process |

**Proof.** Time from start to first correct answer falls, with file caches in the same state before and after.

**More.** `perfctl skill gpu-runtime-config storage-and-dataloader`.

<a id="fixed-output-serving"></a>
## Serving classifiers, detectors, embeddings or speech is slow

**Often described as.** triton inference server, torchserve, onnx runtime slow, image classifier latency, embedding model throughput, object detection slow, speech model latency, classic model serving.

**Measure first.** Time preprocessing, queue, model and postprocessing for one request. Then sweep batch size and instance count against the latency target.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| pre- or postprocessing dominates | CPU work | batch it or move it to the GPU |
| model dominates at batch 1 | no batching | dynamic batching with a small wait limit |
| GPU idle between requests | one instance | more instances or streams |
| runtime falls back to CPU for some operations | unsupported operations | replace them or another runtime |

**Proof.** Requests per second at the latency target rise. Guard: accuracy on a labelled set.

**More.** `perfctl skill model-types`.

<a id="recommender"></a>
## Recommender or ranking model with large embedding tables

**Often described as.** recommender slow, recommendation model, embedding table lookup slow, ranking latency, embedding tables too large.

**Measure first.** Split time into feature fetch, embedding lookup, dense layers and transfer. Compute table size against memory and the share of lookups that hit the most used rows.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| feature fetch dominates | store or network | batch the reads, cache |
| lookup dominates | random memory reads | keep hot rows in fast memory, shard by load |
| dense layers dominate | compute | go to slow-model-step |

**Proof.** p99 ranking latency or step time falls. Guard: AUC or NDCG on a held-out set.

**More.** `perfctl skill model-types`.

<a id="image-video-generation"></a>
## Image, video or audio generation is slow

**Often described as.** stable diffusion slow, diffusion slow, image generation slow, video generation slow, text to image latency.

**Measure first.** Time text encoding, each denoising step x steps, and decoding of the result. Read peak memory of each part.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| denoising dominates | steps x time per step | faster attention, compile, lower precision; fewer steps only with a quality check |
| parts move between CPU and GPU | offloading | keep them on the GPU if they fit; quantize one part |
| decoder dominates or runs out of memory | large outputs | tile or slice it |

**Proof.** Seconds per image fall at fixed prompts and seeds. Guard: quality score or side-by-side check agreed with the user.

**More.** `perfctl skill model-types`.

<a id="cpu-only-inference"></a>
## Model runs on a CPU

**Often described as.** cpu inference slow, llama.cpp slow, no gpu inference, run llm on cpu, inference on cpu server.

**Measure first.** Measure prompt speed and generation speed apart, and memory bandwidth on the same cores. Generation cannot beat bandwidth / bytes read per token.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| generation near that ceiling | memory bandwidth | fewer bytes per token, or batch |
| far below it, cores busy | threads or build | sweep threads, use a build for this CPU |
| two sockets | memory on the far side | bind threads and memory to one socket |
| throttled by a quota | container limit | threads equal to the quota |

**Proof.** Tokens per second rise. Guard: accuracy floor, no swapping.

**More.** `perfctl skill cpu-inference host-numa-tuning`.

<a id="quality-floor-shrink"></a>
## Making the model smaller or cheaper without losing quality

**Often described as.** quantize the model, quantization, int8, fp8, distillation, pruning, smaller model same quality.

**Measure first.** Fix the quality test and its floor first. Measure size, speed and quality of the current model, and what limits speed: bytes read or compute.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| limited by bytes read or memory size | weights | weight-only 8-bit, then 4-bit |
| limited by compute | math | 8-bit weights and activations with native kernels |
| quality falls below the floor | some layers are sensitive | keep those in higher precision, better calibration data |
| many weights matter little | redundancy | prune to a pattern this GPU speeds up, or distill; both need training |
| easy inputs cost as much as hard ones | same depth for all | early exit or skipped layers, if the model was trained for it |
| smaller but not faster | engine converts back | a format this GPU and engine run natively |

**Proof.** Speed or memory improves and quality stays above the floor on the user's own task.

**More.** `perfctl skill quantization-under-accuracy-floor numerical-correctness`.

<a id="edge-device"></a>
## Model on a phone, Jetson or other small device

**Often described as.** jetson, android, mobile inference, on-device model slow, edge device, tflite, raspberry pi.

**Measure first.** Measure on the device, long enough to get warm: latency p50 and p99, temperature, power mode, and which operations run off the accelerator.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| operations fall back to the CPU | not supported by the accelerator | replace them or another runtime |
| fast, then slow | heat | less work per inference |
| 32-bit layers dominate | precision | FP16, then calibrated INT8 |

**Proof.** Sustained latency or energy per inference falls. Guard: accuracy on the device's own outputs, temperature limit.

**More.** `perfctl skill edge-deployment`.

<a id="slow-kernel"></a>
## One GPU kernel takes most of the time

**Often described as.** cuda kernel slow, kernel optimization, custom kernel slow, triton kernel slow, low occupancy, warp stalls, matmul below peak, memory bound kernel.

**Measure first.** Confirm its share of the whole run first (under 5%: stop). Then compare its FLOPS and memory bandwidth with the GPU's peaks (Nsight Compute).

| Result | Points to | Kind of fix |
| --- | --- | --- |
| both low | underused: too little parallel work, launch or tail effects | more blocks, better split, fewer launches |
| both low, waiting on loads or on earlier results | latency | more work in flight, asynchronous copies, break dependency chains, fewer registers per thread |
| bandwidth near peak | memory | neighbouring threads read neighbouring addresses, reuse data on chip, fuse, smaller types |
| threads of a group take different branches | divergence | go to uneven-work-inside-gpu |
| FLOPS near peak | compute | Tensor Cores, lower precision; at 90% of the ceiling stop |
| a library does the same work faster | own code not needed | use the library |

**Proof.** Kernel time falls and the whole run falls by its share. Guard: result against a reference at several shapes, sanitizer clean.

**More.** `perfctl skill roofline-and-warp-stalls cuda-kernel-optimization`.

<a id="host-device-copies"></a>
## Copies between CPU and GPU cost too much

**Often described as.** memcpy slow, host to device transfer slow, cpu gpu copy, pcie bottleneck, data transfer dominates, copy time high.

**Measure first.** Add up copy time and bytes per step and compute GB/s. Compare with the link's measured speed.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| speed far below the link | ordinary pageable memory, or link running narrow | pinned memory; check link width under load |
| speed near the link | too many bytes | keep data on the GPU, send smaller types |
| GPU idle during copies | copy and compute take turns | overlap them with a second stream and events |
| same data copied again | no reuse | copy once |

**Proof.** Copy time and GPU idle time fall. Guard: same results; no buffer reused before its copy has finished.

**More.** `perfctl skill pytorch-hygiene-checklist host-numa-tuning`.

<a id="wrong-custom-kernel"></a>
## A custom kernel crashes or gives wrong results

**Often described as.** kernel gives wrong output, cuda error illegal address, race condition in kernel, kernel crashes, segfault in cuda code.

**Measure first.** Run it under Compute Sanitizer (memcheck, then racecheck) on the smallest input that fails, and compare with a simple reference version.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| out-of-bounds access | indexing at edges | fix it and test an odd-sized input |
| race | two writers | one owner per write, or a barrier |
| only some shapes fail | fixed sizes in the code | test smallest, largest and irregular shapes |

**Proof.** Sanitizer is clean and results match at three shapes. Only then measure speed.

**More.** `perfctl skill cuda-kernel-optimization numerical-correctness`.

<a id="slow-or-sick-gpu"></a>
## The GPU itself runs slower than it should

**Often described as.** gpu throttling, thermal throttling, low clocks, power limit, ecc errors, xid error, gpu overheating, pcie link downgraded, same job slower on this machine.

**Measure first.** Under load, read clocks, temperature, power, throttle reasons, ECC and XID errors, and link speed and width. Compare with an identical healthy GPU or the vendor's figures.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| throttle reason is heat or power | cooling, power cap, laptop on battery | fix the cause; limits are the owner's decision |
| link narrow or slow under load | slot, cable, power saving | hand over to the machine's owner |
| errors counted | failing hardware | stop using it, hand over the evidence |
| all healthy | not the hardware | split the program's time instead |

**Proof.** Clocks hold under load and the same job matches the healthy machine. Never turn off error correction or raise limits to gain speed.

**More.** `perfctl skill gpu-runtime-config incident-triage`.

<a id="gpu-not-used"></a>
## The program does not use the GPU at all

**Often described as.** gpu utilization 0, cuda not available, running on cpu instead of gpu, torch.cuda.is_available false, driver mismatch, gpu not detected, falls back to cpu.

**Measure first.** Run `perfctl doctor`, then ask the framework in the same environment which device it sees, and check that memory and activity appear on the GPU during a run.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| driver works, framework sees nothing | CPU-only build or version mismatch | the matching build of the framework |
| works on the host, not in the container | device not passed in | container GPU runtime |
| framework sees it, model stays on the CPU | never moved, or some operations unsupported | move the model and the data; list operations that fall back |

**Proof.** GPU memory and activity appear during the run and the output matches.

**More.** `perfctl skill gpu-runtime-config system-inventory`.

<a id="host-interference"></a>
## The CPU side disturbs the job: jitter, far memory, too many threads

**Often described as.** numa, cpu pinning, jitter, step time varies, noisy neighbours, context switches, irq affinity, too many threads.

**Measure first.** Compare slow steps with fast ones: context switches, migrations, page faults, load against core count, and which socket the GPU, the threads and the memory are on.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| load above the core count | too many threads or processes | threads x processes at most the cores you may use |
| threads or memory on the far socket | placement | bind the process to the GPU's socket |
| page faults or swapping | memory | less memory use, never swap |
| slow after each idle moment | power saving | performance governor, driver kept loaded, with the owner's approval |
| another job is active | sharing | run apart, or measure when quiet |

**Proof.** Spread between steps falls and the median improves.

**More.** `perfctl skill host-numa-tuning`.

<a id="container-slower"></a>
## Slower inside a container or on Kubernetes than on the machine

**Often described as.** docker slower than host, slow in container, kubernetes pod slow, cpu throttled in container, cpu limit, shared memory too small, pod slower.

**Measure first.** Run the same command inside and outside, or with and without the limits. Read the CPU quota, throttling counters, memory limit, shared memory size and where files live.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| throttled by the quota | more threads than the quota | match threads to the quota, or raise it |
| killed or swapping | memory limit missing or too low | set request and limit from the measured peak |
| file access slow | layered file system or remote volume | a mounted local volume |
| network slow | virtual network | host network or direct device, with the owner's approval |
| different library or build in the image | not the container | use the same build |

**Proof.** The gap to the machine closes with the limits unchanged, unless the user agrees to change them.

**More.** `perfctl skill gpu-runtime-config cpu-inference`.

<a id="shared-gpu"></a>
## Several jobs or users share GPUs badly

**Often described as.** gpu sharing, mig, mps, many small models on one gpu, cluster gpus idle, low gpu utilization across the cluster, jobs wait in the queue, noisy neighbor on gpu, slurm scheduling.

**Measure first.** Per job: GPU memory, activity and hours held. Per cluster: queue time beside idle hours. Run two jobs alone and together to see how much each loses.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| each job uses a small part | whole GPUs given out | partition (MIG) for isolation, or share (MPS) for trusted jobs |
| jobs slow each other | same resource wanted | pair different kinds of jobs, or partition |
| idle GPUs and a queue | placement or reserved but unused | pack by topology, release idle reservations |

**Proof.** Useful work per GPU hour rises. Guard: each job's own latency or step time.

**More.** `perfctl skill gpu-runtime-config`.

<a id="slow-storage"></a>
## Disk, network file system or object store is slow

**Often described as.** slow disk, storage bottleneck, nfs slow, s3 slow, object storage slow, io wait high, reading files slow, many small files, gpudirect storage.

**Measure first.** Compute the bytes per second the job needs. Measure what the storage gives with the same file sizes and access pattern, with cold and warm cache kept apart.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| storage gives more than needed | not the disk | go to gpu-waits-for-data |
| fast for large files, slow for these | many small or random reads | pack into larger files, read in order |
| one reader slow, many fast | latency per request | parallel reads, read ahead |
| one storage server busy, others idle | files on one server | stripe or spread the files |
| slow only while others work | shared storage | limits per job, or local copies |
| limit reached | throughput or a cloud quota | local copy or cache, compress, faster tier |

**Proof.** Read speed in the job rises above what it needs and waiting falls. Guard: same data read, cache state stated.

**More.** `perfctl skill storage-and-dataloader`.

<a id="everything-idle-but-slow"></a>
## CPU, GPU and disk are all idle, yet it is slow

**Often described as.** nothing is busy but slow, low cpu and low gpu, waiting on something, rpc slow, slow requests idle server, lock contention, high latency low load.

**Measure first.** Take a few stack samples of the slow process, or time each wait. Find what it waits for: a lock, a timer, another service, the network, or one task at a time.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| waits have a round, repeated length | a timer or timeout | find the setting that owns it |
| waits on another service | round trips | fewer trips, or together; measure that service |
| waits on a lock or a full queue | one at a time | shorter critical section, more workers |
| waits in the network layer | protocol or connection settings | reuse connections; test the same call locally |

**Proof.** The named wait disappears and latency falls by about its length.

**More.** `perfctl skill symptom-tables`.

<a id="ordinary-program"></a>
## A CPU program, script or service is slow

**Often described as.** python script slow, program slow, batch job slow, cpu program, service slow, etl slow, slow build, preprocessing script takes hours.

**Measure first.** Time the phases. Then compare CPU time with wall time: near the wall time means computing, far below means waiting.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| waiting | see what it waits for | go to everything-idle-but-slow or slow-storage |
| computing on one core, work can be divided | one worker | several workers up to the cores you may use |
| computing in a library (matrices, compression, images) | more threads than the CPU limit, or a slow build | threads equal to the limit, a build for this CPU |
| computing in loops over large arrays, build already right | data leaves the cache before reuse | finish a block that fits in the cache before the next, lay data out in reading order |
| preparing or converting data takes a large part | taken for fixed input work | write it straight in the layout the main loop reads, in batches |
| computing, and the phases do not say where | unknown yet | run a profiler and take the largest part |

**Proof.** Wall time falls, the output is identical.

**More.** `perfctl skill top-down-profiling`.

<a id="hang-or-crash"></a>
## The job hangs or crashes

**Often described as.** training hangs, job stuck, deadlock, nccl timeout, collective timeout, crash, process killed, killed by oom killer, job dies.

**Measure first.** Do not restart yet. Save logs, stack samples of every rank, system messages and GPU errors. Find the first rank or process that went wrong.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| killed, no message from the program | host memory | read the limit and the peak; go to out-of-memory for the GPU side |
| ranks wait in different calls | they took different paths | make every rank run the same collectives |
| hangs at start-up, many ranks | connection set-up: versions differ, ports run out | same library versions everywhere, check limits and firewall |
| one rank silent | its data, its GPU or its link | go to slow-or-sick-gpu |
| GPU error in the system log | hardware or driver | hand over the evidence |

**Proof.** The same input that failed now finishes, twice.

**More.** `perfctl skill incident-triage safe-execution`.

<a id="slower-after-change"></a>
## It used to be faster

**Often described as.** performance regression, slower after upgrade, slower since last week, slower after driver update, slower than last release, benchmark got worse.

**Measure first.** Reproduce old and new side by side on the same machine with the same command. If the old one is slow too, the environment changed, not the code.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| old is fast, new is slow | a change between them | halve the list of changes until one is left |
| both are slow | machine, data or load | compare versions, clocks, data size and traffic with then |
| difference inside the noise | no regression | go to unstable-measurement |

**Proof.** The one change is named, and undoing it brings the old number back.

**More.** `perfctl skill ledger-and-reproducibility baseline-benchmarking`.

<a id="unstable-measurement"></a>
## Timings jump around or cannot be trusted

**Often described as.** benchmark noisy, results vary between runs, cannot reproduce speedup, measurement noise, timings inconsistent, first run slower.

**Measure first.** Run the unchanged program at least five times. Check warm-up, synchronization of GPU timing, other load, clocks, and file cache state.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| only the first run differs | warm-up or cache | leave it out, or measure it as its own number |
| steady drift | heat or another job | take turns between old and new |
| GPU timing impossibly short | asynchronous calls | synchronize before reading the clock |
| still wide | short run | longer run, more trials |

**Proof.** Old against old shows no difference. Before that, no speedup counts.

**More.** `perfctl skill baseline-benchmarking`.

<a id="size-or-buy"></a>
## Which hardware, how many GPUs, what will it cost

**Often described as.** which gpu should i use, how many gpus do i need, capacity planning, hardware recommendation, estimate training cost, buy or rent gpus, cloud instance choice, cost estimate.

**Measure first.** Compute from the workload: memory needed, operations, bytes moved, and the latency or finish time wanted. Then run a short benchmark on the best candidate if there is access.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| memory decides | fit | smallest configuration that fits with headroom |
| bandwidth decides | token generation, large tables | compare memory bandwidth per unit of money |
| compute decides | training, long prompts | compare measured throughput per unit of money |
| current GPUs are not busy | software first | fix the use before buying |

**Proof.** The forecast is compared with a real run. Until then it is called an estimate.

**More.** `perfctl skill workload-memory-estimation`.

<a id="energy-use"></a>
## Too much power or energy for the work

**Often described as.** performance per watt, reduce energy, power consumption, energy per token, electricity cost.

**Measure first.** Measure energy per unit of work (average power x time / items), idle power included.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| much idle power | GPUs on without work | pack the work, release GPUs |
| always at the power limit | peak clocks cost much for little | sweep the power limit in a test machine, with the owner's approval |
| program inefficient | time | any speedup at equal power saves energy: fix the largest part first |

**Proof.** Energy per item falls. Guard: the latency or time limit the user set.

**More.** `perfctl skill gpu-runtime-config`.

<a id="tpu-and-other-accelerators"></a>
## TPU, AMD, Trainium, Gaudi or another accelerator

**Often described as.** tpu slow, jax slow, xla recompiling, amd gpu slow, rocm, trainium, gaudi, neuron.

**Measure first.** Use the vendor's own profiler and count compilations after warm-up. The general method is the same; only the tools and limits differ.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| compiles during steady running | new shapes | pad to a few fixed sizes |
| operations run on the host | not supported by the compiler | replace them |
| accelerator idle, host busy | input or read-back | go to gpu-waits-for-data |
| matrix units idle although busy | shapes or precision do not fit the unit | pad to the unit's size, 16-bit math |

**Proof.** Steady step time falls and compilations after warm-up are zero. Guard: accuracy on that device's own outputs.

**More.** `perfctl skill tpu-xla-performance cloud-fabrics-and-accelerators pallas-kernels`.

<a id="gpu-work-in-series"></a>
## Independent GPU work runs one after the other

**Often described as.** kernels do not overlap, cuda streams, gpu waits between stages, default stream, programmatic dependent launch, pipeline stages wait for each other.

**Measure first.** Look at the GPU timeline: which kernels, copies and transfers do not need each other's results but still run in turn? Add up the time that could overlap.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| everything sits in one stream | hidden order | separate streams, joined by events only where data is really needed |
| host waits between stages | blocking calls or allocations | events instead of a full wait; memory from a pool tied to the stream |
| one kernel's end and the next one's start could overlap | full wait between dependent kernels | let the next kernel start early, if the hardware supports it |
| one kernel already fills the GPU | nothing to overlap | go to slow-kernel |

**Proof.** GPU idle time falls and total time falls by about the overlap found. Guard: same results over many runs, because a missing event is a race.

**More.** `perfctl skill cuda-graphs-and-launch cuda-kernel-optimization`.

<a id="uneven-work-inside-gpu"></a>
## Work inside the GPU is uneven or changes at run time

**Often described as.** warp divergence, irregular workload on gpu, some blocks finish early, dynamic work on gpu, sparse or variable-length kernel, work queue on the gpu.

**Measure first.** Measure how many lanes of a warp are active and how long the longest and the typical block run (Nsight Compute, or a counter per block).

| Result | Points to | Kind of fix |
| --- | --- | --- |
| few active lanes | threads of one warp branch apart | compute without branches, sort or group similar work |
| a few blocks run much longer | fixed split of uneven work | shared queue that hands out small batches |
| GPU returns to the CPU to learn what is next | host decides | decide on the GPU: conditional graph, launch from the GPU, or one long-running kernel |
| the queue itself is busy | contention | take more items at a time |

**Proof.** Active lanes rise, the gap between longest and typical block shrinks, kernel time falls. Guard: same results for the most uneven input.

**More.** `perfctl skill cuda-kernel-optimization roofline-and-warp-stalls`.

<a id="data-in-wrong-memory"></a>
## Data sits in the wrong memory: offload, unified memory, superchips

**Often described as.** cpu offload slow, unified memory slow, page migration, grace hopper, grace blackwell, offloading to nvme, managed memory.

**Measure first.** List the largest tensors, how often each is used, where it lives, and the measured speed of the link to it. Count page migrations if memory is managed.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| often-used data is off the GPU | placement | keep it in GPU memory, move rarely used data out |
| GPU waits for each load | moved on demand | fetch the next layer or page ahead of time |
| pages move back and forth | both sides touch them | set a preferred place, or separate copies |
| everything would fit on the GPU | offload not needed | turn it off |

**Proof.** Waiting for transfers falls at the same peak GPU memory. Guard: host memory headroom, same results.

**More.** `perfctl skill gpu-memory-management kv-cache-engineering`.

<a id="served-model-over-gpus"></a>
## One served model spread over several GPUs is slow

**Often described as.** tensor parallel inference slow, mixture of experts inference slow, moe serving, expert imbalance, multi-gpu inference, multi-node inference, sharded model latency.

**Measure first.** At the same load, time compute, communication and waiting per GPU for one prefill and one decode step. For expert models, count tokens per expert as well.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| communication dominates decode | split too fine for small steps | fewer GPUs per replica, more replicas |
| fits on fewer GPUs with smaller weights | split not needed | quantize, then fewer GPUs per replica |
| some experts get most tokens | routing | copy or move hot experts, limit capacity |
| one link is full, others idle | placement | put parts that talk most on the fastest link |
| only very long prompts are slow | one prompt too long for one GPU | split along the sequence |

**Proof.** Requests per GPU at the latency target rise. Guard: same answers; no expert limit may drop tokens unnoticed.

**More.** `perfctl skill distributed-parallelism inference-serving-tuning`.

<a id="unneeded-model-work"></a>
## The model does work nobody needs

**Often described as.** prompts too long, reduce tokens, duplicate requests, answers too long, use a smaller model for easy questions, model cascade, html or markdown in prompts.

**Measure first.** Take a sample of real requests. Count input and output tokens by kind: instructions, history, documents, markup, repeated questions, cancelled or failed requests.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| much markup, stale history or unused documents | input not needed | clean and shorten the prompt |
| same question again, or sent twice | repeats | answer once and share it, cancel the older one |
| long answers nobody reads | no limit | length limit, time-out, ask for short answers |
| easy questions use the large model | one model for all | small model first, large one when needed |
| work goes on after the user left or an error | no early stop | cancel at once |

**Proof.** Tokens per finished task and cost fall. Guard: quality on the user's own task, share of cut answers.

**More.** `perfctl skill inference-serving-tuning agent-and-retrieval-workloads`.

<a id="load-changes"></a>
## Settings are good at one load and bad at another

**Often described as.** traffic changes during the day, dynamic batching settings, adaptive batching, autoscaling policy, congestion aware scheduling, prefill decode ratio changes.

**Measure first.** Replay two or three real load levels and find the best setting for each. Compare the best single setting with the best setting per level.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| one setting is nearly best everywhere | no adaptation needed | keep it fixed |
| best batch or chunk size moves with the load | fixed limits | let the engine adapt them, inside tested bounds |
| pools or replicas idle and queue in turn | fixed sizes | scale on queue length and target misses, not on GPU use alone |
| best precision or layout moves | resource pressure | switch between a few tested configurations |

**Proof.** Requests that meet the target rise over the whole replay. Guard: no swinging between settings, quality floor at every setting.

**More.** `perfctl skill inference-serving-tuning`.

<a id="serving-failures"></a>
## Serving slows down or breaks when one part fails

**Often described as.** replica crashed latency spike, error spike, retry storm, fault tolerance inference, node failure during serving, requests lost.

**Measure first.** In a test system, stop one replica under normal load. Record errors, retries, latency and the time until it is normal again.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| load rises after the failure | retries without limit | limited retries with growing pauses |
| the others overload | no spare capacity | refuse early by priority, warm spare |
| requests wait for the dead part | late detection | shorter health checks and time-outs |
| long answers start again | state lost | keep the cache in a shared pool if the loss costs more than the pool |

**Proof.** Time to normal and lost requests fall in the same test. Never cause a failure in production without the owner's yes.

**More.** `perfctl skill inference-serving-tuning incident-triage`.

<a id="best-setting-unknown"></a>
## The best value of a setting is not known

**Often described as.** autotuning, hyperparameter sweep for speed, which batch size, tile size, tune parameters, find the best configuration.

**Measure first.** Check first that the setting acts on the largest part of the time. Then try a few values far apart, with the same input and the same answer check.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| no value makes a difference | the wrong setting | split the time again |
| a clear best value inside the range | found | one finer step around it, then stop |
| best value at the edge | range too small | extend it, inside the memory limit |
| best value changes with input size or GPU | no single answer | one value per size class, stored with the hardware it was found on |
| many settings act together | too many combinations | change those with the largest effect first |

**Proof.** The chosen value wins again in a fresh before and after comparison, not only in the sweep.

**More.** `perfctl skill autotuning-cache`.

<a id="early-warning"></a>
## Nobody notices when performance drops

**Often described as.** monitoring gpu performance, alerts, prometheus grafana dcgm, performance dashboard, continuous benchmarking, ci performance tests.

**Measure first.** Write down the few numbers that would have shown the last problem in time: result per second, tail latency, GPU activity, memory, clocks, errors, waiting.

| Result | Points to | Kind of fix |
| --- | --- | --- |
| change made by the team | no test before release | a small fixed benchmark for each change, compared with the stored baseline |
| change from traffic or data | no live view | record load beside latency |
| hardware fault | error counters not read | alert on every uncorrectable memory or link error |
| many false alarms | limits copied from elsewhere | limits from the service's own normal range |

**Proof.** A slowdown caused on purpose in a test system raises the alert; a normal day does not.

**More.** `perfctl skill ledger-and-reproducibility baseline-benchmarking`.

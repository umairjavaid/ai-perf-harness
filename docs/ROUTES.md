# Which problem leads to which agent and skill

Written by `perfctl routes --markdown > docs/ROUTES.md` from `spec/roster.json` and `spec/scenarios.json`. Do not edit it by hand.

On `/perf`, perfctl names the agent as the next step (`scripts/aiperf/specialist.py`, D-032). A route is a way to be called. It does not show that the call helps: that is not measured yet.

`/perf` can lead to 30 of 39 agents and to 40 of 45 skills. The others belong to a step that perfctl does itself on `/perf`, or to another command.

## Agents

| Agent | Called on `/perf` for these guides | Other step that calls it |
| --- | --- | --- |
| `intake` | no | a goal that has no number yet, on the team routes |
| `explainer-report` | no | the summary for the user, `/perf-report` |
| `chief-performance-engineer` | no | the role the main session takes |
| `context-inventory` | no | the description of the workload, on the team routes |
| `baseline-benchmark` | unstable-measurement |  |
| `profiling-triage` | see the step | a third of the time or more has no name |
| `diagnosis` | see the step | a change gained nothing, although the agent of that field was asked |
| `optimization-planner` | no | the contract for one change, on the team routes |
| `verification` | no | judging a change, on the team routes |
| `recorder` | no | the ledger, on the full team route |
| `capacity-planning` | size-or-buy |  |
| `power-thermal-energy` | slows-down-over-time, slow-or-sick-gpu, energy-use |  |
| `os-host-tuning` | host-interference |  |
| `gpu-driver-runtime` | gpu-not-used, shared-gpu |  |
| `container-cluster` | slow-start, container-slower |  |
| `collectives-network` | weak-multi-node-scaling |  |
| `data-pipeline` | gpu-waits-for-data, checkpoint-stalls, slow-storage |  |
| `kernel-analyst` | slow-kernel |  |
| `kernel-optimizer` | host-device-copies, gpu-work-in-series, uneven-work-inside-gpu |  |
| `kernel-author` | wrong-custom-kernel |  |
| `pytorch-hygiene` | slow-model-step, many-small-operations |  |
| `compiler` | compile-not-helping, tpu-and-other-accelerators |  |
| `memory-manager` | out-of-memory, data-in-wrong-memory |  |
| `distributed-training` | weak-multi-gpu-scaling, straggler, large-model-layout, lost-training-time, rl-post-training |  |
| `deployment` | no | a model that nothing serves yet, `/perf-deploy` |
| `quantization` | quality-floor-shrink, edge-device |  |
| `engine-tuning` | slow-first-token, slow-token-rate, low-serving-throughput, kv-cache-full, low-cache-reuse, decoding-feature-slow, agents-and-retrieval, cpu-only-inference, unneeded-model-work |  |
| `scale-out-inference` | split-prefill-decode, served-model-over-gpus |  |
| `serving-operations` | tail-latency, load-changes, serving-failures |  |
| `classic-model-serving` | fixed-output-serving |  |
| `recommender-systems` | recommender |  |
| `generative-media` | image-video-generation |  |
| `guardrails-governance` | no | a change to a live system, `/perf-approve` |
| `correctness-numerics` | wrong-after-speedup |  |
| `code-intelligence` | everything-idle-but-slow, ordinary-program |  |
| `regression-sentinel` | slower-after-change, early-warning |  |
| `incident-troubleshooter` | hang-or-crash |  |
| `autotuning-loop` | best-setting-unknown |  |
| `research-scout` | see the step | the changes that `diagnosis` named gained nothing either |

## Skills

| Skill | Guides that name it | Loaded with these agents |
| --- | --- | --- |
| `agent-and-retrieval-workloads` | low-cache-reuse, agents-and-retrieval, unneeded-model-work | serving-operations |
| `amdahl-prioritization` |  | chief-performance-engineer, profiling-triage, optimization-planner |
| `autotuning-cache` | best-setting-unknown | serving-operations, autotuning-loop |
| `baseline-benchmarking` | slower-after-change, unstable-measurement, early-warning | baseline-benchmark, regression-sentinel |
| `cloud-fabrics-and-accelerators` | weak-multi-node-scaling, tpu-and-other-accelerators | collectives-network, compiler |
| `cpu-inference` | cpu-only-inference, container-slower | os-host-tuning |
| `cuda-graphs-and-launch` | many-small-operations, gpu-work-in-series | kernel-optimizer |
| `cuda-kernel-optimization` | slow-kernel, wrong-custom-kernel, gpu-work-in-series, uneven-work-inside-gpu | kernel-optimizer, kernel-author |
| `distributed-parallelism` | weak-multi-gpu-scaling, straggler, large-model-layout, served-model-over-gpus | collectives-network, distributed-training, scale-out-inference, recommender-systems |
| `edge-deployment` | edge-device | power-thermal-energy, deployment, quantization |
| `experiment-contract` |  | chief-performance-engineer, optimization-planner, verification, autotuning-loop |
| `explain-results` |  | explainer-report |
| `gpu-memory-management` | out-of-memory, slows-down-over-time, kv-cache-full, data-in-wrong-memory | memory-manager |
| `gpu-runtime-config` | slows-down-over-time, slow-start, slow-or-sick-gpu, gpu-not-used, container-slower, shared-gpu, energy-use | power-thermal-energy, gpu-driver-runtime, container-cluster |
| `host-numa-tuning` | cpu-only-inference, host-device-copies, host-interference | os-host-tuning |
| `incident-triage` | lost-training-time, slow-or-sick-gpu, hang-or-crash, serving-failures | distributed-training, incident-troubleshooter |
| `inference-serving-tuning` | slow-first-token, slow-token-rate, low-serving-throughput, tail-latency, split-prefill-decode, served-model-over-gpus, unneeded-model-work, load-changes, serving-failures | capacity-planning, deployment, engine-tuning, scale-out-inference, serving-operations, classic-model-serving |
| `kv-cache-engineering` | slow-first-token, low-serving-throughput, kv-cache-full, low-cache-reuse, data-in-wrong-memory | engine-tuning, scale-out-inference |
| `ledger-and-reproducibility` | slower-after-change, early-warning | recorder |
| `lora-serving` | decoding-feature-slow | engine-tuning |
| `model-types` | fixed-output-serving, recommender, image-video-generation | context-inventory, classic-model-serving, recommender-systems, generative-media |
| `multinode-measurement` | weak-multi-node-scaling, straggler | context-inventory, collectives-network, distributed-training, scale-out-inference, incident-troubleshooter |
| `nccl-and-collectives` | weak-multi-gpu-scaling, weak-multi-node-scaling, split-prefill-decode | collectives-network, scale-out-inference |
| `numerical-correctness` | slow-model-step, wrong-after-speedup, quality-floor-shrink, wrong-custom-kernel | kernel-optimizer, kernel-author, quantization, engine-tuning, classic-model-serving, correctness-numerics |
| `pallas-kernels` | tpu-and-other-accelerators | kernel-optimizer |
| `perf-method-loop` |  | chief-performance-engineer, optimization-planner |
| `pytorch-hygiene-checklist` | slow-model-step, many-small-operations, host-device-copies | pytorch-hygiene |
| `quantization-under-accuracy-floor` | slow-token-rate, quality-floor-shrink | quantization, classic-model-serving, generative-media |
| `regime-diagnosis` |  | diagnosis |
| `rl-post-training` | rl-post-training | distributed-training |
| `roofline-and-warp-stalls` | slow-kernel, uneven-work-inside-gpu | diagnosis, kernel-analyst, kernel-optimizer, kernel-author |
| `safe-execution` | hang-or-crash | chief-performance-engineer, context-inventory, baseline-benchmark, optimization-planner, verification, guardrails-governance |
| `slo-elicitation` |  | intake |
| `speculative-decoding` | slow-token-rate, decoding-feature-slow | engine-tuning |
| `stop-and-anti-loop` |  | chief-performance-engineer, guardrails-governance |
| `storage-and-dataloader` | gpu-waits-for-data, checkpoint-stalls, lost-training-time, slow-start, slow-storage | data-pipeline, distributed-training, recommender-systems |
| `structured-output-performance` | decoding-feature-slow | engine-tuning |
| `symptom-tables` | everything-idle-but-slow | diagnosis, research-scout |
| `system-inventory` | gpu-not-used | context-inventory, research-scout |
| `team-handoff` |  | explainer-report, guardrails-governance, incident-troubleshooter |
| `top-down-profiling` | ordinary-program | profiling-triage |
| `torch-compile-debugging` | slow-model-step, compile-not-helping | compiler, generative-media, code-intelligence |
| `tpu-xla-performance` | tpu-and-other-accelerators | profiling-triage, diagnosis, compiler, memory-manager, distributed-training |
| `verification-verdict` |  | verification |
| `workload-memory-estimation` | out-of-memory, large-model-layout, size-or-buy | intake, capacity-planning, memory-manager, deployment, quantization, recommender-systems, generative-media |

---
name: cpu-inference
description: Running language models and other inference on CPUs only - the memory-bandwidth ceiling for tokens per second, thread and NUMA placement, instruction sets, quantization formats, and vLLM or llama.cpp settings. Use when there is no GPU or the CPU is the chosen target.
---

# Inference on CPUs

Outside the book. Not yet validated on a server CPU by this project.

## Know the ceiling first

Generating a token reads the active weights once, so decode is bound by memory bandwidth:

`tokens/s per sequence <= measured memory bandwidth / bytes read per token`

Measure the bandwidth on the machine (STREAM or `likwid-bench`, on the same cores), do not take it from a data sheet. Example: 12 GB/s and 2 GB read per token give at most 6 tokens/s. If you are near it, threads will not help: read fewer bytes (smaller model, lower precision, fewer active experts) or batch, because sequences in one batch share the weight read. Prompt processing is compute-bound instead: it scales with cores and with matrix instructions (AMX, AVX-512 VNNI, or their Arm equivalents). Always measure prompt and generation speed separately.

## Order of work

1. **Which build runs?** A generic build without the CPU's instruction set can be several times slower. Compare `lscpu` flags with what the engine logs at start.
2. **Threads.** One per physical core as the start, then sweep. Decode often peaks below the core count and gets slower beyond it; prompt processing keeps scaling. llama.cpp has separate settings (`-t`, `-tb`); measure with `llama-bench -t 4,8,16 -p 512 -n 128`. In a container, check the CPU quota: more threads than the quota causes throttling.
3. **NUMA.** Weights on one socket read by threads on the other halve the useful bandwidth. Bind threads and memory to one node (`numactl --cpunodebind=0 --membind=0`), and use the second socket as a second replica or a tensor-parallel rank.
4. **Memory.** Huge pages and a good allocator (tcmalloc) help when the profile shows page faults or allocator time. Never let the model swap.
5. **Precision.** BF16 with AMX, INT8, or 4-bit formats, each under an accuracy floor (`quantization-under-accuracy-floor`).
6. **vLLM on CPU.** `VLLM_CPU_KVCACHE_SPACE` (GiB for the KV cache: weights plus this must fit one NUMA node) and `VLLM_CPU_OMP_THREADS_BIND` (cores per rank); leave one or two cores for the server process (`VLLM_CPU_NUM_OF_RESERVED_CPU` with automatic binding).

Profile with `perfctl profile --tool perf` or `py-spy`. A stalled memory bus looks like busy cores: check bandwidth or cycles per instruction before you call it compute-bound.

Guards: accuracy, p99 latency with other load on the host, peak RAM inside the safe budget. For cost questions compare cost per token with the smallest GPU that fits, not speed.

Sources: [vLLM CPU backend](https://docs.vllm.ai/en/v0.9.2/getting_started/installation/cpu.html), [Arm on threads and model size](https://learn.arm.com/learning-paths/cross-platform/llm-decode-roofline/threads-and-size/).

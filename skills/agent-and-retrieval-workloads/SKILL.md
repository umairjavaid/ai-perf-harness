---
name: agent-and-retrieval-workloads
description: Speeding up agents, multi-turn assistants and retrieval (RAG) pipelines - tracing a task across model calls, tools and search, prefix cache reuse across turns, session routing, vector index recall against latency, embedding and reranking. Use when one user task makes several model, tool or database calls.
---

# Agent and retrieval workloads

Outside the book. Not yet validated on a real deployment.

## Trace the task, not the request

The outcome is time (or cost) per **finished task**. Record a span per step: retrieval, rerank, prefill, decode, tool call, queueing, retries. Then rank by the critical path: steps that run in parallel only count when they are the longest. Two findings are common and need no GPU work: tools run one after the other although they are independent, and the agent takes more turns than the task needs. Fewer turns is an application change with a task-success guard.

## Agents: the prompt grows, the answer is short

One published trace set (vLLM's AgentX) has a median of 43 turns, 142K input tokens and 444 output tokens per request, with over 96% of the prompt served from the prefix cache. Your numbers will differ: measure input, output, turns and hit rate first.

| Symptom (measured) | Likely cause | Change to test |
| --- | --- | --- |
| TTFT grows with every turn | the prefix is recomputed | turn on prefix caching; route a session to the same replica |
| low hit rate although turns repeat | the start of the prompt changes: a timestamp, reordered tools, edited history | stable text first, append only, changing data last |
| hit rate drops under load | sessions evicted while a tool runs | more KV cache (quantization, host offload), session-aware routing, fewer active sessions |
| other users' token rate stalls when one long prompt arrives | a long prefill blocks decode | chunked prefill limits, or separate prefill and decode |
| slow only with tools or JSON | constrained decoding | `structured-output-performance` |

Benchmark with recorded multi-turn traces that keep the tool-call gaps. Independent single prompts hide every effect above.

## Retrieval

- **Vector search trades recall for latency**, so a faster search without a recall number means nothing. For HNSW, raise `ef` (at least k) for recall at the cost of time; `M` and `ef_construction` need a rebuild and more memory (roughly M x 8 to 10 bytes per vector on top of the vectors). Sweep `ef` with `perfctl sweep` and guard on recall@k against exact search.
- An index larger than RAM turns search into disk reads: check page faults and I/O before the algorithm.
- **Embedding and reranking** are fixed-output models: batch them, sort by length to cut padding (`model-types`, classic serving). Reranking cost grows linearly with candidates, so sweep the count against answer quality.
- **Fewer, better chunks** cut prefill for every request, and often save more than a faster index.

Guards: task success rate or answer quality on a fixed set, recall@k, p95 per task.

Sources: [vLLM on agentic serving](https://vllm.ai/blog/2026-09-08-vllm-agentx), [hnswlib parameters](https://github.com/numb3r3/hnswlib/blob/master/ALGO_PARAMS.md).

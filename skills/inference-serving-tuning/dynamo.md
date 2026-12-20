# NVIDIA Dynamo: settings worth knowing

Dynamo sits above vLLM, SGLang and TensorRT-LLM: a frontend, a KV-aware router, separate prefill and decode workers, a
Planner that scales workers toward latency targets, and KV cache reuse across GPU memory, host memory and storage. It
is a system this harness tunes, not an optimizer. Names below are from the Dynamo documentation (docs.nvidia.com/dynamo,
read 2026-12-20); check the version the user runs, because flags have been renamed between releases.

## Router (one setting per contract; Dynamo's own guidance is to start from defaults and change one at a time)

| Setting | What it moves | When |
| --- | --- | --- |
| `--router-mode kv` (default round-robin) | routes by KV prefix overlap | prompts share prefixes: chat history, agents, RAG |
| `overlap_score_credit` (policy file `parameters`) | weight of cache overlap in a worker's score | raise for reuse and lower TTFT, lower to spread load and cut ITL |
| `overlap_score_credit_decay` | less credit for busy, cache-rich workers | one worker wins nearly every request |
| `prefill_load_scale` | prefill load against decode load in scoring | rebalancing prompt-heavy traffic |
| `--router-predicted-ttl-secs` | life of predicted cache entries | bursts sharing a new prefix |
| `--no-router-kv-events` | router predicts cache state itself | backend KV events are unreliable |
| `--active-decode-blocks-threshold`, `--active-prefill-tokens-threshold` | removes full workers from candidates | overload on decode blocks or prompt tokens |
| `--router-session-affinity-ttl-secs`, `--router-session-affinity-mode hard|soft` | pins sessions to workers | multi-turn sessions with large KV |

The older `--router-kv-overlap-score-credit` flag still works but warns; its value belongs in the policy file.

## Planner (scales prefill and decode workers)

`optimization_target: sla` with `ttft_ms` and `itl_ms` targets; `mode: disagg`; `enable_throughput_scaling`,
`enable_load_scaling`, `throughput_target_utilization`; `pre_deployment_sweeping_mode` (`rapid`, `thorough`, `none`). The
user's SLO from intake becomes `ttft_ms` and `itl_ms`; never set them looser than the mission's confirmed SLO.

## Predict before spending GPU hours

Dynamo's simulation tools (AISim, formerly AIConfigurator: `aisimulate`, `aiconfigurator` for sizing; DynoSim; the Mocker,
which runs the real router and Planner against simulated engines) predict parallelism, the prefill/decode split, router
and Planner settings for a model, GPUs and traffic. Use them to choose which configuration to try first, then measure
the choice with a normal before and after on real hardware. A prediction is a proposal, never evidence: it does not
enter a verdict.

## How these map to the harness

- Router weights and thresholds are `serving_config` changes. With the `parallel_search` flag on, several of them can be
  one search round when each candidate gets a fresh Dynamo deployment replaying the same recorded trace.
- A custom routing or admission policy is `policy_code`: search it only offline on a recorded trace.
- Splitting prefill and decode, adding nodes or changing Kubernetes resources stay one change per contract.

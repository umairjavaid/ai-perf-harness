---
name: model-types
description: Fitting metrics, targets, accuracy checks, memory estimates and agents to the kind of model the workload is (LLM serving, classifier or vision serving, recommender, image generation, training). Use at intake and whenever an LLM-shaped default might not fit.
disable-model-invocation: true
---

# Model types

The judging engine (captures, contracts, verdicts, stop rules) is model-neutral: it judges whatever outcome metric
the recipe prints. The layers above it are not, so the harness must know what kind of model it is working on and must
never assume a language model.

## Finding the type

1. `perfctl inventory` also writes `.perf/inventory/model.json`: a static read of dependency files, imports and model
   config files. It runs nothing and loads no model. `perfctl model detect` does the same on demand.
2. A person, or `context-inventory` after asking, writes `"model_type"` in `.perf/workload.json`. A declared type always
   wins over a detected one.
3. A detected type is used only when the `model_types` flag is on and its confidence is medium or high. Otherwise the
   type is unknown and nothing changes from today's behavior.

`perfctl model show` prints the type in use, where it came from, and its outcome metrics, SLO questions, accuracy
guards, memory model and agents. `perfctl model types` lists them all.

| Type | Outcome metrics | Accuracy guard | Memory | Specialists |
| --- | --- | --- | --- | --- |
| `llm_serving` | TTFT, TPOT, output tok/s, goodput | `perfctl distmatch` on token probabilities; golden-set accuracy | weights + KV cache | `engine-tuning`, `scale-out-inference`, `deployment`, `serving-operations` |
| `classic_serving` | request latency p95/p99, req/s, items/s | top-1 or mAP on a labelled set; `perfctl distmatch` on class probabilities | weights + activations at the largest batch | `classic-model-serving`, `deployment`, `serving-operations` |
| `recommender` | ranking latency p99, queries/s, step time | AUC or NDCG on a held-out set | embedding tables (rows x dim x bytes); fused `EmbeddingBag` lookups, TorchRec sharding by table, row or column | `recommender-systems`, `data-pipeline` |
| `image_generation` | seconds per image, images/s | quality score on fixed prompts and seeds | every component + activations at the resolution | `generative-media`, `quantization` |
| `training` | step time, samples/s, MFU | final loss band at a fixed seed | weights, gradients, optimizer, activations | `distributed-training`, `data-pipeline`, `pytorch-hygiene`, `compiler` |

## What the type changes

- **Agents**: `perfctl roster --applicable` drops `classic-model-serving`, `recommender-systems` and `generative-media`
  until the type is known and matches. `engine-tuning` and `scale-out-inference` stay offered while the type is
  unknown, and are dropped only when the type is known and is not `llm_serving`.
- **Next step**: with the `model_types` flag on, `perfctl next` asks for the type before the baseline.
- **Output check**: the `distribution_guard` flag asks a numerics-changing inference change for a `perfctl distmatch`
  guard on token probabilities (LLM) or class probabilities (classifier, recommender), and not for image generation or
  training, where the type's own accuracy guard applies. With the type unknown it behaves as before.
- **Recipes**: `perfctl recipe init --kind triton|torchserve|onnxruntime` for fixed-output servers;
  `${CLAUDE_PLUGIN_ROOT}/examples/serving/bench_http.py` and `bench_ort.py` print latency percentiles per trial.
- **ONNX Runtime**: the execution provider decides most of the speed (CUDA, TensorRT, OpenVINO on Intel CPUs, plain CPU). Check in its
  log that operators do not fall back to the CPU.

## Not yet validated

Detection was checked on the examples in this repository and on small fixtures. The Triton, TorchServe and ONNX Runtime
recipes and the three new specialists have not been run against a real deployment.

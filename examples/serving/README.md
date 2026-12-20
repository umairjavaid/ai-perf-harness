# Fixed-output model servers

Recipes for models that answer a request with a fixed-size result (classifiers, detectors, embeddings, rankers),
behind Triton Inference Server, TorchServe or ONNX Runtime. They are judged by request latency and throughput,
not by time to first token.

- `perfctl recipe init --kind triton --model <name>`: `bench_http.py` starts `tritonserver`, waits for
  `/v2/health/ready`, sends `request.json` to `/v2/models/<name>/infer` at a fixed concurrency and stops the server.
- `perfctl recipe init --kind torchserve --model <name>`: the same for TorchServe (`/ping`, `/predictions/<name>`).
- `perfctl recipe init --kind onnxruntime --model model.onnx`: `bench_ort.py` times `session.run` in-process.

Each prints one JSON line per trial with `latency_ms_p50`, `latency_ms_p95`, `latency_ms_p99` and
`throughput_rps` (or `items_per_s`), which `perfctl capture` reads. Put `request.json` in the recipe's
`hash_files`: it is the workload.

Accuracy guard: a fixed labelled set scored in the same capture (`top1_accuracy`), or `perfctl distmatch`
on class probabilities with one position per input. See `skills/model-types/SKILL.md`.

Not yet validated on a real Triton, TorchServe or ONNX Runtime deployment: these scripts were tested only with a
local stand-in server.

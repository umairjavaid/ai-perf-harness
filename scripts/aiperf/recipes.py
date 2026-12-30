"""perfctl recipe init: a recipe sized from the hardware inventory, so nobody guesses the limits."""
from __future__ import annotations

import math

from . import guard, platforms

HELP = """a recipe (.perf/recipes/main.json; `perfctl recipe init --kind script` writes one sized for this machine):

  {
    "device": "cpu",
    "limits": {"memory_gb": 4},
    "command": ["python3", ".perf/bench/measure.py"],
    "cwd": "../..", "env": {"PYTHONPATH": "."},
    "hash_files": ["../bench/measure.py"],
    "outcome_metric": "seconds", "unit": "s",
    "parse": {"outcome": "seconds", "guards": {"errors": "errors"}}
  }

  device   gpu, tpu, edge, cpu or any; limits.memory_gb is the peak RAM of the whole job, and a gpu job also needs limits.vram_gb
  command  prints one JSON line per trial, here {"seconds": 1.9, "errors": 0}; parse names the keys to read
  env      variables for the command. It gets an allow list of this shell's (paths, CUDA, NCCL, Hugging Face settings, ...), without logins and keys;
           "pass_env": ["HF_TOKEN"] adds one by name, and its value is not stored
  cwd      where the command starts, relative to THIS FILE: "../.." is the project root for a recipe in .perf/recipes/

Keep benchmark scripts in .perf/bench/: project files stay closed until a contract is open. PYTHONPATH "." lets such a script import
the project's modules. hash_files (relative to this file) makes a changed benchmark count as another recipe.
A baseline needs at least 5 trials: print 5 lines, or set "repeat": 5. Every field: schemas/recipe.schema.json in the harness."""

LIGHT_HELP = """examples:
  perfctl start "faster report" --run "python3 report.py data.csv" --output out/report.json --compare json --rtol 1e-6 --keep "reads every row"
  perfctl start "faster scoring" --run "python3 score.py" --output - --keep "scores all users"    the answer is what it prints
  perfctl start "lower p95" --run "python3 .perf/bench/load.py" --metric p95_ms --unit ms --guard errors=max:0 --keep "answers every request"
  perfctl start "shorter steps" --system --run "jobctl bench --json" --metric step_ms --guard completed=min:1 --keep "trains on all data"   changed only through commands

Without --metric perfctl times the whole command itself. With --metric the command prints JSON lines such as
{"p95_ms": 41.2, "errors": 0}: at least 3 lines, or one per run. A script in .perf/bench/ may be written any time."""

KINDS = ("vllm", "sglang", "train", "script", "jax", "torch_xla", "trtexec", "tflite", "triton", "torchserve", "onnxruntime")
EDGE_KINDS = ("trtexec", "tflite")  # run on the edge device of an edge-remote mission

# What each kind typically needs when it has the room; the inventory decides what it gets.
DEFAULTS = {
    "vllm": {"memory_gb": 12, "vram_gb": 20, "disk_gb": 10, "timeout_s": 5400, "ports": [8000], "metric": "ttft_ms_p95", "unit": "ms"},
    "sglang": {"memory_gb": 12, "vram_gb": 20, "disk_gb": 10, "timeout_s": 5400, "ports": [30000], "metric": "ttft_ms_p95", "unit": "ms"},
    "train": {"memory_gb": 16, "vram_gb": 20, "disk_gb": 2, "timeout_s": 1800, "ports": [], "metric": "step_time_ms", "unit": "ms"},
    "script": {"memory_gb": 4, "vram_gb": 4, "disk_gb": 1, "timeout_s": 900, "ports": [], "metric": "seconds", "unit": "s"},
    # TPU training or inference steps; vram_gb is HBM per chip (16 GB on v5e, 32 GB on v6e)
    "jax": {"memory_gb": 16, "vram_gb": 12, "disk_gb": 2, "timeout_s": 1800, "ports": [], "metric": "step_time_ms", "unit": "ms"},
    "torch_xla": {"memory_gb": 16, "vram_gb": 12, "disk_gb": 2, "timeout_s": 1800, "ports": [], "metric": "step_time_ms", "unit": "ms"},
    # Edge: the job runs on the device; memory_gb is only the local ssh or adb client
    "trtexec": {"memory_gb": 1, "vram_gb": 0, "disk_gb": 0, "timeout_s": 900, "ports": [], "metric": "latency_ms_p99", "unit": "ms"},
    "tflite": {"memory_gb": 1, "vram_gb": 0, "disk_gb": 0, "timeout_s": 900, "ports": [], "metric": "latency_us_avg", "unit": "us"},
    # Fixed-output model servers (classifiers, detectors, embeddings, rankers): latency per request, not per token
    "triton": {"memory_gb": 8, "vram_gb": 8, "disk_gb": 4, "timeout_s": 1800, "ports": [8000], "metric": "latency_ms_p95", "unit": "ms"},
    "torchserve": {"memory_gb": 8, "vram_gb": 8, "disk_gb": 4, "timeout_s": 1800, "ports": [8080], "metric": "latency_ms_p95", "unit": "ms"},
    "onnxruntime": {"memory_gb": 4, "vram_gb": 4, "disk_gb": 1, "timeout_s": 900, "ports": [], "metric": "latency_ms_p95", "unit": "ms"},
}
HTTP_SERVER = {  # what bench_http.py launches and probes for each server kind
    "triton": {"launch": "tritonserver --model-repository=model_repository --http-port {port}", "health": "/v2/health/ready",
               "infer": "/v2/models/{model}/infer"},
    "torchserve": {"launch": "torchserve --start --foreground --ncs --model-store model_store --models {model}={model}.mar",
                   "health": "/ping", "infer": "/predictions/{model}"},
}


def _floor_half(x: float) -> float:
    return math.floor(x * 2) / 2


def build(kind: str, inv: dict, model: str | None = None, port: int | None = None, live: list | None = None) -> dict:
    """A recipe for `kind` with device and limits taken from the inventory. The command is a starting point to edit."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind '{kind}' (one of {', '.join(KINDS)})")
    d = DEFAULTS[kind]
    acc = inv.get("accelerator") or {}
    device = ("tpu" if acc.get("kind") == "tpu" else "gpu") if acc.get("status") == "usable" else "cpu"
    if kind in EDGE_KINDS:
        device = "edge"
    unread = acc.get("status") == "present_unusable" and device == "cpu"
    b = guard.budget(inv)
    limits = {"memory_gb": max(1.0, _floor_half(min(d["memory_gb"], b["memory_cap_gb"]))), "disk_gb": d["disk_gb"]}
    notes = [f"memory_gb: the lower of what a {kind} job usually needs ({d['memory_gb']} GB) and what this machine can give now "
             f"({b['memory_cap_gb']} GB after the reserve for the OS{' and desktop' if b['desktop'] else ''})."]
    vram = None
    if device == "edge":
        notes.append("device is edge: the command runs on the device named in workload.json (edge.target) through ssh or adb, "
                     "after `perfctl inventory --edge`; the guard stops it at edge.max_temp_c.")
    elif device in ("gpu", "tpu"):
        vram = platforms.for_inventory(inv).guard_limits(inv, 0, live) if device == "tpu" else guard.vram_budget(inv, 0, live)
        cap = vram["vram_cap_gb"] if vram else d["vram_gb"]
        limits["vram_gb"] = max(0.5, _floor_half(min(d["vram_gb"], cap)))
        notes.append(f"vram_gb: the lower of the usual need ({d['vram_gb']} GB) and the card's free memory minus the reserve "
                     f"({cap} GB). If the model does not fit in vram_gb, use a smaller or quantized model; do not raise the limit.")
    if device == "cpu":
        notes.append("device is cpu: perfctl inventory found no usable accelerator." + (" There is one that cannot be used, so say whether the program needs it: without it, remove device_from." if unread else ""))
    if device != "tpu" and kind in ("jax", "torch_xla"):
        notes.append(f"device is {device}: a {kind} recipe usually runs on a TPU; on this machine it runs on {device}.")
    ports = [port] if port else list(d["ports"])
    model = model or "<model id or path>"
    port_s = str(ports[0]) if ports else ""
    if kind == "vllm":
        cmd = ["python3", "serve_and_bench.py", "--engine", "vllm", "--model", model, "--port", port_s, "--trials", "5", "--warmup", "1"]
        parse = {"outcome": "ttft_ms_p95", "guards": {"error_rate": "error_rate"},
                 "mechanism": {"tpot_ms_p50": "tpot_ms_p50", "output_tok_s": "output_tok_s"}, "aggregate": "median"}
        notes.append("The command must start the server, wait for /health, drive load, stop the server and print one JSON line per trial. "
                     "examples/vllm/serve_bench.py does this and caps --gpu-memory-utilization to AIPERF_GPU_MEMORY_FRACTION. "
                     "Or run the engine's own benchmark and read its result file with parse.file.")
    elif kind == "sglang":
        cmd = ["python3", "serve_and_bench.py", "--engine", "sglang", "--model", model, "--port", port_s, "--trials", "5", "--warmup", "1"]
        parse = {"outcome": "ttft_ms_p95", "guards": {"error_rate": "error_rate"},
                 "mechanism": {"tpot_ms_p50": "tpot_ms_p50", "output_tok_s": "output_tok_s"}, "aggregate": "median"}
        notes.append("The command must start the server, drive load, stop the server and print one JSON line per trial; pass "
                     "--mem-fraction-static from AIPERF_GPU_MEMORY_FRACTION.")
    elif kind == "train":
        cmd = ["python3", "train_bench.py", "--trials", "7", "--steps", "40", "--warmup", "10"]
        parse = {"outcome": "step_time_ms", "guards": {"final_loss": "final_loss"}, "mechanism": {"gpu_idle_ms": "gpu_idle_ms"},
                 "aggregate": "median"}
        notes.append("The command prints one JSON line per trial with step_time_ms (timed with torch.cuda.synchronize around the "
                     "timed steps), final_loss and the mechanism metric.")
    elif kind == "jax":
        cmd = ["python3", "jax_bench.py", "--trials", "7", "--steps", "40", "--warmup", "10"]
        parse = {"outcome": "step_time_ms", "guards": {"final_loss": "final_loss"}, "mechanism": {"compiles": "compiles"},
                 "aggregate": {"default": "median", "compiles": "last"}}
        notes.append("The command prints one JSON line per trial with step_time_ms (timed around the steps with "
                     "jax.block_until_ready on the output, after warm-up steps that include compilation), final_loss and "
                     "compiles (the jitted function's cache size, so a recompile shows up). examples/tpu/jax_bench.py does this.")
    elif kind == "torch_xla":
        cmd = ["python3", "xla_bench.py", "--trials", "7", "--steps", "40", "--warmup", "10"]
        parse = {"outcome": "step_time_ms", "guards": {"final_loss": "final_loss"}, "mechanism": {"compiles": "compiles"},
                 "aggregate": {"default": "median", "compiles": "last"}}
        notes.append("The command prints one JSON line per trial with step_time_ms (timed after torch_xla.sync() and "
                     "xm.wait_device_ops()), final_loss and compiles (CompileTime TotalSamples from the metrics report).")
    elif kind == "trtexec":
        cmd = ["trtexec", "--loadEngine=/home/<user>/model.engine", "--warmUp=500", "--iterations=500", "--avgRuns=100"]
        parse = {"format": "regex", "outcome": "latency_ms_p99",
                 "pattern": r"Latency: min = [\d.]+ ms, max = [\d.]+ ms, mean = (?P<latency_ms_mean>[\d.]+) ms, median = "
                            r"(?P<latency_ms_p50>[\d.]+) ms, percentile\(90%\) = [\d.]+ ms, percentile\(95%\) = [\d.]+ ms, "
                            r"percentile\(99%\) = (?P<latency_ms_p99>[\d.]+) ms",
                 "mechanism": {"latency_ms_p50": "latency_ms_p50"}, "aggregate": "median"}
        notes.append("trtexec prints one Latency summary per run; repeat runs the command that many times. Set the engine path on "
                     "the device. For energy per inference set items_per_trial to the iterations.")
    elif kind == "tflite":
        cmd = ["/data/local/tmp/benchmark_model", "--graph=/data/local/tmp/model.tflite", "--num_runs=100", "--warmup_runs=10"]
        parse = {"format": "regex", "outcome": "latency_us_avg",
                 "pattern": r"Inference \(avg\): (?P<latency_us_avg>[\d.e+]+)", "aggregate": "median"}
        notes.append("benchmark_model prints one 'Inference timings in us' line per run. Push the binary and model with adb first "
                     "(adb push is a file copy; adb install is a live change).")
    elif kind in HTTP_SERVER:
        h = HTTP_SERVER[kind]
        cmd = ["python3", "bench_http.py", "--launch", h["launch"].format(port=port_s, model=model), "--port", port_s,
               "--health", h["health"], "--path", h["infer"].format(model=model), "--body", "request.json",
               "--concurrency", "8", "--requests", "400", "--trials", "5", "--warmup", "50"]
        parse = {"outcome": "latency_ms_p95", "guards": {"error_rate": "error_rate"},
                 "mechanism": {"latency_ms_p50": "latency_ms_p50", "latency_ms_p99": "latency_ms_p99", "throughput_rps": "throughput_rps"},
                 "aggregate": "median"}
        notes.append(f"examples/serving/bench_http.py starts the {kind} server, waits for {h['health']}, sends request.json at a fixed "
                     "concurrency, stops the server and prints one JSON line per trial (latency_ms_p50/p95/p99, throughput_rps, "
                     "error_rate). request.json is one real request body: it belongs in hash_files, because it is the workload. "
                     "Add an accuracy guard measured on a fixed labelled set (top1_accuracy) or with `perfctl distmatch` on class "
                     "probabilities. Batching and instance settings (Triton config.pbtxt dynamic_batching and instance_group; "
                     "TorchServe batch_size and workers) are what a contract changes.")
    elif kind == "onnxruntime":
        cmd = ["python3", "bench_ort.py", "--model", model if model != "<model id or path>" else "model.onnx",
               "--batch", "1", "--iters", "200", "--trials", "5", "--warmup", "20"]
        parse = {"outcome": "latency_ms_p95", "guards": {"output_checksum": "output_checksum"},
                 "mechanism": {"latency_ms_p50": "latency_ms_p50", "items_per_s": "items_per_s"}, "aggregate": "median"}
        notes.append("examples/serving/bench_ort.py loads the .onnx file with ONNX Runtime in this process, feeds fixed seeded inputs and "
                     "prints one JSON line per trial with latency percentiles, items_per_s and an output checksum (a guard that "
                     "catches changed outputs). Execution provider, graph optimization level and thread counts are what a contract changes.")
    else:
        cmd = ["python3", ".perf/bench/measure.py"]
        parse = {"outcome": "seconds", "aggregate": "median"}
        notes.append("Write the benchmark to .perf/bench/measure.py: project files stay closed until a contract is open, .perf/bench/ does not. "
                     "PYTHONPATH lets it import the project's modules.")
        notes.append("The command prints one JSON line per trial, or writes a result file named in parse.file "
                     "(parse.format json, jsonl, csv or regex).")
    if kind in EDGE_KINDS:
        limits = {"memory_gb": 1.0}
        recipe_extra = {"repeat": 5}
    else:
        recipe_extra = {}
    recipe = {"_notes": notes, "name": f"{kind}-main", "device": device, "limits": limits, "timeout_s": d["timeout_s"],
              "command": cmd, "cwd": "../..", "env": {}, "outcome_metric": d["metric"], "unit": d["unit"],
              "gpus": 1 if device in ("gpu", "tpu", "edge") else 0, "parse": parse, **({"device_from": "inventory"} if unread else {})}
    if kind == "script":
        recipe.update(env={"PYTHONPATH": "."}, hash_files=["../bench/measure.py"])
    if ports:
        recipe["ports"] = ports
    recipe.update(recipe_extra)
    return recipe


def light(a, slo: dict, guards: list, inv: dict, root) -> dict:
    """The recipe of `perfctl start`. The limits are what the machine can give safely; the guard holds the job to them."""
    import shlex
    base = build("script", inv)
    device = a.device or base["device"]
    room = guard.budget(inv)["memory_cap_gb"]
    limits = {"memory_gb": a.memory_gb or max(0.5, _floor_half(min(DEFAULTS["script"]["memory_gb"], room * 0.75)))}
    if device != "cpu":
        cap = (guard.vram_budget(inv, 0) or {}).get("vram_cap_gb") if device == "gpu" else None
        limits["vram_gb"] = a.vram_gb or (max(0.5, _floor_half(cap * 0.9)) if cap else base["limits"].get("vram_gb", 4))
    metric = slo["outcome_metric"]
    parse = {"outcome": metric, "guards": {g["name"]: g["name"] for g in guards}} if a.metric else {"outcome": metric, "format": "wall"}
    if guards and not a.metric:
        raise SystemExit("perfctl: --guard reads a field the command prints as JSON, so it needs --metric too")
    cmd = shlex.split(a.run)
    recipe = {"name": "light-main", "device": device, "limits": limits, "timeout_s": a.timeout, "command": cmd, "cwd": "../.." if not getattr(a, "cwd", None) or a.cwd == "." else f"../../{a.cwd}",
              "env": {"PYTHONPATH": "."}, "outcome_metric": metric, "unit": slo.get("unit"), "gpus": 0 if device == "cpu" else 1, "parse": parse,
              **({} if a.metric else {"repeat": 5}),
              **({"device_from": "inventory"} if not a.device and (device != "cpu" or base.get("device_from")) else {})}  # nobody said that the program uses it: it is guarded as if it did
    bench = [t for t in cmd if (root / t).is_file() and (root / ".perf" / "bench") in (root / t).resolve().parents]
    named = [t for t in cmd if ".perf/bench/" in t]
    if bench or named:  # a changed benchmark counts as another recipe
        recipe["hash_files"] = [f"../../{t}" for t in dict.fromkeys(bench + named)]
    if a.port:
        recipe["ports"] = a.port
    if a.pass_env:
        recipe["pass_env"] = a.pass_env
    if a.output:
        recipe["outputs"] = {"file": a.output, "compare": a.compare or ("json" if a.rtol else "exact"), **({"rtol": a.rtol} if a.rtol else {}),
                             **({"leave_out": [a.metric]} if a.metric and a.output == "-" else {})}
    return recipe

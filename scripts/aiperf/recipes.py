"""perfctl recipe init: a recipe sized from the hardware inventory, so nobody guesses the limits."""
from __future__ import annotations

import math

from . import guard

KINDS = ("vllm", "sglang", "train", "script")

# What each kind typically needs when it has the room; the inventory decides what it gets.
DEFAULTS = {
    "vllm": {"memory_gb": 12, "vram_gb": 20, "disk_gb": 10, "timeout_s": 5400, "ports": [8000], "metric": "ttft_ms_p95", "unit": "ms"},
    "sglang": {"memory_gb": 12, "vram_gb": 20, "disk_gb": 10, "timeout_s": 5400, "ports": [30000], "metric": "ttft_ms_p95", "unit": "ms"},
    "train": {"memory_gb": 16, "vram_gb": 20, "disk_gb": 2, "timeout_s": 1800, "ports": [], "metric": "step_time_ms", "unit": "ms"},
    "script": {"memory_gb": 4, "vram_gb": 4, "disk_gb": 1, "timeout_s": 900, "ports": [], "metric": "seconds", "unit": "s"},
}


def _floor_half(x: float) -> float:
    return math.floor(x * 2) / 2


def build(kind: str, inv: dict, model: str | None = None, port: int | None = None, live: list | None = None) -> dict:
    """A recipe for `kind` with device and limits taken from the inventory. The command is a starting point to edit."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind '{kind}' (one of {', '.join(KINDS)})")
    d = DEFAULTS[kind]
    acc = inv.get("accelerator") or {}
    device = "gpu" if acc.get("status") == "usable" else "cpu"
    b = guard.budget(inv)
    limits = {"memory_gb": max(1.0, _floor_half(min(d["memory_gb"], b["memory_cap_gb"]))), "disk_gb": d["disk_gb"]}
    notes = [f"memory_gb: the lower of what a {kind} job usually needs ({d['memory_gb']} GB) and what this machine can give now "
             f"({b['memory_cap_gb']} GB after the reserve for the OS{' and desktop' if b['desktop'] else ''})."]
    vram = None
    if device == "gpu":
        vram = guard.vram_budget(inv, 0, live)
        cap = vram["vram_cap_gb"] if vram else d["vram_gb"]
        limits["vram_gb"] = max(0.5, _floor_half(min(d["vram_gb"], cap)))
        notes.append(f"vram_gb: the lower of the usual need ({d['vram_gb']} GB) and the card's free memory minus the reserve "
                     f"({cap} GB). If the model does not fit in vram_gb, use a smaller or quantized model; do not raise the limit.")
    else:
        notes.append("device is cpu: perfctl inventory found no usable accelerator.")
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
    else:
        cmd = ["python3", "bench.py"]
        parse = {"outcome": "seconds", "aggregate": "median"}
        notes.append("The command prints one JSON line per trial, or writes a result file named in parse.file "
                     "(parse.format json, jsonl, csv or regex).")
    recipe = {"_notes": notes, "name": f"{kind}-main", "device": device, "limits": limits, "timeout_s": d["timeout_s"],
              "command": cmd, "cwd": "../..", "env": {}, "outcome_metric": d["metric"], "unit": d["unit"],
              "gpus": 1 if device == "gpu" else 0, "parse": parse}
    if ports:
        recipe["ports"] = ports
    return recipe

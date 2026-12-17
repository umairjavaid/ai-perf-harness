#!/usr/bin/env python3
"""A small, deterministic data-parallel training-step simulator for tuning job configuration.

Per step: the input pipeline (loader workers on a limited number of cores, optional
pinned memory) runs ahead of the GPUs; each GPU runs forward/backward on its
microbatches at a precision-dependent speed; gradients are all-reduced in buckets
over NVLink/PCIe inside a node and the NIC between nodes, overlapped with backward
or not; the optimizer runs last. Memory is checked per GPU (weights, gradients,
optimizer state with optional ZeRO sharding, activations with optional
checkpointing). A configuration that does not fit, breaks the fixed global batch, or
uses a precision the hardware lacks is invalid.

The mechanisms follow the book's chapters 3-5 and 13 (data loading, NUMA-free CPU
budget, gloo vs NCCL, bucket size, overlap, activation checkpointing, mixed
precision, ZeRO). Constants are illustrative. Measurement noise is seeded so that
a harness has to use several trials, as on real hardware. Standard library only.
"""
from __future__ import annotations

import json
import math
import random
import sys

KNOBS = {
    "micro_batch": (1, 1024),
    "grad_accum": (1, 1024),
    "precision": ("fp32", "tf32", "bf16", "fp16"),
    "activation_checkpointing": (False, True),
    "num_workers": (0, 64),
    "pin_memory": (False, True),
    "backend": ("nccl", "gloo"),
    "bucket_cap_mb": (1, 1024),
    "overlap_comm": (False, True),
    "zero_stage": (0, 3),
}


class Invalid(Exception):
    pass


def check_config(cfg: dict) -> dict:
    for k, rng in KNOBS.items():
        if k not in cfg:
            raise Invalid(f"missing knob {k}")
        v = cfg[k]
        if isinstance(rng[0], bool):
            if not isinstance(v, bool):
                raise Invalid(f"{k} must be true/false")
        elif isinstance(rng[0], str):
            if v not in rng:
                raise Invalid(f"{k} must be one of {rng}")
        elif not isinstance(v, int) or isinstance(v, bool) or not rng[0] <= v <= rng[1]:
            raise Invalid(f"{k} must be an integer in [{rng[0]}, {rng[1]}]")
    extra = set(cfg) - set(KNOBS)
    if extra:
        raise Invalid(f"unknown knobs {sorted(extra)}")
    return dict(cfg)


def step_time(hw: dict, model: dict, cfg: dict) -> dict:
    """Noise-free step breakdown in seconds, or raise Invalid."""
    cfg = check_config(cfg)
    world = hw["nodes"] * hw["gpus_per_node"]
    gb = cfg["micro_batch"] * cfg["grad_accum"] * world
    if gb != model["global_batch"]:
        raise Invalid(f"global batch {gb} != required {model['global_batch']} (micro_batch x grad_accum x {world} GPUs)")
    prec = cfg["precision"]
    if prec not in hw["precisions"]:
        raise Invalid(f"{prec} not supported on this GPU")
    if prec == "fp16" and not model.get("fp16_stable", False):
        raise Invalid("fp16 diverges for this model without loss scaling (use bf16 or fp32/tf32)")
    # --- memory per GPU (GB)
    p = model["params"]
    weights_b = {"fp32": 4, "tf32": 4, "bf16": 2, "fp16": 2}[prec]
    master = 4 if prec in ("bf16", "fp16") else 0
    grads_b = weights_b
    optim_b = 8  # Adam moments in fp32
    shard = {0: (1, 1, 1), 1: (1, 1, world), 2: (1, world, world), 3: (world, world, world)}[cfg["zero_stage"]]
    mem = p * ((weights_b + master) / shard[0] + grads_b / shard[1] + optim_b / shard[2]) / 1e9
    act_per_sample = model["act_gb_per_sample"] * (0.5 if prec in ("bf16", "fp16") else 1.0)
    if cfg["activation_checkpointing"]:
        act_per_sample *= model.get("ckpt_act_fraction", 0.2)
    mem += act_per_sample * cfg["micro_batch"] + hw["workspace_gb"]
    if mem > hw["gpu_mem_gb"]:
        raise Invalid(f"OOM: needs {mem:.1f} GB per GPU of {hw['gpu_mem_gb']} GB")
    # --- compute per step (all microbatches)
    speed = hw["tflops"][prec] * 1e12
    # small microbatches waste the GPU: efficiency rises with tokens per microbatch
    eff = cfg["micro_batch"] / (cfg["micro_batch"] + model["half_eff_batch"])
    fwd_bwd = model["flops_per_sample"] * cfg["micro_batch"] / (speed * eff)
    if cfg["activation_checkpointing"]:
        fwd_bwd *= 4 / 3
    compute = fwd_bwd * cfg["grad_accum"] + hw["launch_s_per_micro"] * cfg["grad_accum"]
    backward_last = fwd_bwd * 2 / 3  # backward of the last microbatch, where overlap can hide comm
    # --- input pipeline
    cores_per_gpu = hw["cpu_cores_per_node"] / hw["gpus_per_node"]
    w = cfg["num_workers"]
    if w == 0:
        loader_rate = hw["sample_per_core_s"] * 0.8  # main process decodes between steps
        loader_overlaps = False
    else:
        usable = min(w, cores_per_gpu)
        oversub = max(0.0, w * hw["gpus_per_node"] - hw["cpu_cores_per_node"]) / hw["cpu_cores_per_node"]
        loader_rate = hw["sample_per_core_s"] * usable / (1 + 0.6 * oversub)
        loader_overlaps = True
    samples_per_gpu = cfg["micro_batch"] * cfg["grad_accum"]
    load = samples_per_gpu / loader_rate
    h2d_bw = hw["h2d_gbs"] * (1.0 if cfg["pin_memory"] else 0.45)
    h2d = samples_per_gpu * model["sample_mb"] / 1000 / h2d_bw
    if cfg["pin_memory"] and w > 0:
        h2d *= 0.2  # async copies mostly overlap
    # --- gradient all-reduce
    grad_gb = p * grads_b / 1e9
    if cfg["zero_stage"] == 3:
        grad_gb *= 1.5  # parameter all-gathers on top of reduce-scatter
    g, nn = hw["gpus_per_node"], hw["nodes"]
    if world == 1:
        comm, n_buckets, lat = 0.0, 1, 0.0
    else:
        n_buckets = max(1, math.ceil(grad_gb * 1000 / cfg["bucket_cap_mb"]))
        if cfg["backend"] == "gloo":
            lat = 2e-4
            comm = grad_gb * 2 * (world - 1) / world / hw["gloo_gbs"] + n_buckets * lat * math.log2(world + 1)
        else:
            intra = grad_gb * 2 * (g - 1) / g / hw["intra_gbs"] if g > 1 else 0.0
            inter = grad_gb * 2 * (nn - 1) / nn / hw["nic_gbs_per_node"] if nn > 1 else 0.0
            lat = hw["inter_lat_s"] if nn > 1 else hw["intra_lat_s"]
            comm = intra + inter + n_buckets * lat * math.log2(world + 1)
    if cfg["overlap_comm"] and world > 1:
        last_bucket = min(comm, comm / n_buckets + lat)
        # bigger buckets start later: the first bucket is ready only after bucket_cap_mb of gradients
        start_delay = min(1.0, cfg["bucket_cap_mb"] / (grad_gb * 1000)) * backward_last
        exposed = max(last_bucket, comm + start_delay - backward_last)
    else:
        exposed = comm
    optim = p * 16 / 1e9 / shard[2] / hw["hbm_gbs"]
    gpu = compute + exposed + optim
    if loader_overlaps:
        step = max(gpu, load) + h2d
    else:
        step = gpu + load + h2d
    return {"step_s": step, "compute_s": compute, "exposed_comm_s": exposed, "comm_s": comm, "load_s": load,
            "h2d_s": h2d, "optimizer_s": optim, "mem_gb_per_gpu": round(mem, 2)}


def run_task(task: dict, cfg: dict, seeds: list, trials: int = 5) -> dict:
    try:
        b = step_time(task["hardware"], task["model"], cfg)
    except Invalid as e:
        return {"status": "invalid", "reason": str(e), "score": 0.0}
    gb = task["model"]["global_batch"]
    vals = []
    for sd in seeds:
        rng = random.Random(sd * 1_000_003 + int(b["step_s"] * 1e6))
        for _ in range(trials):
            vals.append(gb / (b["step_s"] * (1 + rng.gauss(0, task["hardware"].get("noise", 0.02)))))
    mean = sum(vals) / len(vals)
    sd_ = (sum((v - mean) ** 2 for v in vals) / max(1, len(vals) - 1)) ** 0.5
    return {"status": "ok", "metrics": {"samples_per_s": round(mean, 3), "samples_per_s_sd": round(sd_, 3),
                                        **{k: round(v, 5) for k, v in b.items()}},
            "trials": [round(v, 3) for v in vals], "score": round(mean, 3), "seeds": seeds}


if __name__ == "__main__":
    task = json.load(open(sys.argv[1]))
    cfg = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else task["baseline_config"]
    print(json.dumps(run_task(task, cfg, task["dev_seeds"]), indent=2))

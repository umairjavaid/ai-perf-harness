#!/usr/bin/env python3
"""A small JAX training benchmark for a TPU recipe (also runs on CPU JAX). Prints one JSON line per trial.

    python3 jax_bench.py --trials 7 --steps 40 --warmup 10 [--hidden 1024] [--batch 256] [--profile-dir DIR]

Each line: step_time_ms (median of the timed steps, timed after jax.block_until_ready), final_loss, compiles (the
jitted step's compilation count, so a recompile during timing shows up) and backend (tpu, gpu or cpu, so a silent
CPU fallback is visible in the run). Used to check the tpu-vm platform on a free Colab TPU; not yet run on one.
"""
import argparse
import json
import statistics
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=7)
    ap.add_argument("--steps", type=int, default=40)
    ap.add_argument("--warmup", type=int, default=10)
    ap.add_argument("--hidden", type=int, default=1024)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--dtype", default="bfloat16")
    ap.add_argument("--profile-dir", default=None, help="wrap one trial in jax.profiler.trace(DIR) for perfctl profile --tool jax-profiler")
    a = ap.parse_args()

    import jax
    import jax.numpy as jnp

    dtype = getattr(jnp, a.dtype)
    key = jax.random.PRNGKey(0)
    k1, k2, k3 = jax.random.split(key, 3)
    params = {"w1": jax.random.normal(k1, (a.hidden, a.hidden), dtype) * 0.02,
              "w2": jax.random.normal(k2, (a.hidden, a.hidden), dtype) * 0.02}
    x = jax.random.normal(k3, (a.batch, a.hidden), dtype)
    y = jnp.zeros((a.batch, a.hidden), dtype)

    def loss_fn(p, x, y):
        h = jax.nn.gelu(x @ p["w1"])
        out = h @ p["w2"]
        return jnp.mean((out.astype(jnp.float32) - y.astype(jnp.float32)) ** 2)

    def step(p, x, y):
        loss, g = jax.value_and_grad(loss_fn)(p, x, y)
        return jax.tree_util.tree_map(lambda w, gw: w - 1e-3 * gw.astype(w.dtype), p, g), loss

    train_step = jax.jit(step, donate_argnums=(0,))

    def compiles():
        size = getattr(train_step, "_cache_size", None)
        return int(size()) if callable(size) else None

    loss = None
    for _ in range(a.warmup):
        params, loss = train_step(params, x, y)
    jax.block_until_ready(loss)
    for t in range(a.trials):
        times = []
        ctx = jax.profiler.trace(a.profile_dir) if (a.profile_dir and t == a.trials - 1) else None
        if ctx:
            ctx.__enter__()
        for _ in range(a.steps):
            t0 = time.perf_counter()
            params, loss = train_step(params, x, y)
            jax.block_until_ready(loss)
            times.append((time.perf_counter() - t0) * 1000)
        if ctx:
            ctx.__exit__(None, None, None)
        print(json.dumps({"step_time_ms": round(statistics.median(times), 4), "final_loss": float(loss), "compiles": compiles(),
                          "backend": jax.default_backend()}), flush=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Time an ONNX model in this process with ONNX Runtime: fixed seeded inputs, one JSON line per trial.

  latency_ms_p50 / latency_ms_p95 / latency_ms_p99   one session.run at --batch
  items_per_s                                        batch / mean latency
  output_checksum                                    sum of the first output for a fixed input (a guard: changed outputs move it)

Needs onnxruntime and numpy. Dynamic dimensions other than the batch are set with --dim name=value.
"""
import argparse
import json
import time


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", required=True); p.add_argument("--batch", type=int, default=1)
    p.add_argument("--iters", type=int, default=200); p.add_argument("--trials", type=int, default=5)
    p.add_argument("--warmup", type=int, default=20)
    p.add_argument("--provider", default=None, help="e.g. CUDAExecutionProvider; default: what ONNX Runtime picks")
    p.add_argument("--threads", type=int, default=0, help="intra-op threads (0 = ONNX Runtime default)")
    p.add_argument("--dim", action="append", default=[], help="name=value for a dynamic dimension")
    a = p.parse_args()
    import numpy as np
    import onnxruntime as ort
    so = ort.SessionOptions()
    if a.threads:
        so.intra_op_num_threads = a.threads
    sess = ort.InferenceSession(a.model, so, providers=[a.provider] if a.provider else None)
    dims = dict(d.split("=", 1) for d in a.dim)
    rng = np.random.default_rng(0)
    types = {"tensor(float)": np.float32, "tensor(float16)": np.float16, "tensor(int64)": np.int64, "tensor(int32)": np.int32}
    feeds = {}
    for i in sess.get_inputs():
        shape = [a.batch if k == 0 and not isinstance(d, int) else (int(dims[d]) if isinstance(d, str) and d in dims else (d if isinstance(d, int) else 1))
                 for k, d in enumerate(i.shape)]
        dt = types.get(i.type, np.float32)
        feeds[i.name] = (rng.integers(0, 100, size=shape) if np.issubdtype(dt, np.integer) else rng.standard_normal(shape)).astype(dt)
    for _ in range(a.warmup):
        sess.run(None, feeds)
    checksum = float(np.asarray(sess.run(None, feeds)[0], dtype=np.float64).sum())
    for _ in range(a.trials):
        lat = []
        for _ in range(a.iters):
            t0 = time.perf_counter()
            sess.run(None, feeds)
            lat.append((time.perf_counter() - t0) * 1000)
        lat.sort()
        q = lambda x: lat[min(len(lat) - 1, int(round(x / 100 * (len(lat) - 1))))]
        print(json.dumps({"latency_ms_p50": q(50), "latency_ms_p95": q(95), "latency_ms_p99": q(99),
                          "items_per_s": a.batch * 1000 / (sum(lat) / len(lat)), "output_checksum": checksum}), flush=True)


if __name__ == "__main__":
    main()

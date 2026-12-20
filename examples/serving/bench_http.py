#!/usr/bin/env python3
"""Load generator for fixed-output model servers (Triton Inference Server, TorchServe, BentoML, any HTTP JSON endpoint).

Starts the server with --launch (or uses one already running with --external), waits for --health to answer 200,
sends the same request body (--body, a file) at a fixed concurrency, stops the server, and prints one JSON line per
trial, which is the format `perfctl capture` reads:

  latency_ms_p50 / latency_ms_p95 / latency_ms_p99   request latency over the trial
  throughput_rps                                     successful requests per second of wall time
  error_rate                                         share of requests that failed or returned a non-2xx status

The request body is the workload, so it belongs in the recipe's hash_files. Standard library only.
"""
import argparse
import http.client
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


def pct(xs, q):
    if not xs:
        return None
    s = sorted(xs)
    i = min(len(s) - 1, max(0, int(round(q / 100 * (len(s) - 1)))))
    return s[i]


def wait_ready(host, port, path, timeout_s, proc=None):
    end = time.time() + timeout_s
    while time.time() < end:
        if proc is not None and proc.poll() is not None:
            sys.exit(f"bench_http: the server exited with code {proc.returncode} before it was ready")
        try:
            c = http.client.HTTPConnection(host, port, timeout=2)
            c.request("GET", path)
            if c.getresponse().status == 200:
                return
        except OSError:
            pass
        time.sleep(1)
    sys.exit(f"bench_http: {path} did not answer 200 within {timeout_s} s")


def one(host, port, path, body, headers):
    t0 = time.perf_counter()
    try:
        c = http.client.HTTPConnection(host, port, timeout=60)
        c.request("POST", path, body=body, headers=headers)
        r = c.getresponse()
        r.read()
        ok = 200 <= r.status < 300
    except OSError:
        ok = False
    return (time.perf_counter() - t0) * 1000, ok


def trial(a, body, n):
    lat, errs, lock, idx = [], [0], threading.Lock(), [0]
    headers = {"Content-Type": a.content_type}

    def worker():
        while True:
            with lock:
                if idx[0] >= n:
                    return
                idx[0] += 1
            ms, ok = one(a.host, a.port, a.path, body, headers)
            with lock:
                (lat.append(ms) if ok else None)
                errs[0] += 0 if ok else 1

    t0 = time.perf_counter()
    ts = [threading.Thread(target=worker) for _ in range(a.concurrency)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wall = time.perf_counter() - t0
    return {"latency_ms_p50": pct(lat, 50), "latency_ms_p95": pct(lat, 95), "latency_ms_p99": pct(lat, 99),
            "throughput_rps": len(lat) / wall if wall else 0.0, "error_rate": errs[0] / n if n else 0.0}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--launch", help="server command to start and stop (omit with --external)")
    p.add_argument("--external", action="store_true", help="use a server that is already running")
    p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, required=True)
    p.add_argument("--health", default="/"); p.add_argument("--path", required=True)
    p.add_argument("--body", required=True, help="file holding one request body")
    p.add_argument("--content-type", default="application/json")
    p.add_argument("--concurrency", type=int, default=8); p.add_argument("--requests", type=int, default=400)
    p.add_argument("--trials", type=int, default=5); p.add_argument("--warmup", type=int, default=50)
    p.add_argument("--ready-timeout", type=int, default=600); p.add_argument("--log", default=None)
    a = p.parse_args()
    if not a.launch and not a.external:
        sys.exit("bench_http: give --launch <server command> or --external")
    body = Path(a.body).read_bytes()
    proc = None
    if a.launch:
        log = open(a.log, "ab") if a.log else subprocess.DEVNULL
        proc = subprocess.Popen(shlex.split(a.launch), stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        wait_ready(a.host, a.port, a.health, a.ready_timeout, proc)
        if a.warmup:
            trial(a, body, a.warmup)
        for _ in range(a.trials):
            print(json.dumps(trial(a, body, a.requests)), flush=True)
    finally:
        if proc is not None and proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)


if __name__ == "__main__":
    main()

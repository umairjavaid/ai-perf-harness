#!/usr/bin/env python3
"""A fake multi-node launcher for tests and laptops: N "nodes" x K processes on this machine.

    python3 -m aiperf.fakelaunch --nodes 2 --procs-per-node 2 [--port 29500] -- CMD ...

Each process gets the environment a real launcher sets (RANK, WORLD_SIZE, LOCAL_RANK, LOCAL_WORLD_SIZE, NODE_RANK,
MASTER_ADDR=127.0.0.1, MASTER_PORT) plus AIPERF_FAKE_NODE=node-<i>, so a workload can run a real gloo job on CPU and
a test can make one node slow. Output lines are passed through with the rank set on JSON lines that lack one. The
exit code is the first non-zero exit of any process. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, required=True)
    ap.add_argument("--procs-per-node", type=int, default=1)
    ap.add_argument("--port", type=int, default=29500)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not cmd:
        ap.error("give the command after --")
    world = a.nodes * a.procs_per_node
    procs, lock = [], threading.Lock()

    def pump(p, rank):
        for line in p.stdout:
            s = line.rstrip("\n")
            if s.startswith("{"):
                try:
                    d = json.loads(s)
                    d.setdefault("rank", rank)
                    s = json.dumps(d)
                except ValueError:
                    pass
            with lock:
                print(s, flush=True)

    threads = []
    for node in range(a.nodes):
        for local in range(a.procs_per_node):
            rank = node * a.procs_per_node + local
            env = dict(os.environ, RANK=str(rank), WORLD_SIZE=str(world), LOCAL_RANK=str(local),
                       LOCAL_WORLD_SIZE=str(a.procs_per_node), NODE_RANK=str(node), MASTER_ADDR="127.0.0.1",
                       MASTER_PORT=str(a.port), AIPERF_FAKE_NODE=f"node-{node}")
            p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, text=True)
            procs.append(p)
            t = threading.Thread(target=pump, args=(p, rank), daemon=True)
            t.start()
            threads.append(t)
    codes = [p.wait() for p in procs]
    for t in threads:
        t.join(timeout=5)
    return next((c for c in codes if c), 0)


if __name__ == "__main__":
    sys.exit(main())

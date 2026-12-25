"""One distributed workload across nodes, run through a launcher the user already has. Not yet validated on a cluster.

Declared in .perf/workload.json, because a cluster cannot be detected from the machine the harness runs on:

  "platform": "cluster",
  "cluster": {"launcher": "slurm" | "k8s-job" | "local-fake", "nodes": 2, "procs_per_node": 8, ...}

Launchers:
  slurm       `srun` inside the user's existing allocation (SLURM_JOB_ID must be set); never sbatch or salloc, which
              take new shared resources and are live commands. Memory per node from the recipe's limits.
  k8s-job     renders a Kubernetes Job manifest; applying it is a live change a human approves. Logs are read back.
  local-fake  N fake nodes x K processes on this machine (aiperf.fakelaunch), so the whole path runs on a laptop.

Inventory runs the read-only probe on every node and merges it, flagging the odd node out (another driver, a slower
NIC, fewer GPUs, a hotter GPU). Capture collects per-rank rows: the outcome per trial is the slowest rank, and the run
records the spread between ranks and which rank was slowest. Remote machines are read-only by default; changes to them
go through the live gate like any other.
"""
from __future__ import annotations

import collections
import json
import os
import shlex
import sys
from pathlib import Path

from .base import Platform
from ..state import count, stable_hash

LAUNCHERS = ("slurm", "k8s-job", "local-fake")
SCRIPTS = Path(__file__).resolve().parents[2]
PROBE = ("import json, socket, sys; sys.path.insert(0, {scripts!r}); from aiperf import hwprobe; "
         "d = hwprobe.probe(); d['node'] = __import__('os').environ.get('AIPERF_FAKE_NODE') or socket.gethostname(); "
         "print('AIPERF_NODE ' + json.dumps(d))")


def config(workload: dict) -> dict:
    c = dict(workload["cluster"]) if isinstance(workload.get("cluster"), dict) else {}
    c.setdefault("launcher", "local-fake")
    c["nodes"] = count(c.get("nodes", workload.get("nodes")), 1 if "nodes" not in c else 0)
    c["procs_per_node"] = count(c.get("procs_per_node", 1), 0)
    return c


def config_problems(c: dict, env=None) -> list:
    env = os.environ if env is None else env
    p = []
    if c.get("launcher") not in LAUNCHERS:
        p.append(f"cluster.launcher must be one of {', '.join(LAUNCHERS)}")
    if int(c.get("nodes") or 0) < 1 or int(c.get("procs_per_node") or 0) < 1:
        p.append("cluster.nodes and cluster.procs_per_node must be at least 1")
    if c.get("launcher") == "slurm" and not env.get("SLURM_JOB_ID"):
        p.append("the slurm launcher runs inside your own allocation: start one yourself (salloc or an sbatch script) and run "
                 "perfctl from inside it; perfctl never requests nodes")
    return p


# ---------------------------------------------------------------------------------------------- inventory merge
def fingerprint(inv: dict) -> dict:
    """What must match across nodes for a fair distributed measurement."""
    nv = inv.get("nvidia") or {}
    gpus = nv.get("gpus") or []
    nics = [n for n in (inv.get("network") or {}).get("nics", []) if not n.get("virtual")]
    temps = [float(g["temperature.gpu"]) for g in gpus if str(g.get("temperature.gpu", "")).replace(".", "", 1).isdigit()]
    return {"node": inv.get("node") or (inv.get("host") or {}).get("hostname"),
            "accelerator": (inv.get("accelerator") or {}).get("kind"),
            "devices": int((inv.get("accelerator") or {}).get("count") or 0),
            "gpu_model": gpus[0].get("name") if gpus else None,
            "driver": gpus[0].get("driver_version") if gpus else None,
            "cuda": nv.get("driver_cuda"),
            "kernel": (inv.get("host") or {}).get("kernel"),
            "nic_speed_mbps": max((n.get("speed_mbps") or 0 for n in nics), default=0) or None,
            "rdma_devices": len((inv.get("network") or {}).get("rdma_devices") or []),
            "cpu_model": (inv.get("cpu") or {}).get("model"),
            "gpu_temp_max_c": max(temps) if temps else None}


MATCH_KEYS = (("devices", "block", "a different number of accelerators"), ("gpu_model", "block", "a different GPU model"),
              ("driver", "warn", "a different driver"), ("cuda", "warn", "a different CUDA version"),
              ("kernel", "warn", "a different OS kernel"), ("nic_speed_mbps", "warn", "a different NIC speed"),
              ("rdma_devices", "warn", "a different number of RDMA devices"), ("cpu_model", "warn", "a different CPU"))


def merge(invs: list) -> dict:
    """Merge per-node inventories: majority values, the nodes that differ, and one fingerprint for the node set."""
    fps = [fingerprint(i) for i in invs]
    findings = []
    for key, severity, what in MATCH_KEYS:
        values = collections.Counter(json.dumps(f[key]) for f in fps)
        if len(values) < 2:
            continue
        top = values.most_common(2)
        if len(top) > 1 and top[0][1] == top[1][1]:  # no majority (for example two nodes): name every node's value
            per = ", ".join(f"{f['node']}: {f[key]}" for f in fps)
            findings.append({"code": f"NODE_MISMATCH_{key.upper()}", "severity": severity, "node": None,
                             "message": f"nodes have {what.replace('a different', 'different')}s ({per}) and no majority says which is right"})
            continue
        major = json.loads(top[0][0])
        for f in fps:
            if f[key] != major:
                findings.append({"code": f"NODE_MISMATCH_{key.upper()}", "severity": severity, "node": f["node"],
                                 "message": f"node {f['node']} has {what}: {f[key]} (most nodes: {major})"})
    temps = sorted(f["gpu_temp_max_c"] for f in fps if f["gpu_temp_max_c"] is not None)
    if len(temps) >= 3:
        median = temps[len(temps) // 2]
        for f in fps:
            if f["gpu_temp_max_c"] is not None and f["gpu_temp_max_c"] >= median + 10:
                findings.append({"code": "NODE_HOT", "severity": "warn", "node": f["node"],
                                 "message": f"node {f['node']} GPUs run at {f['gpu_temp_max_c']:.0f} C, {f['gpu_temp_max_c'] - median:.0f} C above "
                                            "the median node: a thermal straggler candidate"})
    accs = {f["accelerator"] for f in fps}
    statuses = {(i.get("accelerator") or {}).get("status") for i in invs}
    status = ("usable" if statuses == {"usable"} else "none" if statuses <= {"none", None} else "mixed") if len(accs) <= 1 else "mixed"
    stable = [{k: v for k, v in f.items() if k != "gpu_temp_max_c"} for f in fps]
    return {"schema": "aiperf.cluster/1", "nodes": fps, "findings": findings,
            "accelerator": {"status": status if invs else "none",
                            "kind": accs.pop() if len(accs) == 1 else "mixed", "count": sum(f["devices"] for f in fps),
                            "nodes": len(fps)},
            "fingerprint": stable_hash(sorted(stable, key=lambda f: str(f["node"])))}


def parse_probe_lines(text: str) -> list:
    out = []
    for line in (text or "").splitlines():
        if line.startswith("AIPERF_NODE "):
            try:
                out.append(json.loads(line[len("AIPERF_NODE "):]))
            except ValueError:
                pass
    return out


# ---------------------------------------------------------------------------------------------- per-rank capture
def aggregate_ranks(rows: list, okey: str, lower_is_better: bool = True) -> dict | None:
    """Rows with a 'rank' field: per trial, the job is as slow as its slowest rank. None when rows carry no ranks."""
    ranked = [r for r in rows if isinstance(r, dict) and "rank" in r and r.get(okey) is not None]
    if not ranked:
        return None
    by_rank = collections.defaultdict(list)
    for r in ranked:
        by_rank[int(r["rank"])].append(float(r[okey]))
    trials = min(len(v) for v in by_rank.values())
    worst = max if lower_is_better else min
    values = [worst(by_rank[k][t] for k in by_rank) for t in range(trials)]
    med = {k: sorted(v)[len(v) // 2] for k, v in by_rank.items()}
    slowest = (max if lower_is_better else min)(med, key=med.get)
    lo, hi = min(med.values()), max(med.values())
    centre = sorted(med.values())[len(med) // 2] or 1.0
    nodes = {}
    for r in ranked:
        if r.get("node") is not None:
            nodes[int(r["rank"])] = r["node"]
    return {"values": values, "ranks": len(by_rank), "rank_medians": {str(k): round(v, 4) for k, v in sorted(med.items())},
            "slowest_rank": slowest, "slowest_node": nodes.get(slowest), "rank_spread_pct": round((hi - lo) / centre * 100, 2),
            "trials": trials, "dropped_rows": sum(len(v) - trials for v in by_rank.values())}


def parse_nccl_debug(text: str) -> dict:
    """Which transport each host's NCCL channels use, from NCCL_DEBUG=INFO logs, and the hosts on a slower path.

    Lines look like `host:pid:tid [rank] NCCL INFO Channel 00/0 : 0[0] -> 8[0] [send] via NET/IB/0` or `via NET/Socket/0`
    or `via P2P/IPC`. A host whose inter-node channels use Socket while the others use IB is the usual straggler."""
    import re
    per = collections.defaultdict(collections.Counter)
    for line in (text or "").splitlines():
        m = re.match(r"^(\S+?):\d+:\d+\s.*NCCL INFO .* via (NET/\w+|P2P/\w+|SHM\S*)", line)
        if m:
            per[m.group(1)][m.group(2).split("/")[0] + "/" + m.group(2).split("/")[1]] += 1
    net = {h: sorted(k for k in c if k.startswith("NET/")) for h, c in per.items()}
    fast = {h for h, k in net.items() if "NET/IB" in k}
    slow = sorted(h for h, k in net.items() if "NET/Socket" in k and fast and h not in fast)
    return {"hosts": {h: dict(c) for h, c in sorted(per.items())}, "socket_hosts_among_ib": slow}


# ---------------------------------------------------------------------------------------------- the adapter
class Cluster(Platform):
    name = "cluster"
    summary = "one distributed workload across nodes, through srun in your allocation, a Kubernetes Job, or fake local nodes"
    status = "implemented"
    remote = True
    roster_facts = ("multi_node",)
    profilers = ("nsys", "torch-profiler", "py-spy")
    recipe_kinds = ("train", "script")
    risky_commands = (
        (r"\b(sbatch|salloc)\b\s+\S", "cluster", "new Slurm allocation (takes shared nodes)"),
        (r"\bscancel\b\s+\S", "cluster", "cancelling Slurm jobs"),
        (r"\b(pdsh|pssh|parallel-ssh|clush|pdcp)\b\s+\S", "cluster", "command on many hosts at once"),
        (r"\bansible(-playbook)?\b\s+\S", "cluster", "configuration change across hosts (Ansible)"),
        # the live gate judges each simple command alone, so a loop shows up as its `do ssh ...` part
        (r"^\s*do\s+(\S+=\S*\s+|timeout\s+\S+\s+|sudo\s+)*(ssh|scp)\b", "cluster", "loop over hosts with ssh"),
        (r"\bxargs\b.*\bssh\b", "cluster", "loop over hosts with ssh"),
    )

    def __init__(self, runner=None, cfg: dict | None = None):
        super().__init__(runner=runner)
        self.cfg = cfg or {"launcher": "local-fake", "nodes": 1, "procs_per_node": 1}

    @classmethod
    def detect(cls, inv):
        return (inv.get("cluster") or {}).get("accelerator", {}).get("nodes", 0) > 1

    # -- launching
    def launch_argv(self, cmd: list, budget: dict | None = None) -> list:
        c, budget = self.cfg, budget or {}
        n, k = int(c["nodes"]), int(c["procs_per_node"])
        if c["launcher"] == "local-fake":
            return [sys.executable, "-m", "aiperf.fakelaunch", "--nodes", str(n), "--procs-per-node", str(k),
                    "--port", str(c.get("port", 29500)), "--", *cmd]
        if c["launcher"] == "slurm":
            mem = budget.get("declared_memory_gb")
            argv = ["srun", f"--nodes={n}", f"--ntasks-per-node={k}", "--kill-on-bad-exit=1", "--label"]
            if mem:
                argv.append(f"--mem={int(float(mem) * 1024)}M")
            return argv + list(cmd)
        raise ValueError("the k8s-job launcher renders a manifest for a human to apply (perfctl cluster manifest); it does not run commands")

    def manifest(self, cmd: list, image: str, name: str = "aiperf-capture") -> dict:
        """A Kubernetes Job (indexed, one pod per node) running the recipe command. Applying it needs a human approval."""
        c = self.cfg
        return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "labels": {"app.kubernetes.io/managed-by": "aiperf"}},
                "spec": {"completionMode": "Indexed", "completions": int(c["nodes"]), "parallelism": int(c["nodes"]), "backoffLimit": 0,
                         "template": {"spec": {"restartPolicy": "Never", "subdomain": name,
                                               "containers": [{"name": "workload", "image": image, "command": list(cmd),
                                                               "env": [{"name": "NNODES", "value": str(c["nodes"])},
                                                                       {"name": "NPROC_PER_NODE", "value": str(c["procs_per_node"])}],
                                                               "resources": {"limits": {"nvidia.com/gpu": int(c["procs_per_node"])}}}]}}}}

    def run(self, cmd, budget, **kw):
        from .. import guard, jobenv
        if budget.get("cluster"):
            self.cfg = budget["cluster"]
        env = dict(kw.pop("env", None) or jobenv.build())
        if "SSH_AUTH_SOCK" in os.environ:  # for the launcher (ssh, mpirun), which signs in to the nodes
            env.setdefault("SSH_AUTH_SOCK", os.environ["SSH_AUTH_SOCK"])
        env["PYTHONPATH"] = str(SCRIPTS) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return guard.run(self.launch_argv(cmd, budget), budget, env=env, **kw)

    # -- inventory
    def probe_argv(self) -> list:
        return self.launch_argv([sys.executable, "-c", PROBE.format(scripts=str(SCRIPTS))]) if self.cfg["launcher"] != "slurm" else \
            ["srun", f"--nodes={self.cfg['nodes']}", "--ntasks-per-node=1", sys.executable, "-c", PROBE.format(scripts=str(SCRIPTS))]

    def inventory(self):
        if self.cfg["launcher"] == "k8s-job":
            return {"usable": False, "devices": [], "note": "k8s-job: run the probe inside the Job (perfctl cluster manifest) and read its logs"}
        if self.runner is not None:
            text = self.runner(self.probe_argv(), timeout=300)
        else:
            import subprocess
            env = dict(os.environ, PYTHONPATH=str(SCRIPTS))
            # One cluster probe per fake node: each process names itself, so give each its own node name.
            if self.cfg["launcher"] == "local-fake":
                cmd = [sys.executable, "-m", "aiperf.fakelaunch", "--nodes", str(self.cfg["nodes"]), "--procs-per-node", "1", "--",
                       sys.executable, "-c", PROBE.format(scripts=str(SCRIPTS))]
            else:
                cmd = self.probe_argv()
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env)
            text = r.stdout
        invs = parse_probe_lines(text or "")
        for node, over in (self.cfg.get("fake_overrides") or {}).items():  # local-fake only: simulate an odd node
            if self.cfg["launcher"] == "local-fake":
                for inv in invs:
                    if inv.get("node") == node:
                        _apply(inv, over)
        merged = merge(invs)
        devices = [{"index": i, "name": f["node"], "memory_total_mib": None} for i, f in enumerate(merged["nodes"])]
        return dict(merged, usable=bool(invs), devices=devices)

    def devices(self, inv):
        return [{"index": i, "name": f["node"], "memory_total_mib": None} for i, f in enumerate((inv.get("cluster") or {}).get("nodes") or [])]


def _apply(inv: dict, over: dict) -> None:
    """Dotted overrides for fake nodes, e.g. {"network.nics.0.speed_mbps": 100000, "nvidia.gpus.0.driver_version": "535"}."""
    for path, value in over.items():
        node = inv
        parts = path.split(".")
        for p in parts[:-1]:
            node = node[int(p)] if isinstance(node, list) else node.setdefault(p, {})
        last = parts[-1]
        if isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value

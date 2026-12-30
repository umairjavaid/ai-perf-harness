#!/usr/bin/env python3
"""Walk through a mission end to end with SYNTHETIC numbers, so you can see what each stage writes
and how perfctl judges, ratchets and stops. Nothing here touches a GPU.

  python3 examples/demo_mission.py            # runs in a temp dir and prints each step
  python3 examples/demo_mission.py --keep DIR # keep the resulting .perf/ in DIR to inspect
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERFCTL = [sys.executable, str(ROOT / "scripts" / "perfctl.py")]


def sh(perf, *args):
    r = subprocess.run(PERFCTL + ["--perf-dir", str(perf), *args], capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip()


def breakdown(perf, n, attributed, items):
    """Every share cites the tool that measured it and a report on disk (synthetic here)."""
    for i in items:
        tool = "ncu" if "ceiling_fraction" in i else "nsys"
        i.update(source_tool=tool, evidence_file=f"profiles/{n:03d}-{tool}.txt")
        (perf / "profiles").mkdir(parents=True, exist_ok=True)
        (perf / i["evidence_file"]).write_text(f"synthetic {tool} report for the demo\n")
    put(perf / f"breakdowns/{n:03d}.json", {"iteration": n, "attributed_share": attributed, "items": items})


def put(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2))


LOADER_FIRST = "attention is larger (27%), but it needs a rewrite of the model; the loader is a setting"


def contract(n, key, summary, bottleneck, regime, share, mech, pred_after, low, high, owner, why_first=None):
    return {"iteration": n, "owner_agent": owner,
            "bottleneck": dict({"name": bottleneck, "regime": regime, "share": share}, **({"why_not_top": why_first} if why_first else {})),
            "hypothesis": summary, "change": {"key": key, "summary": summary},
            "outcome_metric": {"name": "step_time_ms", "direction": "lower", "unit": "ms"},
            "mechanism_metric": {"name": mech, "direction": "increase" if "bw" in mech or "util" in mech else "decrease", "predicted_after": pred_after},
            "predicted_effect": {"outcome_gain_pct_low": low, "outcome_gain_pct_high": high},
            "guards": [{"name": "peak_mem_gb", "kind": "max", "limit": 76}, {"name": "loss_step_500", "kind": "max", "limit": 2.33}],
            "recipe": {"hash": "demo-recipe", "trials": 5, "warmup": 5},
            "acceptance_bar": {"noise_multiple": 2}, "rollback": "git checkout last-known-good env and config"}


def run(values, mech, mem=70.2, loss=2.31):
    return {"recipe_hash": "demo-recipe", "outcome": {"metric": "step_time_ms", "unit": "ms", "values": values},
            "mechanism": mech, "guards": {"peak_mem_gb": mem, "loss_step_500": loss}, "gpu_hours": 0.6}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep")
    a = ap.parse_args()
    tmp = Path(a.keep) if a.keep else Path(tempfile.mkdtemp())
    perf = tmp / ".perf"
    print(f"# demo mission in {tmp} (synthetic numbers)\n")

    print("## init + confirmed SLO: step time <= 72 ms on 16x H100, loss unchanged")
    sh(perf, "init", "--title", "Llama-8B pretraining step time", "--mode", "full")
    m = json.loads((perf / "mission.json").read_text())
    m.update(status="active", persona="ai_engineer", task_type="speed_up_training")
    m["slo"] = {"outcome_metric": "step_time_ms", "direction": "lower", "target": 72, "unit": "ms"}
    m["guards"] = [{"name": "peak_mem_gb", "kind": "max", "limit": 76}, {"name": "loss_step_500", "kind": "max", "limit": 2.33, "checks_answer": True}]
    m["budget"] = {"max_iterations": 8, "max_gpu_hours": 20, "deadline": None}
    m["thresholds"]["required_delegations"] = []  # synthetic demo: no agents run, so skip the delegation check
    put(perf / "mission.json", m)
    sh(perf, "confirm-slo", "--by", "demo-user")  # a human-only step in a real mission
    put(perf / "workload.json", {"hardware": "2 nodes x 8 H100 SXM, 4x400G IB per node", "driver": "560.35", "cuda": "12.6",
                                  "nccl": "2.23", "framework": "torch 2.7", "model": "llama-8b bf16", "workload": "gbs 512 seq 4096",
                                  "gpus": 16, "nodes": 2, "task": "training"})  # the cluster the job runs on, not this host

    print("\n## study the machine first (this host's real inventory; the workload numbers below are synthetic)")
    print("\n".join(l for l in sh(perf, "inventory").splitlines() if l.startswith(("cpu", "memory", "accel"))))

    print("\n## baseline")
    put(perf / "runs/base.json", run([101.2, 100.8, 100.9, 101.5, 100.7], {}))
    b = json.loads(sh(perf, "baseline", "set", "--run", str(perf / "runs/base.json")))
    print(f"baseline {b['median']} ms, noise {b['noise_pct']:.2f}%")

    print("\n## iteration 1: profile -> exposed all-reduce 38%")
    breakdown(perf, 1, 0.93, [
        {"name": "exposed allreduce", "regime": "communication_bound", "share": 0.38, "effort": 2},
        {"name": "dataloader wait", "regime": "io_bound", "share": 0.12, "effort": 1},
        {"name": "attention", "regime": "memory_bound", "share": 0.21, "effort": 4, "ceiling_fraction": 0.62}])
    print(sh(perf, "rank", str(perf / "breakdowns/001.json")))
    put(perf / "contracts/001.json", contract(1, "nccl.ib_hca=mlx5_0-3", "inter-node traffic on TCP sockets; pin NCCL to the IB HCAs",
                                             "exposed allreduce", "communication_bound", 0.38, "busbw_gbs", 40, 15, 25, "collectives-network"))
    print(sh(perf, "contract", "check", str(perf / "contracts/001.json")))
    put(perf / "runs/001-before.json", run([101.0, 100.6, 101.3, 100.9, 101.1], {"busbw_gbs": 11.2}))
    put(perf / "runs/001-after.json", run([79.4, 79.9, 79.1, 79.6, 79.5], {"busbw_gbs": 44.8}))
    v = json.loads(sh(perf, "verdict", "--contract", str(perf / "contracts/001.json"), "--before", str(perf / "runs/001-before.json"), "--after", str(perf / "runs/001-after.json")))
    print(f"verdict: {v['verdict']} ({v['reason']}), gain {v['outcome']['gain_pct']:.1f}%")

    print("\n## iteration 2: data loader workers (reject: neither moved)")
    breakdown(perf, 2, 0.92, [
        {"name": "dataloader wait", "regime": "io_bound", "share": 0.15, "effort": 1},
        {"name": "attention", "regime": "memory_bound", "share": 0.27, "effort": 4, "ceiling_fraction": 0.62}])
    put(perf / "contracts/002.json", contract(2, "dataloader.num_workers=12", "loader starved; raise workers 4 -> 12",
                                             "dataloader wait", "io_bound", 0.15, "gpu_idle_ms", 3, 8, 14, "data-pipeline", LOADER_FIRST))
    put(perf / "runs/002-before.json", run([79.5, 79.8, 79.2, 79.6, 79.4], {"gpu_idle_ms": 11.9}))
    put(perf / "runs/002-after.json", run([79.3, 79.9, 79.4, 79.5, 79.7], {"gpu_idle_ms": 11.6}))
    v = json.loads(sh(perf, "verdict", "--contract", str(perf / "contracts/002.json"), "--before", str(perf / "runs/002-before.json"), "--after", str(perf / "runs/002-after.json")))
    print(f"verdict: {v['verdict']} ({v['reason']})")
    put(perf / "contracts/003.json", contract(3, "dataloader.num_workers=12", "retry the same idea", "dataloader wait", "io_bound", 0.15, "gpu_idle_ms", 3, 8, 14, "data-pipeline"))
    print("retrying the same change ->", json.loads(sh(perf, "contract", "check", str(perf / "contracts/003.json")))["errors"][0][:90], "...")
    (perf / "contracts/003.json").unlink()

    print("\n## iteration 3: GPU-side decode with DALI (accept)")
    breakdown(perf, 3, 0.92, [  # profiled again before the next change: the loader stall is still the cause to fix
        {"name": "dataloader wait", "regime": "io_bound", "share": 0.15, "effort": 2},
        {"name": "attention", "regime": "memory_bound", "share": 0.27, "effort": 4, "ceiling_fraction": 0.62}])
    put(perf / "contracts/003.json", contract(3, "dataloader.decode=dali-gpu", "JPEG decode on CPU is the stall; move decode to GPU with DALI",
                                             "dataloader wait", "io_bound", 0.15, "gpu_idle_ms", 2, 8, 14, "data-pipeline", LOADER_FIRST))
    put(perf / "runs/003-before.json", run([79.4, 79.7, 79.3, 79.6, 79.5], {"gpu_idle_ms": 11.8}))
    put(perf / "runs/003-after.json", run([70.9, 71.3, 70.8, 71.1, 71.0], {"gpu_idle_ms": 1.9}, mem=71.0))
    v = json.loads(sh(perf, "verdict", "--contract", str(perf / "contracts/003.json"), "--before", str(perf / "runs/003-before.json"), "--after", str(perf / "runs/003-after.json")))
    print(f"verdict: {v['verdict']}, gain {v['outcome']['gain_pct']:.1f}%")

    print("\n## confirm the target with a repeated run of the baseline recipe")
    put(perf / "runs/confirm-1.json", run([71.2, 70.8, 71.0, 71.3, 70.9], {}, mem=71.0))
    c = json.loads(sh(perf, "confirm", "--run", str(perf / "runs/confirm-1.json")))
    print(f"confirming run median {c['median']} ms, meets target: {c['meets_target']}")

    print("\n## after profile of the shipped deployment")
    breakdown(perf, 4, 0.9, [
        {"name": "attention", "regime": "memory_bound", "share": 0.31, "effort": 4, "ceiling_fraction": 0.62},
        {"name": "dataloader wait", "regime": "io_bound", "share": 0.02, "effort": 2}])
    print("dataloader wait 15% -> 2% of step time; attention is now the top share (31%)")

    print("\n## stop check")
    sc = json.loads(sh(perf, "stop-check"))
    for f in sc["fired"]:
        print(f"- {f['rule']}: {f['detail']}")
    print("\n## status\n" + sh(perf, "status"))


if __name__ == "__main__":
    main()

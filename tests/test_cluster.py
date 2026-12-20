"""Multi-node measurement through the cluster adapter, on fake local nodes (no cluster needed). Not yet validated on a
real cluster."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from aiperf import livecheck, platforms, preflight  # noqa: E402
from aiperf.platforms import cluster  # noqa: E402
from aiperf.state import Mission  # noqa: E402
from helpers import Project, perfctl, write  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "platforms" / "cluster"


def node(name, driver="560.35", nic=400000, gpus=8, temp="45"):
    return {"node": name, "host": {"hostname": name, "kernel": "6.8"}, "accelerator": {"status": "usable", "kind": "nvidia", "count": gpus},
            "nvidia": {"driver_cuda": "12.6", "gpus": [{"name": "H100", "driver_version": driver, "temperature.gpu": temp}] * gpus},
            "network": {"nics": [{"name": "ib0", "speed_mbps": nic, "virtual": False}], "rdma_devices": ["mlx5_0"]},
            "cpu": {"model": "Xeon"}}


class MergeTest(unittest.TestCase):
    def test_odd_node_out(self):
        m = cluster.merge([node("n0"), node("n1"), node("n2"), node("n3", driver="535.1", nic=100000, temp="71")])
        codes = {(f["code"], f["node"]) for f in m["findings"]}
        self.assertIn(("NODE_MISMATCH_DRIVER", "n3"), codes)
        self.assertIn(("NODE_MISMATCH_NIC_SPEED_MBPS", "n3"), codes)
        self.assertIn(("NODE_HOT", "n3"), codes)
        self.assertEqual(m["accelerator"], {"status": "usable", "kind": "nvidia", "count": 32, "nodes": 4})

    def test_missing_gpus_block(self):
        m = cluster.merge([node("n0"), node("n1"), node("n2", gpus=7)])
        self.assertTrue(any(f["severity"] == "block" and f["node"] == "n2" for f in m["findings"]))

    def test_fingerprint_ignores_order_and_temperature(self):
        a = cluster.merge([node("n0"), node("n1", temp="60")])["fingerprint"]
        b = cluster.merge([node("n1", temp="40"), node("n0")])["fingerprint"]
        self.assertEqual(a, b)
        self.assertNotEqual(a, cluster.merge([node("n0"), node("n1", driver="535")])["fingerprint"])

    def test_two_nodes_without_a_majority_name_both(self):
        m = cluster.merge([node("n0"), node("n1", nic=100000)])
        f = next(f for f in m["findings"] if f["code"] == "NODE_MISMATCH_NIC_SPEED_MBPS")
        self.assertIsNone(f["node"])
        self.assertIn("n0", f["message"])
        self.assertIn("n1", f["message"])


class RanksTest(unittest.TestCase):
    def test_slowest_rank_bounds_each_trial(self):
        rows = [{"rank": r, "t": 100 + (30 if r == 3 else 0) + i, "node": f"node-{r // 2}"} for r in range(4) for i in range(3)]
        agg = cluster.aggregate_ranks(rows, "t")
        self.assertEqual(agg["values"], [130, 131, 132])
        self.assertEqual((agg["slowest_rank"], agg["slowest_node"]), (3, "node-1"))
        self.assertGreater(agg["rank_spread_pct"], 25)

    def test_higher_is_better_takes_the_lowest_rank(self):
        rows = [{"rank": r, "tok_s": 1000 - (200 if r == 1 else 0)} for r in range(2)]
        self.assertEqual(cluster.aggregate_ranks(rows, "tok_s", lower_is_better=False)["values"], [800.0])

    def test_rows_without_ranks_are_left_alone(self):
        self.assertIsNone(cluster.aggregate_ranks([{"t": 1}], "t"))


class NcclLogTest(unittest.TestCase):
    def test_finds_the_host_on_the_socket_path(self):
        res = cluster.parse_nccl_debug((FIX / "nccl-debug.log").read_text())
        self.assertEqual(res["socket_hosts_among_ib"], ["node-c"])
        self.assertEqual(res["hosts"]["node-a"]["P2P/IPC"], 1)


class LauncherTest(unittest.TestCase):
    def test_slurm_runs_only_inside_an_allocation(self):
        cfg = {"launcher": "slurm", "nodes": 2, "procs_per_node": 8}
        self.assertTrue(cluster.config_problems(cfg, env={}))
        self.assertEqual(cluster.config_problems(cfg, env={"SLURM_JOB_ID": "42"}), [])
        argv = platforms.get("cluster", cfg=cfg).launch_argv(["python3", "train.py"], {"declared_memory_gb": 2})
        self.assertEqual(argv[:3], ["srun", "--nodes=2", "--ntasks-per-node=8"])
        self.assertIn("--mem=2048M", argv)

    def test_k8s_manifest_is_rendered_not_applied(self):
        p = platforms.get("cluster", cfg={"launcher": "k8s-job", "nodes": 4, "procs_per_node": 8})
        doc = p.manifest(["python3", "train.py"], "img:1")
        self.assertEqual(doc["spec"]["completions"], 4)
        with self.assertRaises(ValueError):
            p.launch_argv(["python3", "train.py"])

    def test_multi_host_changes_are_live(self):
        for c in ("sbatch job.sh", "scancel 1234", "pdsh -w n[1-4] uptime", "for h in a b; do ssh $h reboot; done"):
            self.assertEqual(livecheck.classify(c)["class"], "live", c)
        self.assertEqual(livecheck.classify("squeue -u me")["class"], "observe_or_sandbox")


WORK = '''import json, os
slow = os.environ.get("AIPERF_FAKE_NODE") == "node-1"
for t in range(5):
    print(json.dumps({"step_time_ms": 100.0 + (30.0 if slow else 0.0) + t * 0.1, "node": os.environ["AIPERF_FAKE_NODE"]}))
'''


class FakeNodesEndToEndTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        write(self.p.perf / "workload.json", {"platform": "cluster", "nodes": 2, "gpus": 0, "cluster": {
            "launcher": "local-fake", "nodes": 2, "procs_per_node": 2,
            "fake_overrides": {"node-1": {"nvidia.driver_cuda": "12.2"}}}})
        (self.p.dir / "work.py").write_text(WORK)
        write(self.p.dir / "recipe.json", {"device": "cpu", "limits": {"memory_gb": 0.5}, "command": [sys.executable, "work.py"], "cwd": ".",
                                           "outcome_metric": "step_time_ms", "parse": {"outcome": "step_time_ms"}})

    def test_capture_needs_the_cluster_inventory(self):
        r = perfctl(self.p.perf, "capture", "--recipe", str(self.p.dir / "recipe.json"), "--out", str(self.p.perf / "runs/a.json"), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inventory --cluster", r.stderr)

    def test_inventory_then_capture_on_fake_nodes(self):
        inv = json.loads(perfctl(self.p.perf, "--json", "inventory", "--cluster").stdout)
        self.assertEqual(len(inv["nodes"]), 2)
        self.assertTrue(any(f["code"] == "NODE_MISMATCH_CUDA" for f in inv["findings"]))
        self.assertEqual(json.loads(perfctl(self.p.perf, "--json", "platform").stdout)["active"], "cluster")
        perfctl(self.p.perf, "capture", "--recipe", str(self.p.dir / "recipe.json"), "--out", str(self.p.perf / "runs/a.json"))
        run = json.loads((self.p.perf / "runs/a.json").read_text())
        self.assertEqual(run["outcome"]["values"], [130.0, 130.1, 130.2, 130.3, 130.4])
        self.assertEqual(run["ranks"]["ranks"], 4)
        self.assertEqual(run["ranks"]["slowest_node"], "node-1")
        self.assertEqual(run["cluster_fingerprint"], inv["fingerprint"])
        self.assertGreater(run["mechanism"]["rank_spread_pct"], 20)

    def test_preflight_refuses_a_node_count_mismatch(self):
        perfctl(self.p.perf, "inventory", "--cluster")
        w = json.loads((self.p.perf / "workload.json").read_text())
        w["cluster"]["nodes"] = 3
        write(self.p.perf / "workload.json", w)
        res = preflight.check(Mission(self.p.perf), {"device": "cpu", "limits": {"memory_gb": 0.5}, "command": [sys.executable]})
        self.assertTrue(any("3" in f and "nodes" in f for f in res["failures"]), res["failures"])

    def test_nccl_log_helper(self):
        res = json.loads(perfctl(self.p.perf, "cluster", "nccl-log", str(FIX / "nccl-debug.log")).stdout)
        self.assertEqual(res["socket_hosts_among_ib"], ["node-c"])


if __name__ == "__main__":
    unittest.main()

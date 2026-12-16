import json
import unittest

from helpers import Project, hook, perfctl, write


class TestHooks(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def bash(self, cmd, **env):
        return hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": cmd}}, env)

    def test_live_kubectl_blocked(self):
        r = self.bash("kubectl apply -f deploy.yaml")
        self.assertEqual(r.returncode, 2)
        self.assertIn("live-change gate", r.stderr)

    def test_dry_run_allowed(self):
        self.assertEqual(self.bash("kubectl apply -f deploy.yaml --dry-run=server").returncode, 0)

    def test_observe_allowed(self):
        self.assertEqual(self.bash("nvidia-smi topo -m").returncode, 0)
        self.assertEqual(self.bash("nsys profile -o out python train.py").returncode, 0)

    def test_power_limit_blocked_then_sandbox_host(self):
        self.assertEqual(self.bash("sudo nvidia-smi -pl 500").returncode, 2)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["environment"]["sandbox_host"] = True
        write(self.p.perf / "mission.json", m)
        self.assertEqual(self.bash("sudo nvidia-smi -pl 500").returncode, 0)

    def test_human_approval_unblocks(self):
        perfctl(self.p.perf, "approve", "--iteration", "1", "--command", "kubectl apply -f deploy.yaml", "--by", "human", "--rollback", "kubectl rollout undo")
        self.assertEqual(self.bash("kubectl apply -f deploy.yaml").returncode, 0)
        self.assertEqual(self.bash("kubectl apply -f other.yaml").returncode, 2)

    def test_agent_cannot_approve(self):
        r = self.bash("python3 scripts/perfctl.py approve --iteration 1 --command x --by me --rollback y")
        self.assertEqual(r.returncode, 2)

    def test_ledger_tamper_blocked(self):
        self.assertEqual(self.bash("echo '{}' >> .perf/ledger.jsonl").returncode, 2)

    def test_state_file_write_blocked(self):
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.perf / "baseline.json")}})
        self.assertEqual(r.returncode, 2)

    def test_edit_without_contract_blocked_in_active_mission(self):
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("method gate", r.stderr)
        self.p.contract(1)
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_minimal_profile_skips_contract_gate(self):
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}}, {"AIPERF_HOOK_PROFILE": "minimal"})
        self.assertEqual(r.returncode, 0)

    def test_bad_contract_fed_back(self):
        p = write(self.p.perf / "contracts/001.json", {"iteration": 1, "hypothesis": "x"})
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("contract rejected", r.stderr)

    def test_good_contract_passes(self):
        p = self.p.contract(1)
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_unconfirmed_mission_cannot_be_active(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["confirmed_by_user"] = False
        p = write(self.p.perf / "mission.json", m)
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 2)

    def test_session_start_prints_status(self):
        r = hook("session_start.py", {"cwd": str(self.p.dir)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("AI-perf mission", r.stdout)

    def test_strict_stop_gate(self):
        self.p.contract(1)
        self.assertEqual(hook("stop_gate.py", {"cwd": str(self.p.dir)}).returncode, 0)
        r = hook("stop_gate.py", {"cwd": str(self.p.dir)}, {"AIPERF_HOOK_PROFILE": "strict"})
        self.assertEqual(r.returncode, 2)
        r = hook("stop_gate.py", {"cwd": str(self.p.dir), "stop_hook_active": True}, {"AIPERF_HOOK_PROFILE": "strict"})
        self.assertEqual(r.returncode, 0)

    def test_no_mission_no_gate(self):
        r = hook("pre_bash.py", {"cwd": "/tmp", "tool_input": {"command": "kubectl apply -f x"}})
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()

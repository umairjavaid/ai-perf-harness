"""Audit invariant FLOW: one team-route iteration through the real hooks and perfctl together, with a failure injected at each
stage. The model is simulated: each step is the tool call Claude Code would send, fed to the hook that the client runs."""
from __future__ import annotations

import json
import unittest

from helpers import Project, hook, perfctl, write
from test_audit_delegation import replay


class TeamIteration(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["thresholds"]["required_delegations"] = ["profiling-triage", "diagnosis", "optimization-planner", "verification"]
        self.p.put_mission(m)
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.code = self.p.dir / "train.py"
        self.code.write_text("x = 1\n")

    def edit(self, path):
        return hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_name": "Edit", "tool_input": {"file_path": str(path)}})

    def written(self, rel, doc):
        """Claude writes a hand-off with the Write tool: the edit hook first, then the file, then the post hook."""
        path = self.p.perf / rel
        pre = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_name": "Write", "tool_input": {"file_path": str(path)}})
        if pre.returncode:
            return pre
        write(path, doc)
        return hook("post_write.py", {"cwd": str(self.p.dir), "tool_name": "Write", "tool_input": {"file_path": str(path)}})

    def all_roles(self, empty=None, failed=None):
        for r in ("profiling-triage", "diagnosis", "optimization-planner", "verification"):
            replay(self.p, "agent_model_error" if r == failed else "agent_empty" if r == empty else "agent_answers", r)

    def verdict(self, before, after):
        return perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"), "--before", str(before),
                       "--after", str(after), check=False)

    def runs(self):
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        return b, a

    # --- the model tries to skip a stage ---

    def test_no_change_before_a_contract(self):
        r = self.edit(self.code)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no experiment contract is open", r.stderr)

    def test_no_stop_while_a_contract_waits_for_its_verdict(self):
        self.p.contract(1)
        self.assertEqual(hook("stop_gate.py", {"cwd": str(self.p.dir)}).returncode, 2)

    def test_no_verdict_without_a_profile(self):
        self.p.contract(1)
        (self.p.perf / "breakdowns/001.json").unlink()
        b, a = self.runs()
        self.all_roles()
        self.assertIn("no profile for iteration 1", self.verdict(b, a).stderr)

    # --- the profiler returns evidence that is not evidence ---

    def test_a_share_without_a_measurement_is_refused_when_written(self):
        r = self.written("breakdowns/001.json", {"iteration": 1, "items": [{"name": "allreduce", "share": 0.4, "regime": "communication_bound"}]})
        self.assertEqual(r.returncode, 2)
        self.assertIn("source_tool missing", r.stderr)

    def test_a_breakdown_from_timings_only_is_refused_at_the_verdict(self):
        (self.p.perf / "profiles").mkdir(exist_ok=True)
        (self.p.perf / "profiles/t.txt").write_text("step 1.0 s\n")
        write(self.p.perf / "breakdowns/001.json", {"iteration": 1, "attributed_share": 0.9, "items": [
            {"name": "allreduce", "regime": "communication_bound", "share": 0.38, "source_tool": "benchmark", "evidence_file": "profiles/t.txt"}]})
        self.p.contract(1)
        b, a = self.runs()
        self.all_roles()
        self.assertIn("was not measured by a profiler", self.verdict(b, a).stderr)

    # --- the plan misreads the profile ---

    def test_a_contract_claiming_more_than_was_measured_is_refused_when_written(self):
        self.p.profile(1)
        doc = json.loads(self.p.contract(1).read_text())
        doc["bottleneck"]["share"] = 0.9
        (self.p.perf / "contracts/001.json").unlink()
        r = self.written("contracts/001.json", doc)
        self.assertEqual(r.returncode, 2)
        self.assertIn("bottleneck.share is 0.9", r.stderr)

    # --- an agent does not deliver ---

    def test_an_agent_that_never_answers_blocks_the_verdict(self):
        self.p.contract(1)
        b, a = self.runs()
        self.all_roles(failed="diagnosis")
        res = self.verdict(b, a)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("diagnosis started and has not finished", res.stderr)

    def test_an_agent_with_incomplete_findings_blocks_the_verdict(self):
        self.p.contract(1)
        b, a = self.runs()
        self.all_roles(empty="optimization-planner")
        self.assertIn("optimization-planner finished 1 time(s) without an answer", self.verdict(b, a).stderr)

    # --- and when every stage did its part, the iteration is judged ---

    def test_the_whole_iteration_is_judged_and_the_stop_gate_lets_go(self):
        self.p.contract(1)
        self.assertEqual(self.edit(self.code).returncode, 0, "a contract is open: the change may be made")
        b, a = self.runs()
        self.all_roles()
        res = self.verdict(b, a)
        self.assertEqual(json.loads(res.stdout)["verdict"], "accept", res.stderr)
        self.assertEqual(hook("stop_gate.py", {"cwd": str(self.p.dir), "stop_hook_active": True}).returncode, 0)
        s = json.loads(perfctl(self.p.perf, "delegations", "--all").stdout)["roles"]
        self.assertEqual({r: v["answered"] for r, v in s.items()},
                         {"profiling-triage": 1, "diagnosis": 1, "optimization-planner": 1, "verification": 1})


if __name__ == "__main__":
    unittest.main()

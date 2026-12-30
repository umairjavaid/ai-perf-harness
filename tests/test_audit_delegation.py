"""Audit invariant DELEG: a method role counts for a verdict only when its agent finished with an answer.

The hook payloads come from Claude Code 2.1.358 driven by a stand-in model (tests/client/, no model provider): an agent that
answers, one that ends with nothing to say, and one whose model call fails. Each is replayed through the real hook scripts,
then `perfctl verdict` decides.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from helpers import ROOT, Project, hook, perfctl

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import delegation, roster  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "hooks" / "claude-2.1.358"
SCRIPT = {"PreToolUse": "pre_agent.py", "PostToolUse": "post_agent.py", "SubagentStart": "subagent.py", "SubagentStop": "subagent.py"}


def replay(p: Project, name: str, role: str, answer: str | None = None) -> list:
    """Feed a recorded client sequence through the hooks, as aiperf agent `role`. Returns the exit codes."""
    codes = []
    for line in (FIX / f"{name}.jsonl").read_text().splitlines():
        d = json.loads(line)
        d["cwd"] = str(p.dir)
        if "tool_input" in d:
            d["tool_input"] = dict(d["tool_input"], subagent_type=f"aiperf:{role}", prompt=f"{role}: {d['tool_input'].get('prompt')}")
        if d.get("agent_type"):
            d["agent_type"] = f"aiperf:{role}"
        if d["hook_event_name"] == "SubagentStop" and answer is not None:
            d["last_assistant_message"] = answer
        codes.append(hook(SCRIPT[d["hook_event_name"]], d).returncode)
    return codes


class DelegationEvidenceTest(unittest.TestCase):
    ROLES = ["diagnosis", "verification"]

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["thresholds"]["required_delegations"] = list(self.ROLES)
        self.p.put_mission(m)
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        self.args = ["verdict", "--contract", str(self.p.perf / "contracts/001.json"), "--before", str(b), "--after", str(a)]

    def verdict(self):
        return perfctl(self.p.perf, *self.args, check=False)

    def test_recorded_answers_count(self):
        for r in self.ROLES:
            self.assertEqual(replay(self.p, "agent_answers", r), [0, 0, 0, 0])
        res = self.verdict()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["verdict"], "accept")

    def test_an_agent_whose_model_call_failed_does_not_count(self):
        replay(self.p, "agent_answers", "diagnosis")
        replay(self.p, "agent_model_error", "verification")  # recorded: no SubagentStop at all
        res = self.verdict()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("verification started and has not finished", res.stderr)

    def test_an_empty_answer_is_sent_back_once_and_never_counts(self):
        replay(self.p, "agent_answers", "diagnosis")
        codes = replay(self.p, "agent_empty", "verification")
        self.assertEqual(codes[-1], 2, "the agent is asked once to state its findings")
        res = self.verdict()
        self.assertIn("verification finished 1 time(s) without an answer", res.stderr)

    def test_a_second_empty_stop_is_let_through(self):
        d = {"cwd": str(self.p.dir), "hook_event_name": "SubagentStop", "agent_type": "aiperf:verification", "stop_hook_active": True}
        self.assertEqual(hook("subagent.py", d).returncode, 0, "no loop: the stop hook already sent it back")

    def test_a_request_alone_does_not_count(self):
        for r in self.ROLES:
            self.assertEqual(hook("pre_agent.py", {"cwd": str(self.p.dir), "tool_input": {"subagent_type": f"aiperf:{r}", "prompt": r}}).returncode, 0)
        self.assertIn("was asked for, and the client never reported it", self.verdict().stderr)

    def test_another_plugins_agent_of_the_same_name_does_not_count(self):
        for r in self.ROLES:
            for ev in ("SubagentStart", "SubagentStop"):
                hook("subagent.py", {"cwd": str(self.p.dir), "hook_event_name": ev, "agent_type": f"other:{r}",
                                     "last_assistant_message": "a long and detailed answer from someone else's agent"})
        self.assertIn("diagnosis was not asked for", self.verdict().stderr)

    def finish_at(self, at, ns):
        """Finishes of every role recorded at an exact moment, as subagent.py writes them."""
        from aiperf.state import append_jsonl
        for r in self.ROLES:
            append_jsonl(self.p.perf / "delegations.jsonl", {"phase": "finished", "agent_type": f"aiperf:{r}", "agent_id": r, "at": at,
                                                             "at_ns": ns, "answer_chars": 80})

    def second_iteration(self):
        for r in self.ROLES:
            replay(self.p, "agent_answers", r)
        self.assertEqual(json.loads(perfctl(self.p.perf, *self.args).stdout)["verdict"], "accept")
        v = json.loads((self.p.perf / "verdicts/001.json").read_text())
        self.p.contract(2, key="k2")
        b = self.p.run("b2", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a2", [70, 71, 69.5, 70.2, 70.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        return v, lambda: perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/002.json"), "--before", str(b),
                                  "--after", str(a), check=False)

    def test_work_before_the_last_verdict_is_stale(self):
        v, verdict2 = self.second_iteration()
        self.assertIn("diagnosis was not asked for", verdict2().stderr, "the answers for iteration 1 do not count for iteration 2")

    def test_work_in_the_same_second_counts_by_its_order(self):
        """Times in whole seconds cannot tell work just before the verdict from work just after it; nanoseconds can."""
        v, verdict2 = self.second_iteration()
        self.finish_at(v["judged_at"], v["judged_ns"] - 1)  # finished in the verdict's second, before it: iteration 1's work
        self.assertIn("diagnosis was not asked for", verdict2().stderr)
        self.finish_at(v["judged_at"], v["judged_ns"] + 1)  # the same second, after it: work for iteration 2
        res = verdict2()
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_an_identical_request_that_already_answered_is_refused(self):
        replay(self.p, "agent_answers", "diagnosis")
        again = {"cwd": str(self.p.dir), "tool_input": {"subagent_type": "aiperf:diagnosis", "prompt": "diagnosis: Find the slow part."}}
        r = hook("pre_agent.py", again)
        self.assertEqual(r.returncode, 2)
        self.assertIn("already ran and finished with an answer", r.stderr)
        new = dict(again, tool_input={"subagent_type": "aiperf:diagnosis", "prompt": "diagnosis: why is allreduce slow on node 2?"})
        self.assertEqual(hook("pre_agent.py", new).returncode, 0, "a different question is fine")

    def ask(self, prompt, use=None):
        return hook("pre_agent.py", {"cwd": str(self.p.dir), "tool_use_id": use, "tool_input": {"subagent_type": "aiperf:diagnosis", "prompt": prompt}}).returncode

    def step(self, event, use=None, agent=None):
        d = {"cwd": str(self.p.dir), "hook_event_name": event, "tool_use_id": use, "agent_id": agent, "agent_type": "aiperf:diagnosis",
             "tool_input": {"subagent_type": "aiperf:diagnosis"}, "tool_response": {"status": "async_launched", "agentId": agent}}
        if event == "SubagentStop":
            d["last_assistant_message"] = "the data loader takes 40% of the step, see profiles/001"
        self.assertEqual(hook(SCRIPT[event], d).returncode, 0)

    def test_an_answer_to_another_question_is_not_the_answer(self):
        self.assertEqual((self.ask("X", "u1"), self.ask("Y", "u2")), (0, 0))
        self.step("SubagentStart", agent="a1")  # the client may report the start before the launch
        self.step("PostToolUse", "u1", "a1")
        self.step("SubagentStart", agent="a2")
        self.step("PostToolUse", "u2", "a2")
        self.step("SubagentStop", agent="a2")  # Y is answered; the agent for X failed and never stops
        self.assertEqual(self.ask("X", "u3"), 0)
        self.assertEqual(self.ask("Y", "u4"), 2)

    def test_the_same_question_after_a_new_measurement_is_fine(self):
        from aiperf.state import append_jsonl
        for file in ("captures.jsonl", "voids.jsonl"):
            with self.subTest(file=file):
                use = file[:3]
                self.assertEqual(self.ask(f"judge {file}", use), 0)
                self.step("PostToolUse", use, use)
                self.step("SubagentStop", agent=use)
                self.assertEqual(self.ask(f"judge {file}"), 2)
                append_jsonl(self.p.perf / file, {"iteration": 1, "at": "2099-01-01T00:00:00+00:00"})
                self.assertEqual(self.ask(f"judge {file}"), 0)
                (self.p.perf / file).unlink()

    def test_a_failed_request_may_be_repeated(self):
        replay(self.p, "agent_model_error", "diagnosis")
        again = {"cwd": str(self.p.dir), "tool_input": {"subagent_type": "aiperf:diagnosis", "prompt": "diagnosis: Find the slow part."}}
        self.assertEqual(hook("pre_agent.py", again).returncode, 0)

    def test_the_record_is_shown_per_role(self):
        replay(self.p, "agent_answers", "diagnosis")
        replay(self.p, "agent_empty", "verification")
        s = json.loads(perfctl(self.p.perf, "delegations").stdout)["roles"]
        self.assertEqual((s["diagnosis"]["answered"], s["verification"]["empty"]), (1, 1))
        self.assertGreater(s["diagnosis"]["prompt_chars"], 0)

    def test_records_from_the_old_hook_still_count_as_before(self):
        from aiperf.state import append_jsonl
        for r in self.ROLES:  # what pre_agent.py wrote before this change: no phase
            append_jsonl(self.p.perf / "delegations.jsonl", {"subagent_type": f"aiperf:{r}", "at": "2099-01-01T00:00:00+00:00"})
        res = self.verdict()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("not that it finished or answered", res.stderr)


class DelegationRulesTest(unittest.TestCase):
    known = roster.agent_ids()

    def test_role_names(self):
        self.assertEqual(delegation.role_of("aiperf:diagnosis", self.known), "diagnosis")
        self.assertEqual(delegation.role_of("diagnosis", self.known), "diagnosis")  # a manual install drops the plugin prefix
        self.assertIsNone(delegation.role_of("other:diagnosis", self.known))
        self.assertIsNone(delegation.role_of("general-purpose", self.known))

    def test_a_short_answer_is_not_an_answer(self):
        self.assertFalse(delegation.valid({"phase": "finished", "answer_chars": 5}))
        self.assertTrue(delegation.valid({"phase": "finished", "answer_chars": 200}))
        self.assertFalse(delegation.valid({"phase": "requested", "answer_chars": 200}))


if __name__ == "__main__":
    unittest.main()

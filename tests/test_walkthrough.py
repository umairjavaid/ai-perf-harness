"""A whole quick mission without a model: the commands and files a session produces, each passed through the hooks first.

It walks the path `commands/perf.md` describes, so a step that refuses a careful session, or needs a command nobody
mentions, fails here and not in a paid test session.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import PERFCTL, ROOT, hook, machine_path

sys.path.insert(0, str(ROOT / "scripts"))

SLOW = '''def rest():
    return sum(range(400000))


def main():
    rest()
    seen = []
    for i in range(3000):
        w = (i * 7919) % 6007
        if w not in seen:
            seen.append(w)
    return len(seen)
'''
FAST = SLOW.replace("seen = []", "seen = set()").replace("seen.append(w)", "seen.add(w)")
BENCH = '''import json, time, app
for _ in range(5):
    t = time.perf_counter()
    for _ in range(10):  # long enough that scheduling noise stays small next to the fixed version
        n = app.main()
    print(json.dumps({"wall_seconds": time.perf_counter() - t, "distinct": n}))
'''


class Session:
    """What Claude Code does: hooks around every command, edit and agent call."""

    def __init__(self, case: unittest.TestCase, folder: str):
        self.t, self.dir = case, Path(folder).resolve()
        self.env = {"AIPERF_MEMORY_DIR": str(self.dir / ".memory"), "CLAUDE_PROJECT_DIR": str(self.dir)}
        self.calls, self._asked = 0, 0

    def _hook(self, name, **data):
        return hook(f"{name}.py", dict(data, cwd=str(self.dir), session_id="walk"), self.env)

    def run(self, args, ok=True, human=False, bare=False):
        """`bare`: a check without the answers that most tests are not about: where the work is done, and why no part was timed."""
        if args.startswith("check ") and "--less none" in args and not bare:
            args += "".join(f' {k} "{v}"' for k, v in (("--does", "app.py: the same loops do it"), ("--untimed", "not what this test is about")) if k not in args)
        cmd = f"{sys.executable} {PERFCTL} {args}"
        if not human:
            self.calls += 1
            r = self._hook("pre_bash", tool_input={"command": cmd})
            self.t.assertEqual(r.returncode, 0, f"{args}: {r.stderr}")
        r = subprocess.run(cmd, shell=True, cwd=self.dir, capture_output=True, text=True, env=dict(os.environ, **self.env))
        if ok and "It ran faster, but its first run took" in r.stderr and "; and " not in r.stderr and "--because" not in args:
            # A busy test machine held up that one run, which looks like a stored result: answer the question, as a user would. Any other doubt fails.
            return self.run(f'{args} --because "the machine was busy during the first run"')
        self.t.assertEqual(r.returncode == 0, ok, f"{args}: {r.stdout}\n{r.stderr}")
        if not ok:
            return r.stderr
        return json.loads(r.stdout) if r.stdout.startswith("{") and "\nThe part times of the " not in r.stdout else r.stdout

    def script(self, change):
        """A program that Claude runs and that changes files by itself: the hook sees the command, not the files."""
        self.t.assertEqual(self._hook("pre_bash", tool_input={"command": "python3 convert.py"}).returncode, 0)
        change()

    def write(self, path, doc, refused=False, told=False):
        p = self.dir / path
        r = self._hook("pre_edit", tool_name="Write", tool_input={"file_path": str(p)})
        self.t.assertEqual(r.returncode, 2 if refused else 0, f"{path}: {r.stderr}")
        if refused:
            return r.stderr
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        r = self._hook("post_write", tool_name="Write", tool_input={"file_path": str(p)})
        self.t.assertEqual(r.returncode, 2 if told else 0, f"{path}: {r.stderr}")
        return r.stderr

    def agent(self, name):
        """What the client reports for an agent that runs and answers: the request, its start and its finish."""
        self.t.assertEqual(self._hook("pre_agent", tool_input={"subagent_type": f"aiperf:{name}", "description": "x",
                                                               "prompt": f"{name} for iteration {self._asked}"}).returncode, 0)
        self._asked += 1
        for ev in ("SubagentStart", "SubagentStop"):
            self.t.assertEqual(self._hook("subagent", hook_event_name=ev, agent_type=f"aiperf:{name}", agent_id=f"{name}-{self._asked}",
                                          last_assistant_message=f"{name}: finished, findings are in the files under .perf/").returncode, 0)

    def stop(self):
        return self._hook("stop_gate")

    def read(self, path):
        return json.loads((self.dir / path).read_text())


@unittest.skipUnless(shutil.which("py-spy"), "py-spy is not installed")
class WalkthroughTest(unittest.TestCase):
    def try_change(self, s, n):
        """`perfctl try --judge`, run again when a busy machine made the runs void or the gain unexplained, as /perf says."""
        for _ in range(3):
            res = s.run("try --judge")
            if res["verdict"] not in ("void", "suspicious"):
                return res
        self.fail(f"iteration {n} never got a final verdict: {res}")

    def contract(self, s, n, key, bottleneck):
        s.write(f".perf/work-orders/{n:03d}.json", {
            "iteration": n, "bottleneck": bottleneck["name"], "regime": "compute_bound", "share": bottleneck["share"],
            "confirmed_cause": "membership test on a list", "evidence": ["breakdown"], "owning_division": "3.6", "target_metric": "wall_seconds"})
        s.write(f".perf/proposals/{n:03d}-diagnosis.json", {"iteration": n, "agent": "diagnosis", "proposals": [
            {"change_key": key, "summary": key, "hypothesis": "quadratic", "predicted_outcome_gain_pct": 80, "mechanism_metric": "hot_share",
             "effort": "low", "risk": "low", "reversible": True}]})
        s.agent("optimization-planner")
        doc = {
            "iteration": n, "owner_agent": "diagnosis", "bottleneck": {"name": "main", "regime": "compute_bound", "share": bottleneck["share"]},
            "hypothesis": "membership on a list is quadratic", "change": {"key": key, "summary": key, "files": ["app.py"]},
            "outcome_metric": {"name": "wall_seconds", "direction": "lower", "unit": "s"},
            "mechanism_metric": {"name": "hot_share", "direction": "decrease", "predicted_after": 0.5, "source": "profile"},
            "predicted_effect": {"outcome_gain_pct_low": 50, "outcome_gain_pct_high": 99}, "guards": [{"name": "distinct", "kind": "max_increase", "limit": 0}],
            "recipe": {"hash": s.read(".perf/runs/base.json")["recipe_hash"], "trials": 5, "warmup": 0}, "acceptance_bar": {"noise_multiple": 2},
            "rollback": "restore app.py"}
        # A mechanism metric nobody measures: the contract opens nothing, neither for an edit nor for a run.
        unmeasured = dict(doc, mechanism_metric=dict(doc["mechanism_metric"], source="recipe"))
        self.assertIn("not captured by the recipe", s.write(f".perf/contracts/{n:03d}.json", unmeasured, told=True))
        self.assertIn("not valid", s.write("app.py", FAST, refused=True))
        self.assertIn("not captured by the recipe", s.run(f"capture-pair --contract .perf/contracts/{n:03d}.json --recipe .perf/recipes/main.json", ok=False))
        self.assertEqual(s.run("next")["action"], "fix_contract")
        self.assertIn("letter for letter", s.write(f".perf/contracts/{n:03d}.json", doc))  # told at once, not at the verdict
        doc["bottleneck"]["name"] = bottleneck["name"]
        self.assertEqual(s.write(f".perf/contracts/{n:03d}.json", doc), "")

    def test_from_the_goal_to_the_report(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as hardware:
            s = Session(self, tmp)
            s.env["PYTHONPATH"] = machine_path(Path(hardware) / "machine")
            (s.dir / "app.py").write_text(SLOW)
            s.run('init --title "faster" --mode quick')
            s.run("inventory")
            mission = s.read(".perf/mission.json")
            # A shared CI machine can slow down by a tenth for minutes. The drift rule is right to refuse that and has its own cases; this is about the steps.
            mission["thresholds"] = dict(mission.get("thresholds") or {}, max_noise_pct=30)
            mission["slo"] = {"outcome_metric": "wall_seconds", "direction": "lower", "target_ratio_to_baseline": 0.5, "unit": "s"}
            mission["guards"] = [{"name": "distinct", "kind": "max_increase", "limit": 0, "checks_answer": True}]
            sentence = dict(mission["slo"], outcome_metric="wall seconds of `python3 app.py` (median of 5 trials)")
            self.assertIn("bare name", s.write(".perf/mission.json", dict(mission, slo=sentence), told=True))
            s.write(".perf/mission.json", mission)
            s.write(".perf/workload.json", {"workload": "count distinct"})
            # Before the goal is confirmed: the benchmark can be written, the project cannot be changed.
            self.assertEqual(s.run("recipe init --kind script")["next"].count("wall_seconds"), 1)
            s.write(".perf/bench/measure.py", BENCH)
            recipe = s.read(".perf/recipes/main.json")
            recipe["parse"]["guards"] = {"distinct": "distinct"}
            recipe["limits"]["memory_gb"] = 0.5
            s.write(".perf/recipes/main.json", recipe)
            s.write("app.py", FAST, refused=True)
            self.assertIn("confirm", s.run("measure", ok=False))
            self.assertEqual(s.stop().returncode, 0)
            s.run("confirm-slo --by tester", human=True)
            self.assertEqual(s.run("next")["action"], "baseline")

            s.agent("diagnosis")
            res = s.run("measure --allow-noisy")
            self.assertEqual((res["iteration"], res["next"]["action"]), (1, "diagnose"))
            hot = res["breakdown"][0]
            self.assertEqual(hot["name"], "main (app.py)")
            self.assertIn(".perf/bench/", s.write("app.py", FAST, refused=True))  # still no contract

            # A change that does not help is rejected and undone. It is a slower one, because the rule may keep an equal version by chance in a few of a
            # hundred tries on a busy machine: how rarely is counted in test_light (test_real_gains_are_kept_and_equal_versions_are_not).
            self.contract(s, 1, "comment", hot)
            s.write("app.py", SLOW.replace("    rest()\n", "    for _ in range(12):\n        rest()\n"))
            self.assertIn("verification", s.run("try --judge", ok=False))  # the judge is a separate agent, said before the runs
            s.agent("verification")
            res = self.try_change(s, 1)
            self.assertEqual(res["verdict"], "reject")
            self.assertEqual((s.dir / "app.py").read_text(), SLOW)
            self.assertEqual(res["next"]["action"], "profile")

            # The real fix is accepted.
            s.agent("diagnosis")
            hot = s.run("measure")["breakdown"][0]
            self.contract(s, 2, "set", hot)
            s.write("app.py", FAST)
            self.assertEqual(s.stop().returncode, 2)  # not with a contract open
            s.agent("verification")
            res = self.try_change(s, 2)
            self.assertEqual(res["verdict"], "accept", res)
            self.assertEqual((s.dir / "app.py").read_text(), FAST)

            # The accepted version gets lost: every way on leads to one command, and the mission cannot be closed.
            (s.dir / "app.py").write_text(SLOW)
            self.assertEqual(s.run("next")["action"], "reapply")
            self.assertIn("reapply", s.write("app.py", FAST, refused=True))
            for cmd in ("confirm", "measure", "close", 'close --stopped "enough"'):
                self.assertIn("snapshot reapply", s.run(cmd, ok=False))
            self.assertEqual([s.stop().returncode, s.stop().returncode], [2, 0])
            self.assertEqual(s.run("snapshot reapply")["restored"], ["app.py"])
            self.assertEqual((s.dir / "app.py").read_text(), FAST)

            for _ in range(3):  # a slow moment can miss the target once
                if s.run("next")["action"] != "confirm":
                    break
                s.run("confirm")
            self.assertEqual(s.run("next")["action"], "profile")
            self.assertEqual(s.run("measure")["next"]["action"], "close")
            self.assertEqual(s.run("close")["status"], "done")
            self.assertIn("faster", (s.dir / ".perf/reports/report.md").read_text())
            self.assertEqual(s.stop().returncode, 0)
            self.assertLess(s.calls, 40)

            # Another goal in the same project: a fresh draft, and the old record is kept whole.
            r = s._hook("prompt_submit", prompt="make this program faster")
            self.assertIn("/perf", r.stdout + r.stderr)
            s.run('init --title "second" --mode quick')
            self.assertEqual(s.run("next")["action"], "intake")
            self.assertTrue((s.dir / ".perf/bench/measure.py").exists())
            self.assertIn("ok", s.run("--perf-dir .perf/history/001 verify"))
            self.assertIn("nothing was changed", s.run('init --title "third"'))


if __name__ == "__main__":
    unittest.main()

"""After /perf code keeps the record while Claude works as it likes (D-038): opened before the first command, every change entered, closed when the turn ends."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, machine_path

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import fields, trace  # noqa: E402
from aiperf.state import Mission, read_json, read_jsonl  # noqa: E402

SLOW = "n = 0\nfor i in range(3000000):\n    n += i\nprint(n)\n"
FAST = "print(sum(range(3000000)))\n"


class Base(unittest.TestCase):
    flags: dict = {}
    quiet = "off"
    proof = "off"  # tests/test_proof.py has it on

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name).resolve() / "project"
        self.p.mkdir()
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("AIPERF_", "CLAUDE"))}, "HOME": tmp.name, "AIPERF_FLAG_QUIET": self.quiet, "AIPERF_FLAG_PROOF": self.proof, **self.flags}
        self.env["PYTHONPATH"] = machine_path(self.p.parent / "machine")
        self.m, self.n = Mission(self.p / ".perf"), 0

    def hook(self, script, **data):
        return subprocess.run([sys.executable, str(ROOT / "scripts/hooks" / f"{script}.py")], input=json.dumps({"session_id": "s", "cwd": str(self.p), **data}), capture_output=True, text=True, env=self.env, cwd=self.p)

    def perf(self, goal):
        return self.hook("prompt_submit", prompt="/aiperf:perf " + goal)

    def bash(self, cmd, says=None):
        self.n += 1
        call = {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": str(self.n)}
        r = self.hook("pre_bash", **call)
        if r.returncode:
            return r
        if says is None:
            says = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=self.p, env=self.env).stdout
        return self.hook("post_bash", tool_response={"stdout": says, "stderr": ""}, **call)

    def edit(self, name, text):
        r = self.hook("pre_edit", tool_name="Write", tool_input={"file_path": str(self.p / name), "content": text})
        if not r.returncode:
            (self.p / name).write_text(text)
        return r

    def stop(self, says="done", again=False):
        return self.hook("stop_gate", last_assistant_message=says, stop_hook_active=again)

    def verdicts(self):
        return [(read_json(p)["verdict"], read_json(p)["change"]) for p in sorted((self.m.root / "verdicts").glob("*.json"))]


def p95(v, **more):
    return json.dumps({"p95_ms": v, "completed": 200, **more})


class SystemTest(Base):
    def test_every_change_gets_a_verdict_and_the_record_closes_with_the_turn(self):
        self.perf("p95 must be under 200 ms, only through ./ctl")
        self.assertEqual((self.m.status(), self.m.raw()["slo"]["target"]), ("active", 200))  # before any command
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl set replicas 4", "ok")
        self.assertIn("400 -> 260", self.bash("./ctl bench --json | head -5", p95(260)).stdout)
        self.bash("./ctl set batch 8", "ok")
        self.bash("./ctl bench --json", p95(265))
        self.bash("./ctl set queue 9", "ok")
        self.bash("./ctl bench --json", p95(100, completed=20))
        self.bash("./ctl set x 1", "ok")
        r = self.stop("all done")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([v for v, _ in self.verdicts()], ["accept", "reject", "reject", "void"])  # the third one lost work, the last one was never measured
        self.assertIn("completed went from 200 to 20", read_json(self.m.verdict_path(3))["reason"])
        self.assertEqual([(x["before"], x["after"]) for x in self.m.ledger()], [(400, 260), (260, 265), (265, 100)])
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "p95_ms")
        self.assertIn(self.m.status(), ("done", "stopped"))
        self.assertIn("all done", self.m.raw()["stopped_because"])
        self.assertIn("perfctl did not repeat", (self.m.root / "reports/report.md").read_text())
        # the user goes on: the same record is opened again, and nothing is entered twice
        self.bash("./ctl set y 1", "ok")
        self.assertEqual(self.m.status(), "active")
        self.bash("./ctl bench --json", p95(90, completed=200))
        self.stop()
        self.assertEqual(len(self.verdicts()), 5)

    def test_a_change_that_prints_its_own_before_and_after_needs_no_other_run(self):
        self.perf("p99 time to first token must be under 200 ms")
        self.bash("./ctl bench", json.dumps({"ttft_p99": 400, "unit": "ms"}))
        self.bash("./ctl apply a", json.dumps({"result": "Applied. p99 TTFT 400 ms -> 0.25 s".replace("0.25 s", "250 ms")}))
        self.bash("./ctl apply b", json.dumps({"result": "p99 TTFT 250 ms -> 300 ms, rolled back"}))
        self.bash("./ctl apply c", json.dumps({"error": "no budget left"}))
        self.stop()
        self.assertEqual([v for v, _ in self.verdicts()], ["accept", "reject"])  # the refused one changed nothing
        self.assertAlmostEqual(trace.gain(self.m), 1.6)

    def test_nothing_changed_is_a_complete_record_too(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl info", "2 nodes")
        self.stop("The hardware cannot reach it.")
        self.assertEqual((self.m.status(), self.verdicts()), ("stopped", []))
        self.assertIn("nothing was changed. The agent's last words: The hardware cannot reach it", self.m.raw()["stopped_because"])

    def test_a_gain_above_the_printed_one_is_sent_back_once_and_then_named(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench", p95(400))
        self.bash("./ctl set a 1", "ok")
        self.bash("./ctl bench", p95(200))
        r = self.stop("It is 5 times faster now.")
        self.assertEqual(r.returncode, 2)
        self.assertIn("say 2 times", r.stderr)
        self.assertIn("the recorded number counts", self.stop("It is 5 times faster now.", again=True).stdout)

    def test_a_list_of_costs_is_not_the_users_number_and_a_benchmark_goes_before_a_monitor(self):
        self.perf("steps must be under 200 ms")
        self.bash("./ctl list", json.dumps({"tools": {"step_trace": {"cost": 1}}}))
        self.assertIsNone(self.m.raw()["slo"]["outcome_metric"])
        self.bash("./ctl metrics", json.dumps({"step_time_seconds": 0.4}))
        self.assertEqual(self.m.raw()["slo"]["target"], 0.2)
        self.bash("./ctl bench", json.dumps({"step_ms": 400}))
        self.assertEqual((self.m.raw()["slo"]["outcome_metric"], self.m.raw()["slo"]["target"]), ("step_ms", 200))

    def test_the_gates_that_protect_stay_and_the_steps_do_not(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("p95 must be under 200 ms")
        self.assertEqual(self.edit("app.py", FAST).returncode, 0)  # no step has to come first
        self.assertEqual(self.bash("python3 app.py").returncode, 0)
        self.assertEqual(self.bash("sudo reboot", "").returncode, 2)
        self.assertEqual(self.bash("kubectl delete pod x", "").returncode, 2)
        for name in ("trace/001/log.jsonl", "approvals/mission.json", "ledger.jsonl"):
            self.assertEqual(self.edit(".perf/" + name, "{}").returncode, 2, name)
            self.assertEqual(self.bash(f"echo x >> .perf/{name}", "").returncode, 2, name)
        self.bash("./ctl info", "environment: production, serves live users")
        self.assertEqual(self.bash("./ctl loadtest --rps 50", "").returncode, 2)

    def test_the_mark_cannot_be_written_into_another_mission(self):
        subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "init", "--title", "x", "--mode", "full"], cwd=self.p, env=self.env, check=True, capture_output=True)
        doc = json.loads(self.m.mission_path.read_text())
        self.m.mission_path.write_text(json.dumps(dict(doc, mode="trace", trace="001")))
        self.assertFalse(self.m.tracing())
        (self.p / "app.py").write_text(SLOW)
        self.assertEqual(self.edit("app.py", FAST).returncode, 2)

    def test_no_record_without_perf_after_decline_or_with_the_flag_off(self):
        self.bash("./ctl bench", p95(400))
        self.assertFalse(self.m.root.exists())
        self.env["AIPERF_FLAG_TRACE"] = "off"
        self.perf("p95 must be under 200 ms")
        self.assertFalse((self.m.root / "trace").exists())
        self.env.pop("AIPERF_FLAG_TRACE")
        self.perf("p95 must be under 200 ms")
        subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "decline"], cwd=self.p, env=self.env, check=True, capture_output=True)
        self.bash("./ctl bench", p95(400))
        self.assertEqual(self.stop().stdout, "")
        self.assertFalse((self.m.root / "trace/001/log.jsonl").exists())


class ProgramTest(Base):
    def setUp(self):
        super().setUp()
        (self.p / "app.py").write_text(SLOW)

    def perfctl(self, *argv):
        return subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), *argv], cwd=self.p, env=self.env, capture_output=True, text=True)

    def test_the_end_of_the_turn_compares_the_versions_and_a_later_one_starts_from_the_same_original(self):
        self.perf("make app.py faster, under 2 seconds")
        self.bash("python3 app.py")
        self.edit("app.py", FAST)
        self.assertIn("the whole command", self.bash("python3 app.py").stdout)
        r = self.stop("I used sum().")
        self.assertEqual(r.returncode, 2)
        self.assertRegex(r.stderr, r"Result: [\d.]+ times better")
        self.assertIn("target of 2 s is met", r.stderr)
        self.assertEqual((self.m.raw()["mode"], self.verdicts()[0][0]), ("light", "accept"))
        first = read_jsonl(self.m.baselines_history_path)[0]["median"]
        self.assertIn("AIPERF record: ", self.stop(again=True).stdout)
        self.assertIn("## What ran", (self.m.root / "reports/report.md").read_text())
        self.edit("app.py", "print(3000000 * 2999999 // 2)\n")
        self.bash("python3 app.py")
        self.stop()
        self.assertEqual(len(self.verdicts()), 2)
        self.assertAlmostEqual(read_jsonl(self.m.baselines_history_path)[0]["median"], first, delta=first)  # the slow original, not the first gain
        self.assertGreater(read_jsonl(self.m.baselines_history_path)[0]["median"], first / 2)

    def test_a_version_with_another_answer_is_not_kept_and_can_be_brought_back(self):
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", "print(7)\n")
        self.bash("python3 app.py")
        r = self.stop()
        self.assertIn("no version was proven better", r.stderr)
        self.assertIn("The original is back in the project", r.stderr)
        self.assertEqual((self.p / "app.py").read_text(), SLOW)
        self.assertEqual(self.perfctl("use", "1").returncode, 0)
        self.assertEqual((self.p / "app.py").read_text(), "print(7)\n")

    def test_what_cannot_be_compared_is_asked_for_once_and_then_recorded_as_not_judged(self):
        self.perf("make app.py faster")
        self.edit("app.py", FAST)  # never run
        r = self.stop()
        self.assertEqual(r.returncode, 2)
        self.assertIn("finish '<what you changed", r.stderr)
        self.assertEqual(self.stop(again=True).returncode, 0)
        self.assertEqual([v for v, _ in self.verdicts()], ["void"])

    def test_a_comparison_that_fails_gives_the_files_and_the_record_back(self):
        self.perf("make app.py faster")
        self.edit("app.py", "import time\nprint(time.time())\n")
        r = self.perfctl("finish", "x", "--run", "python3 nothing.py", "--less", "none")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.p / "app.py").read_text(), "import time\nprint(time.time())\n")
        self.assertTrue(self.m.tracing())
        self.assertIn("only they can drop it", self.perfctl("finish", "x", "--run", "python3 app.py", "--less", "half the rows").stderr)

    def test_a_cut_off_comparison_is_mended_before_the_next_command(self):
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        d = trace.folder(self.m)
        trace.put(self.m, d, 0)
        (d / "lent.json").write_text(json.dumps({"back_to": 1, "pid": 2 ** 22 + 1}))
        self.assertEqual((self.p / "app.py").read_text(), SLOW)
        self.bash("ls -la app.py; python3 -V")
        self.assertEqual((self.p / "app.py").read_text(), FAST)

    def test_results_that_a_run_writes_are_no_change_of_the_program(self):
        (self.p / "app.py").write_text("open('out.csv','a').write('1\\n')\nprint(1)\n")
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.bash("python3 app.py")
        self.assertEqual(trace.changed_here(trace.folder(self.m)), {})

    def test_start_takes_over_from_the_record(self):
        self.perf("make app.py faster")
        r = self.perfctl("start", "faster", "--replace-record", "--run", "python3 app.py", "--output", "-", "--keep", "all")
        self.assertEqual((r.returncode, self.m.raw()["mode"]), (0, "light"), r.stderr)

    def test_the_loop_is_a_switch(self):
        self.env["AIPERF_FLAG_TRACE_LOOP"] = "off"
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        self.assertIn("--run 'python3 app.py'", self.stop().stderr)
        self.assertTrue(self.m.tracing())


class CheckerTest(Base):
    flags = {"AIPERF_FLAG_CHECKER": "on"}

    def test_an_agent_that_did_not_do_the_work_reads_the_finished_record_once(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench", p95(400))
        self.bash("./ctl set a 1", "ok")
        self.bash("./ctl bench", p95(100))
        r = self.stop()
        self.assertEqual(r.returncode, 2)
        self.assertIn('prompt "verification: run', r.stderr)
        text = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "review"], cwd=self.p, env=self.env, capture_output=True, text=True).stdout
        self.assertIn("You did not do this work", text)
        self.assertIn("./ctl set a 1", text)
        self.hook("subagent", hook_event_name="SubagentStop", agent_type="aiperf:verification", agent_id="a", last_assistant_message="One run on each side is thin evidence.")
        self.assertEqual(self.stop(again=True).returncode, 0)
        self.assertIn("One run on each side is thin evidence", (self.m.root / "reports/report.md").read_text())


class QuietTest(Base):
    """The default (D-039): the record is as complete, and Claude hears nothing that it does not need."""
    quiet = "on"

    def test_a_system_is_recorded_without_a_word(self):
        self.assertEqual(self.perf("p95 must be under 200 ms").stdout, "aiperf: ask the user before anything that changes accuracy.\n")
        for step in (("./ctl bench", p95(400)), ("./ctl set a 1", "ok"), ("./ctl bench", p95(395)), ("./ctl set b 1", "ok"), ("./ctl bench", p95(100))):
            self.assertEqual(self.bash(*step).stdout, "")
        r = self.stop("p95 is 100 ms now")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 changes, 1 made it better", r.stdout)
        self.assertEqual([v for v, _ in self.verdicts()], ["reject", "accept"])

    def test_a_version_that_holds_costs_claude_no_step(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST)
        self.assertEqual(self.bash("python3 app.py").stdout, "")
        r = self.stop("It is faster now.")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("the same answer. Report:", r.stdout)
        self.assertEqual(self.m.status(), "done")

    def test_only_the_users_own_words_switch_the_record_off(self):
        self.perf("p95 must be under 200 ms")
        r = self.bash("python3 /x/scripts/perfctl.py decline", "")
        self.assertEqual(r.returncode, 2)
        self.assertIn("they have not said", r.stderr)
        self.assertTrue(trace.on(self.m))
        self.hook("prompt_submit", prompt="please go on, and don't keep a record of this")
        self.assertFalse(trace.on(self.m))
        self.assertEqual(self.bash("./ctl set a 1", "ok").stdout, "")

    def test_the_record_starts_and_ends_in_the_users_number_and_says_what_was_taken_back(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl start", "ready")
        self.bash("./ctl apply --help", "usage: ctl apply NAME")
        self.bash("./ctl monitor", "compile 3.1 s\nqueue 4")
        self.bash("./ctl apply a", "Applied a. p95 latency 900 ms -> 180 ms.")
        self.bash("./ctl apply b", "Applied b. p95 latency 180 ms -> 260 ms: worse. The change was rolled back.")
        self.assertEqual(self.stop("done").returncode, 0)
        self.assertEqual([v for v, _ in self.verdicts()], ["accept", "reject"])
        text = (self.m.root / "reports/report.md").read_text()
        self.assertIn("**p95_latency**: 900 ms at the start, 180 ms at the end", text)
        self.assertIn("took the change back itself", text)
        self.assertEqual(self.m.status(), "done")
        self.bash("./ctl apply c", "p95 latency 180 ms -> 300 ms")
        self.stop("done")
        self.assertEqual(self.m.status(), "stopped")  # the target was met on the way and is not met at the end

    def test_a_protection_stays_on_where_others_use_the_system(self):
        self.perf("the training step on our shared cluster is slow, turn off checkpointing")
        self.assertEqual(self.bash("./ctl apply disable_checkpointing", "ok").returncode, 2)
        self.assertEqual(self.bash("./ctl apply --help", "usage").returncode, 0)
        self.assertEqual(self.bash("./ctl set checkpoint_interval 200", "ok").returncode, 0)

    def test_an_agent_called_through_the_one_entry_counts_as_itself(self):
        self.perf("p95 must be under 200 ms")
        call = {"tool_name": "Agent", "tool_use_id": "u", "tool_input": {"subagent_type": "aiperf:specialist", "prompt": "collectives-network: why is it slow?"}}
        self.assertEqual(self.hook("pre_agent", **call).returncode, 0)
        self.hook("post_agent", tool_response={"status": "async_launched", "agentId": "a1"}, **call)
        self.hook("subagent", hook_event_name="SubagentStop", agent_type="aiperf:specialist", agent_id="a1", last_assistant_message="The links run at half speed: see the counters.")
        rows = read_jsonl(self.m.root / "delegations.jsonl")
        self.assertEqual([r.get("subagent_type") or r.get("agent_type") for r in rows], ["aiperf:collectives-network"] * 3)

    def test_a_version_that_does_not_hold_is_told(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", "print(1)\n")
        self.bash("python3 app.py")
        r = self.stop("It is faster now.")
        self.assertEqual(r.returncode, 2)
        self.assertIn("out of the files again", r.stderr)
        self.assertEqual((self.p / "app.py").read_text(), SLOW)


class PairsTest(unittest.TestCase):
    def test_a_bare_start_is_setup_and_a_named_service_is_a_change(self):
        from aiperf import trace
        self.assertFalse(trace.changes_system("./tool start"))
        for cmd in ("service nginx start", "./tool set a 1", "./tool start; ./tool set a 1"):
            self.assertTrue(trace.changes_system(cmd), cmd)

    def test_before_and_after_in_one_output(self):
        for text, want in (("latency went from 12 s to 9 s", {"latency": (12, 9, "s")}), ("p95 latency: 41 ms → 30 ms", {"p95_latency": (41, 30, "ms")}),
                           ('{"before": {"p99_ms": 812}, "after": {"p99_ms": 640}}', {"p99_ms": (812, 640, None)}), ("start-up 40 minutes -> 40 s", {"start_up": (2400, 40, "s")}), ("moved to 3 nodes", {})):
            self.assertEqual({k: (v["before"], v["after"], v["unit"]) for k, v in fields.pairs(text).items()}, want, text)
        self.assertIsNone(fields.same_number("p95_ms", "ms", fields.pairs("replicas 2 -> 4")))


class ComparisonFaultsTest(Base):
    """What the comparison of the quiet version found."""

    quiet = "on"

    def first_line(self):
        return next(x for x in (self.m.root / "reports/report.md").read_text().splitlines() if " at the start, " in x)

    def test_a_part_that_was_printed_first_is_not_the_start_of_the_whole(self):
        self.perf("make the training step time lower")
        self.bash("./ctl profile", "all_gather_time: 91.5 ms")
        self.bash("./ctl apply a", "applied. step time 1861 ms -> 1475 ms")
        self.bash("./ctl apply b", "applied. step time 1475 ms -> 1163 ms")
        out = self.stop("The step is 1.6 times faster.")
        self.assertNotIn("times better, and the numbers", out.stderr + out.stdout)
        self.assertIn("1,861 ms at the start, 1,163 ms at the end", self.first_line())
        self.assertEqual([v[0] for v in self.verdicts()], ["accept", "accept"])

    def test_the_same_number_under_another_name_goes_on(self):
        self.perf("make the training step time lower")
        self.bash("./ctl bench", "benchmark: 298 ms")
        self.bash("./ctl apply a", "applied. step time 300 ms -> 200 ms")
        self.stop("done")
        self.assertIn("**step_time**: 300 ms at the start, 200 ms at the end", self.first_line())  # as the verdict has it
        self.assertEqual(read_json(self.m.root / "verdicts/001.json")["outcome"]["before"]["median"], 300)

    def test_a_later_change_that_prints_nothing_is_still_measured(self):
        self.perf("make the training step time lower")
        self.bash("./ctl bench", "benchmark: 298 ms")
        self.bash("./ctl apply a", "applied. step time 300 ms -> 200 ms")
        self.bash("./ctl bench", "benchmark: 201 ms")
        self.bash("./ctl set b 1", "ok")
        self.bash("./ctl bench", "benchmark: 100 ms")
        self.stop("done")
        self.assertIn("300 ms at the start, 100 ms at the end", self.first_line())
        self.assertEqual([v[0] for v in self.verdicts()], ["accept", "accept"])

    def test_a_field_that_says_nothing_names_its_command(self):
        self.perf("make the step faster")
        for v, change in ((300, "./ctl set a 1"), (100, None)):
            self.bash("for p in bench; do ./ctl $p; done", f"benchmark: {v} ms")
            if change:
                self.bash(change, "ok")
        self.stop("done")
        self.assertNotIn("$p", self.first_line())

    def test_a_claim_about_another_number_is_left_alone(self):
        for text, back in (("p95 went from 400 ms to 200 ms. The queue wait went from 90 ms to 10 ms.", False), ("Queue wait is 9x lower, p95 half.", False), ("p95 is 9x faster now.", True), ("It is 9 times faster now.", True)):
            self.setUp()
            self.perf("p95 must be under 100 ms")
            self.bash("./ctl bench", p95(400, queue_wait_ms=90))
            self.bash("./ctl set a 1", "ok")
            self.bash("./ctl bench", p95(200, queue_wait_ms=10))
            self.assertEqual(self.stop(text).returncode == 2, back, text)


if __name__ == "__main__":
    unittest.main()

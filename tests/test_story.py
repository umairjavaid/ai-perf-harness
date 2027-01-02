"""The log beside the record (sessionlog.py) and the story told from both (story.py)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, ROOT, end_mission, perfctl, write
from test_light import app
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import sessionlog, story  # noqa: E402
from aiperf.state import Mission  # noqa: E402

RECORDED = ROOT / "tests" / "fixtures" / "session" / "claude-2.1.358.jsonl"  # tests/client/record_story.py, cut down to what sessionlog.py may read


class Client:
    """The session file that Claude Code keeps, written as the work goes on."""

    def __init__(self, path):
        self.path, self.n = Path(path), 0

    def _row(self, path, **row):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps({"timestamp": sessionlog.iso(time.time()).replace("+00:00", "Z"), **row}) + "\n")

    def person(self, text="go on"):
        self._row(self.path, type="user", message={"role": "user", "content": text})

    def call(self, read=1000, wrote=10, tool=None, agent=None):
        self.n += 1
        use = [{"type": "tool_use", "id": f"t{self.n}", "name": tool[0], "input": tool[1]}] if tool else []
        path = self.path.with_suffix("") / "subagents" / f"agent-{agent}.jsonl" if agent else self.path
        for out in (1, wrote):  # the client writes a message in several rows, and only the last has the full count
            self._row(path, type="assistant", message={"id": f"m{self.n}", "model": "claude-test", "content": use,
                                                       "usage": {"input_tokens": 5, "cache_read_input_tokens": read, "cache_creation_input_tokens": 0, "output_tokens": out}})


class ReadTest(unittest.TestCase):
    def test_the_counts_are_the_clients_own(self):
        doc = sessionlog.read_session(RECORDED)
        own = [json.loads(x) for x in RECORDED.read_text().splitlines() if '"cost-state"' in x][-1]["modelUsage"].values()
        for i, k in enumerate(("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens"), start=3):
            self.assertEqual(sum(c[i] for c in doc["calls"]), sum(u[k] for u in own), k)
        self.assertEqual(len(doc["asked"]), 2)  # not the results of tools, nor the notice that an agent has finished
        self.assertEqual([s[2] for s in doc["skills"]], ["regime-diagnosis"])
        self.assertEqual([a["type"] for a in doc["agents"].values()], ["aiperf:diagnosis"])

    def test_a_file_of_another_form_is_unknown_and_not_zero(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "s.jsonl"
            self.assertIsNone(sessionlog.read_session(f))
            f.write_text('{"type": "assistant", "text": "no usage"}\n[1, 2]\n{"cut off "assistant"')
            self.assertIsNone(sessionlog.read_session(f))

    def test_a_skill_counts_when_its_text_was_opened(self):
        for tool, name in ((("Skill", {"skill": "aiperf:regime-diagnosis"}), ["regime-diagnosis"]), (("Read", {"file_path": "/x/skills/symptom-tables/SKILL.md"}), ["symptom-tables"]),
                           (("Bash", {"command": "cat skills/a-b/SKILL.md skills/c/SKILL.md"}), ["a-b", "c"]), (("Edit", {"file_path": "/x/skills/a/SKILL.md"}), [])):
            self.assertEqual(sessionlog._skills({"name": tool[0], "input": tool[1]}), name)


class MissionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Session(self, tmp.name)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.client = Client(Path(home.name) / "walk.jsonl")
        self.m = Mission(self.s.dir / ".perf")

    def after(self, cmd, said=""):
        """PostToolUse of a Bash call."""
        r = self.s._hook("post_bash", tool_name="Bash", tool_input={"command": cmd}, tool_response={"stdout": said}, transcript_path=str(self.client.path))
        self.assertEqual(r.returncode, 0, r.stderr)

    def perfctl(self, args, **kw):
        self.client.call()
        res = self.s.run(args, **kw)
        self.after(f"perfctl {args}")
        return res

    def stop(self):
        return self.s._hook("stop_gate", transcript_path=str(self.client.path), last_assistant_message="Done.")

    def mission(self):
        """One version kept, one dropped, one agent, one skill, one refused command, and closed."""
        s = self.s
        (s.dir / "app.py").write_text(app(0.3, 0.2))
        self.client.person("/perf make app.py faster")
        self.perfctl('start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        self.client.call()
        s.run("confirm-slo --by tester", human=True)
        time.sleep(0.5)
        self.client.person()
        self.perfctl("measure")
        time.sleep(1.1)  # the record's times are in seconds
        self.client.call(tool=("Skill", {"skill": "aiperf:regime-diagnosis"}))
        self.assertEqual(s._hook("pre_agent", tool_name="Agent", tool_use_id="u1", tool_input={"subagent_type": "aiperf:diagnosis", "description": "find the slow part", "prompt": "why"}).returncode, 0)
        s._hook("post_agent", tool_name="Agent", tool_use_id="u1", tool_input={"subagent_type": "aiperf:diagnosis"}, tool_response={"agentId": "a1", "status": "async_launched"})
        self.client.call(read=5000, wrote=50, agent="a1")
        s._hook("subagent", hook_event_name="SubagentStop", agent_type="aiperf:diagnosis", agent_id="a1", last_assistant_message="load() waits for each row: 0.3 of 0.5 s")
        self.assertEqual(s._hook("pre_bash", hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "nvidia-smi --gpu-reset"}).returncode, 2)
        self.perfctl('check "nothing changed" --part load --less none', ok=False)
        s.write("app.py", app(0.05, 0.2))
        self.assertEqual(self.perfctl('check "load once" --part load --less none')["verdict"], "kept")
        time.sleep(1.1)
        s.write("app.py", app(0.05, 0.4))
        self.assertNotEqual(self.perfctl('check "sum in blocks" --part score --less none')["verdict"], "kept")
        time.sleep(1.1)
        self.perfctl('close --stopped "enough"')
        self.client.call(wrote=99)  # the message to the user
        self.stop()

    def test_the_story_of_a_whole_mission(self):
        self.mission()
        doc = json.loads((self.m.root / "reports" / "story.json").read_text())
        steps = doc["steps"]
        self.assertEqual([s["name"].split(":")[0] for s in steps], ["Getting started", "Version 1, kept", "Version 2, dropped", "Closing"])
        self.assertEqual(doc["versions"], {"checked": 2, "kept": 1, "dropped": 1})
        first = " ".join(steps[1]["lines"])
        for told in ("Agent diagnosis (\"find the slow part\"): it answered; 1 model call, 5k tokens read, 50 written", "Skill opened: regime-diagnosis", "`perfctl check` sent the agent back: no program file differs",
                     "A hook blocked a call of Bash", "Aimed at: load", "Decision: kept", "compared and match"):
            self.assertIn(told, first)
        self.assertNotIn("nvidia-smi", (self.m.root / "reports" / "story.md").read_text())  # the refused command stays in the audit log
        # Every model call belongs to one step, and the last message to the user is in it.
        self.assertEqual(sum(s["cost"]["model_calls"] for s in steps), self.client.n)
        self.assertEqual(doc["cost"]["tokens_written"], 10 * (self.client.n - 2) + 50 + 99)
        self.assertEqual((steps[3]["cost"]["model_calls"], steps[3]["cost"]["tokens_written"]), (2, 109))
        self.assertGreaterEqual(steps[0]["cost"]["waited_seconds"], 0.4)
        self.assertEqual(sum(s["cost"]["waited_seconds"] for s in steps[1:]), 0)
        self.assertEqual((doc["models"], doc["used"]["skills"], [a["agent"] for a in doc["used"]["agents"]]), (["claude-test"], ["regime-diagnosis"], ["diagnosis"]))
        self.assertIn("ok", self.s.run("verify"))
        ignored = (self.m.root / ".gitignore").read_text().split()
        self.assertTrue({sessionlog.LOG, sessionlog.USAGE} <= set(ignored))

        # Work after the mission is not the mission's.
        self.client.person("now something else")
        self.client.call(wrote=7777)
        self.stop()
        self.assertEqual(json.loads((self.m.root / "reports" / "story.json").read_text())["cost"], doc["cost"])

        # The client deletes its files after some weeks: the counts stay.
        self.client.path.unlink()
        self.assertEqual(story.build(self.m)["cost"], doc["cost"])
        # A clone has the record and the saved story, and says where the cost is from.
        for f in (sessionlog.LOG, sessionlog.USAGE):
            (self.m.root / f).unlink()
        seen = story.build(self.m)
        self.assertEqual((seen["cost"], seen["cost_from"]), (doc["cost"], "the saved story"))
        # Without both it says what it does not know.
        (self.m.root / "reports" / "story.json").unlink()
        text = perfctl(self.m.root, "story").stdout
        self.assertIn("tokens not known", text)
        self.assertIn("Tokens, skills and the model are not known", text)
        self.assertIn("2 checked, 1 kept, 1 dropped", text)

    def test_a_specialist_that_was_named_and_not_called_shows(self):
        at = lambda t, name=None: {"named": name, "because": "io is the largest part (60%)", "to": t}  # noqa: E731
        told = lambda commands, *agents: [(x["agent"], x["called"]) for x in story._named(commands, [{"agent": n, "at": t} for n, t in agents])]  # noqa: E731
        self.assertEqual(told([at(10.4, "io"), at(20.1, "io"), at(30.0)]), [("io", False)])  # said again is not named again
        self.assertEqual(told([at(10.4, "io"), at(30.0)], ("io", 10)), [("io", True)])
        self.assertEqual(told([at(10.4, "io"), at(20.1, "nccl")], ("nccl", 25)), [("io", False), ("nccl", True)])
        self.assertEqual(told([at(10.4), at(30.0)], ("io", 15)), [])

    def test_work_without_a_mission_does_not_look_like_no_work(self):
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_TRACE": "off"}):
            self.client.person("/perf make the cluster faster")
            self.s._hook("prompt_submit", prompt="/perf make the cluster faster")
            for _ in range(3):
                self.client.call(wrote=20)
                self.after("./cluster set batch=8", "p95 40 ms")
            self.stop()
            self.assertFalse(self.m.exists())
            text = self.s.run("story")
            self.assertIn("No mission was opened", text)
            self.assertIn("3 model calls", text)
            doc = story.across([self.s.dir])
            self.assertEqual((doc["missions"], doc["without_a_mission"][0]["commands_outside"]), ([], 3))
            self.assertIn("Work without a record", story.table(doc))

    def test_a_record_that_the_user_does_not_want_is_no_fault(self):
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_TRACE": "off"}):
            self.s._hook("prompt_submit", prompt="/perf make the cluster faster")
            self.client.call(wrote=20)
            self.after("./cluster set batch=8", "p95 40 ms")
            self.stop()
            self.s.run("decline")
            log = (self.m.root / sessionlog.LOG).read_bytes()
            self.client.call(wrote=30)
            self.after("./cluster set batch=9", "p95 39 ms")
            self.stop()
            self.assertEqual((self.m.root / sessionlog.LOG).read_bytes(), log)
            self.assertEqual(sum(c[6] for s in story._saved_usage(self.m).values() for c in s["calls"]), 20)  # nothing is counted any more
            self.assertIn("wants no record", self.s.run("story"))
            doc = story.across([self.s.dir])
            self.assertEqual((doc["without_a_mission"], doc["needs_a_look"], len(doc["declined"])), ([], [], 1))
            self.assertIn("No record was wanted in", story.table(doc))
            # With the next /perf the work counts again.
            self.s._hook("prompt_submit", prompt="/perf make the cluster faster")
            self.assertEqual(story.without(self.m)["status"], "no mission")

    def test_a_mission_that_a_hook_opened_and_the_user_declined(self):
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_TRACE": "off"}):
            self.client.person("/perf bring the p95 latency under 30 ms")
            self.s._hook("prompt_submit", prompt="/perf bring the p95 latency under 30 ms")
            self.client.call()
            self.after("./cluster bench", "p95_ms=41.5\nerrors=0\ncompleted=200")
            self.assertTrue(self.m.exists())
            self.assertEqual([r["command"] for r in sessionlog.rows(self.m.root, "command")], ["start"])
            self.client.call()
            self.after("./cluster set batch=8", "ok")
            self.client.call()
            self.after("./cluster bench", "p95_ms=29.5\nerrors=0\ncompleted=200")
            self.stop()
            doc = story.build(self.m)
            self.assertEqual(doc["cost"]["model_calls"], 3)  # also the call before the record was open
            self.assertTrue(any("p95_ms 41.5 to 29.5" in c for c in doc["concerns"]), doc["concerns"])
            self.s.run("decline")
            doc = story.build(self.m)
            self.assertEqual(len(doc["concerns"]), 1)
            self.assertIn("The user wanted no record", doc["concerns"][0])
            self.assertEqual(story.across([self.s.dir])["needs_a_look"], [])

    def test_a_check_that_closes_the_mission_ends_its_story(self):
        """`check --time --close` leaves one row where `check` and `close` leave two."""
        s = self.s
        (s.dir / "app.py").write_text(app(0.3, 0.2))
        self.client.person("/perf make app.py faster")
        self.perfctl('start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        self.perfctl("measure")
        time.sleep(1.1)
        s.write("app.py", app(0.05, 0.2))
        self.perfctl('check "load once" --part load --less none')
        s.run('close --stopped "enough"')
        log = [json.loads(x) for x in (self.m.root / sessionlog.LOG).read_text().splitlines()]
        end = log.pop()
        self.assertEqual((end["command"], log[-1]["command"]), ("close", "check"))
        log[-1]["seconds"] = sessionlog.epoch(end["at"]) + end["seconds"] - sessionlog.epoch(log[-1]["at"])
        (self.m.root / sessionlog.LOG).write_text("".join(json.dumps(r) + "\n" for r in log))
        self.client.call(wrote=99)
        self.stop()
        doc = json.loads((self.m.root / "reports" / "story.json").read_text())
        self.assertEqual([x["name"].split(":")[0] for x in doc["steps"]], ["Getting started", "Version 1, kept", "Closing"])
        self.assertEqual(sum(x["cost"]["model_calls"] for x in doc["steps"]), self.client.n)
        self.assertEqual(doc["steps"][2]["cost"]["tokens_written"], 99)

    def test_a_goal_that_nobody_confirmed_is_told(self):
        (self.s.dir / "app.py").write_text(app(0.1, 0.05))
        self.client.person("/perf make app.py faster")
        self.perfctl('start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        self.perfctl("measure")
        doc = story.build(self.m)
        self.assertIn("Provisional, not confirmed by anybody", doc["steps"][0]["lines"][0])
        self.assertTrue(any("the agent's reading of the request" in c for c in doc["concerns"]))
        self.assertIsNotNone(doc["before"])

    def test_a_guide_that_claude_has_to_choose_is_no_agent_that_was_not_called(self):
        from aiperf import specialist
        with mock.patch.object(specialist, "due", return_value={"part": "x", "why": "x is the largest part", "choose": ["a", "b"]}):
            self.assertEqual(sessionlog._named(self.m), {})
        with mock.patch.object(specialist, "due", return_value={"part": "x", "why": "x is the largest part", "card": "a", "agent": "io"}):
            self.assertEqual(sessionlog._named(self.m)["named"], "io")

    def test_a_session_that_has_nothing_to_do_with_aiperf_is_not_logged(self):
        self.after("ls")
        self.after("make test")
        self.assertFalse((self.s.dir / ".perf").exists())


class LogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.perf = self.dir / ".perf"
        perfctl(self.perf, "init", "--title", "one", "--mode", "light")

    def commands(self):
        return [(r["command"], r["exit"]) for r in sessionlog.rows(self.perf, "command")]

    def test_each_command_leaves_one_row_and_a_look_leaves_none(self):
        perfctl(self.perf, "measure", check=False)
        for look in ("status", "story", "missions"):
            perfctl(self.perf, look)
        self.assertEqual(self.commands(), [("init", 0), ("measure", 1)])
        self.assertIn("not found", sessionlog.rows(self.perf, "command")[1]["said"])

    def test_no_password_is_written(self):
        perfctl(self.perf, "time", "--", "python3", "x.py", "--password", "hunter2hunter2", check=False)
        self.assertNotIn("hunter2", (self.perf / sessionlog.LOG).read_text())

    def test_a_log_that_cannot_be_written_changes_nothing(self):
        (self.perf / sessionlog.LOG).unlink()
        (self.perf / sessionlog.LOG).mkdir()
        r = perfctl(self.perf, "next")
        self.assertEqual((json.loads(r.stdout)["action"], r.stderr), ("intake", ""))

    def test_it_can_be_switched_off(self):
        before = (self.perf / sessionlog.LOG).read_text()
        subprocess.run([sys.executable, str(PERFCTL), "--perf-dir", str(self.perf), "next"], env=dict(os.environ, AIPERF_TRACE="off"), capture_output=True, check=True)
        self.assertEqual((self.perf / sessionlog.LOG).read_text(), before)

    def test_a_damaged_log_loses_only_its_damaged_line(self):
        with open(self.perf / sessionlog.LOG, "a") as f:
            f.write('{"kind": "comm\n')
        perfctl(self.perf, "next")
        self.assertEqual(self.commands(), [("init", 0), ("next", 0)])
        self.assertIn("one", perfctl(self.perf, "story").stdout)

    def test_a_mission_left_open_is_named(self):
        m = Mission(self.perf)
        now = time.time()
        self.assertTrue(any("still open" in c for c in story.build(m, now=now + 60)["concerns"]))
        self.assertTrue(any("never closed; nothing happened for 48.0 h" in c for c in story.build(m, now=now + 48 * 3600)["concerns"]))
        with mock.patch.object(story.time, "time", return_value=now + 48 * 3600):
            text = story.table(story.across([self.dir]))
        self.assertIn("never closed", text)
        self.assertIn("Nothing was measured", text)

    def test_many_missions_are_read_and_nothing_is_written(self):
        end_mission(self.perf)
        perfctl(self.perf, "init", "--title", "two", "--mode", "light")  # the first moves to history/001
        other = self.dir / "team" / "b" / ".perf"
        other.mkdir(parents=True)
        perfctl(other, "init", "--title", "three", "--mode", "light")
        write(self.dir / "team" / "c" / ".perf" / "mission.json", {})
        (self.dir / "team" / "c" / ".perf" / "mission.json").write_text("{ broken")
        files = {p: p.stat().st_mtime_ns for p in self.dir.rglob("*") if p.is_file()}
        doc = story.across([self.dir])
        self.assertEqual(sorted(r["title"] for r in doc["missions"]), ["one", "three", "two"])
        self.assertTrue(any("cannot be read" in x["why"][0] for x in doc["needs_a_look"]))
        self.assertEqual(files, {p: p.stat().st_mtime_ns for p in self.dir.rglob("*") if p.is_file()})
        self.assertIn("no such folder", str(story.across([self.dir / "gone"])["needs_a_look"]))


if __name__ == "__main__":
    unittest.main()

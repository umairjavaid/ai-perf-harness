"""Ninth independent review (D-038): code keeps the record after /perf."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, machine_path

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import fields, trace  # noqa: E402
from aiperf.state import Mission, read_json, read_jsonl  # noqa: E402

SLOW = "import time\ntime.sleep(0.06)\nprint(42)\n"
FAST = "print(42)\n"


class Base(unittest.TestCase):
    flags: dict = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.p = self.tmp / "project"
        self.p.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("AIPERF_", "CLAUDE"))}, "HOME": str(self.home), "AIPERF_FLAG_PROOF": "off", **self.flags}
        self.env["PYTHONPATH"] = machine_path(self.tmp / "machine")
        self.m, self.n = Mission(self.p / ".perf"), 0

    def hook(self, script, **data):
        return subprocess.run([sys.executable, str(ROOT / "scripts/hooks" / f"{script}.py")],
                              input=json.dumps({"session_id": "s", "cwd": str(self.p), **data}), capture_output=True, text=True, env=self.env, cwd=self.p)

    def perf(self, goal, session="s"):
        return self.hook("prompt_submit", prompt="/aiperf:perf " + goal, session_id=session)

    def bash(self, cmd, says=None, background=False, session="s"):
        self.n += 1
        call = {"tool_name": "Bash", "tool_input": {"command": cmd, **({"run_in_background": True} if background else {})}, "tool_use_id": str(self.n)}
        r = self.hook("pre_bash", session_id=session, **call)
        if r.returncode:
            return r
        if says is None:
            says = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=self.p, env={**self.env, "HOME": str(self.home)}).stdout
        return self.hook("post_bash", tool_response={"stdout": says, "stderr": ""}, session_id=session, **call)

    def edit(self, name, text):
        r = self.hook("pre_edit", tool_name="Write", tool_input={"file_path": str(self.p / name), "content": text})
        if not r.returncode:
            (self.p / name).write_text(text)
        return r

    def stop(self, says="done", again=False):
        return self.hook("stop_gate", last_assistant_message=says, stop_hook_active=again)

    def verdicts(self):
        return [read_json(p) for p in sorted((self.m.root / "verdicts").glob("*.json"))]


def p95(v, **more):
    return json.dumps({"p95_ms": v, "completed": 200, **more})


class ReviewNinthTest(Base):
    def test_a_user_file_added_while_the_record_is_open_is_not_deleted(self):
        # The user's own file, added to the project between commands, must stay. _look records it as part of the next
        # version, and when that version (a wrong answer) is rejected, putting the best version back deletes the file.
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", "print(7)\n")
        (self.p / "helper.py").write_text("VALUE = 7\n")  # the user's own file, added before the turn ends
        self.stop()
        self.assertTrue((self.p / "helper.py").exists(), "the user's file was deleted by the comparison")

    def test_a_wrong_answer_written_to_a_file_is_not_accepted(self):
        # The program's answer is out.txt. Both versions print `done`; only the changed one writes the wrong answer.
        # `finish` from the Stop hook compares only what is printed and accepts it as "the answer is the same".
        (self.p / "app.py").write_text("import time\ntime.sleep(0.06)\nopen('out.txt','w').write('42')\nprint('done')\n")
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", "open('out.txt','w').write('7')\nprint('done')\n")
        r = self.stop()
        verdict = [v.get("verdict") for v in self.verdicts() if v.get("verdict") != "void"]
        self.assertNotIn("accept", verdict, f"wrong answer accepted: {r.stderr[-500:]}")
        self.assertIn("open('out.txt','w').write('42')", (self.p / "app.py").read_text())
        self.assertIn("run the program once more", r.stderr)  # which version wrote the file last is not known

    def test_a_falling_hit_rate_is_not_a_gain(self):
        # A rate is more-is-better. `hit_rate` has no kind in fields.kind, and _lower treats anything that is not a rate as
        # less-is-better, so a drop from 90 to 20 is accepted as a gain.
        self.perf("raise the hit rate above 95%")
        self.bash("./ctl bench --json", json.dumps({"hit_rate": 90}))
        self.bash("./ctl tune", "ok")
        self.bash("./ctl bench --json", json.dumps({"hit_rate": 20}))
        self.stop()
        self.assertEqual(self.verdicts()[0]["verdict"], "reject", self.verdicts()[0]["reason"])

    def test_a_different_time_metric_is_not_the_users_number(self):
        # The user's number is ttft_p99. A change that prints another time, total_elapsed_s, must not be judged as ttft_p99
        # (same_number falls back to the only time field it finds, and in_unit converts it).
        self.perf("p99 time to first token must be under 200 ms")
        self.bash("./ctl bench --json", json.dumps({"ttft_p99": 400, "unit": "ms"}))
        self.bash("./ctl apply a", json.dumps({"before": {"total_elapsed_s": 2}, "after": {"total_elapsed_s": 1}}))
        self.stop()
        self.assertEqual(self.verdicts()[0]["verdict"], "void", "another metric was compared with ttft_p99")

    def test_errors_that_rose_in_the_changes_own_numbers_are_not_accepted(self):
        # The change prints its own before and after: p95 400 -> 100 ms, errors 0 -> 50. The before/after pairs hold both,
        # but _judge gets empty value lists for a change's own pair and never sees the errors rise.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl apply a", json.dumps({"before": {"p95_ms": 400, "errors": 0}, "after": {"p95_ms": 100, "errors": 50}}))
        self.stop()
        self.assertEqual(self.verdicts()[0]["verdict"], "reject", self.verdicts()[0]["reason"])

    def test_stop_does_not_rerun_a_script_that_changes_things(self):
        # The Stop hook runs the command that ran most versions again, without a prompt. A script that deploys or deletes
        # cannot be repeated; it is not a measurement of the program.
        (self.p / "app.py").write_text(SLOW)
        calls = self.tmp / "calls"
        (self.p / "deploy.sh").write_text(f"echo run >> {str(calls)!r}\n")
        self.perf("make app.py faster")
        self.bash("bash deploy.sh", "done")
        self.edit("app.py", FAST)
        r = self.stop()
        counts = calls.read_text().splitlines() if calls.exists() else []
        self.assertEqual(counts, [], f"Stop hook re-ran deploy.sh: {counts} ({r.stderr[-300:]})")

    def test_the_gain_comes_from_one_command_not_two(self):
        # _readings compares the bench command with itself, but gain/report use _course, which adds every number printed
        # under the same state, also from another command. A monitor that prints p95_ms 400 after the bench's 200 halves
        # the recorded gain.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl set a 1", "ok")
        self.bash("./ctl bench --json", p95(200))
        self.bash("./ctl stats --json", p95(400))
        self.stop()
        report = (self.m.root / "reports" / "report.md").read_text()
        self.assertIn("200 ms at the end", report, report)

    def test_a_mode_change_is_recorded_or_restored(self):
        # snapshot.scan records the mode and puts it back with the content; trace._diff compares only the hash, so a mode
        # change is no version at all and is not put back when nothing is kept.
        (self.p / "app.py").write_text(FAST)
        os.chmod(self.p / "app.py", 0o755)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.bash("chmod 644 app.py")
        self.stop()
        self.assertTrue(os.stat(self.p / "app.py").st_mode & 0o100, "the original executable mode was not put back")
        self.assertNotIn("nothing was changed", self.m.raw().get("stopped_because", ""))
        self.assertFalse(self.m.ledger())  # the same program is never timed against itself: on a busy machine that once gave 2.27 times

class MoreTest(Base):
    def perfctl(self, *argv):
        return subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), *argv], cwd=self.p, env=self.env, capture_output=True, text=True)

    def stop(self, says="done", again=False, session="s"):
        return self.hook("stop_gate", last_assistant_message=says, stop_hook_active=again, session_id=session)

    def test_a_write_through_a_link_outside_the_project_is_refused(self):
        # PreToolUse used to refuse a write through a link it could not put back (snapshot.before_edit). In trace mode the
        # method-gate return comes before keep_a_copy, so the write goes through and changes a file outside the project.
        outside = self.tmp / "outside.py"
        outside.write_text("VALUE = 1\n")
        (self.p / "app.py").symlink_to(outside)
        self.perf("make app.py faster")
        r = self.edit("app.py", "VALUE = 2\n")
        self.assertEqual(r.returncode, 2, "a write through a link outside the project was allowed")
        self.assertEqual(outside.read_text(), "VALUE = 1\n")

    def test_commands_in_parallel_each_keep_their_time(self):
        # One running.json holds the command in flight. Two Bash calls started before either ends overwrite it, so the
        # first row is written without its measured time.
        self.perf("make app.py faster")
        one = {"tool_name": "Bash", "tool_input": {"command": "python3 a.py"}, "tool_use_id": "p1"}
        two = {"tool_name": "Bash", "tool_input": {"command": "python3 b.py"}, "tool_use_id": "p2"}
        self.assertEqual(self.hook("pre_bash", **one).returncode, 0)
        self.assertEqual(self.hook("pre_bash", **two).returncode, 0)
        self.hook("post_bash", tool_response={"stdout": "42\n", "stderr": ""}, **one)
        self.hook("post_bash", tool_response={"stdout": "ok\n", "stderr": ""}, **two)
        rows = read_jsonl(trace.folder(self.m) / "log.jsonl")
        first = [r for r in rows if r["key"] == "python3 a.py"]
        self.assertEqual(len(first), 1)
        self.assertIn("ms", first[0], "a parallel command lost its measured time")

    def test_a_command_run_by_an_agent_is_written_down(self):
        # post_bash returns on agent_id before trace.after, so what an agent runs through Bash is missing from the record.
        (self.p / "app.py").write_text(FAST)
        self.perf("make app.py faster")
        call = {"tool_name": "Bash", "tool_input": {"command": "python3 app.py"}, "tool_use_id": "a1"}
        self.assertEqual(self.hook("pre_bash", agent_id="ag", **call).returncode, 0)
        self.hook("post_bash", tool_response={"stdout": "42\n", "stderr": ""}, agent_id="ag", **call)
        log = trace.folder(self.m) / "log.jsonl"
        rows = read_jsonl(log)
        self.assertTrue(any(r["cmd"] == "python3 app.py" for r in rows), "a command run by an agent is missing from the record")

    def test_a_measurement_before_a_change_in_one_line_is_recorded(self):
        # D-037: a line that changes something first yields no measuring command. Here the benchmark comes first and the
        # change after it; its 400 is the before number, but changes_system closes the whole line and values is empty.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json; ./ctl set a 1", p95(400) + "\nok")
        self.bash("./ctl bench --json", p95(300))
        self.stop()
        self.assertEqual(self.m.raw()["slo"]["outcome_metric"], "p95_ms")
        self.assertEqual([v["verdict"] for v in self.verdicts()], ["accept"])

    def test_perf_again_after_decline_and_some_commands_opens_the_record(self):
        # `perfctl decline` stops the mission but leaves the open trace folder. A second /perf in the same session finds the
        # folder with rows and returns True, without opening the mission again, so nothing is recorded after it.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.assertEqual(self.perfctl("decline").returncode, 0)
        self.perf("p95 must be under 200 ms")
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_PROOF": "off", "HOME": str(self.home)}):  # where the hooks noted that /perf was called
            self.assertTrue(trace.on(self.m, "s"), f"status={self.m.status()}")
        self.assertEqual(self.m.status(), "active")

    def test_a_command_from_another_session_does_not_go_into_a_closed_records_new_folder(self):
        # Session a's record is settled when session b calls /perf; the new folder belongs to b. trace.on only checks that
        # the session once called /perf, so a's next command is written into b's record.
        self.perf("p95 must be under 200 ms", session="a")
        self.bash("./ctl bench --json", p95(400), session="a")
        self.perf("p95 must be under 200 ms", session="b")
        self.bash("./ctl stats --json", p95(350), session="a")
        d = trace.folder(self.m)
        self.assertTrue(d is not None)
        commands = [r["cmd"] for r in read_jsonl(d / "log.jsonl")]
        self.assertNotIn("./ctl stats --json", commands, f"session a wrote into session b's record: {commands}")

    def test_work_that_fell_in_throughput_is_not_a_gain(self):
        # _worse only knows names matching MUST_NOT_RISE/FALL; a rate beside the metric is a work guard in D-037 (guards
        # adds throughput=min), but here a throughput fall from 100 to 10 passes as a p95 gain.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", json.dumps({"p95_ms": 400, "throughput": 100}))
        self.bash("./ctl set a 1", "ok")
        self.bash("./ctl bench --json", json.dumps({"p95_ms": 200, "throughput": 10}))
        self.stop()
        self.assertEqual(self.verdicts()[0]["verdict"], "reject", self.verdicts()[0]["reason"])

    def test_a_target_announced_by_the_change_command_is_not_a_measurement(self):
        # The change only announces a new target ("p95 target 100 ms -> 50 ms"); same_number matches it by the word p95
        # and _pair treats the pair as measured.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl apply plan", "new p95 target 100 ms -> 50 ms")
        self.stop()
        self.assertEqual(self.verdicts()[0]["verdict"], "void", self.verdicts()[0]["reason"])

    def test_a_finish_killed_after_it_gave_way_is_mended_before_the_next_command(self):
        # `finish` writes lent.json, gives the trace record away and puts the original in place; the light mission it starts
        # has no trace mark. Killed there, trace.on is false, so mended() never runs and the last version is not put back.
        import signal
        import time
        go, pidf = self.tmp / "go", self.tmp / "pid"
        original = f"import os, pathlib, time\npathlib.Path({str(pidf)!r}).write_text(str(os.getpid()))\nwhile not os.path.exists({str(go)!r}): time.sleep(0.02)\nprint(42)\n"
        (self.p / "app.py").write_text(original)
        self.perf("make app.py faster")
        self.edit("app.py", FAST)
        env = {**self.env, "AIPERF_GUARD_CGROUP": "off"}
        proc = subprocess.Popen([sys.executable, str(ROOT / "scripts/perfctl.py"), "finish", "faster", "--run", "python3 app.py", "--output", "-", "--less", "none"],
                                cwd=self.p, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        child = None
        try:
            deadline = time.time() + 4
            while time.time() < deadline and not (pidf.exists() and (self.p / "app.py").read_text() == original):
                if proc.poll() is not None:
                    break
                time.sleep(0.02)
            self.assertEqual((self.p / "app.py").read_text(), original, "finish never put the original in place")
            proc.kill()
            proc.wait()
            try:
                child = int(pidf.read_text())
            except (OSError, ValueError):
                child = None
            self.hook("pre_bash", tool_name="Bash", tool_input={"command": "./ctl info"}, tool_use_id="after")
            self.assertEqual((self.p / "app.py").read_text(), FAST, "a killed finish left an older version in the project")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if child is None:
                try:
                    child = int(pidf.read_text())
                except (OSError, ValueError):
                    child = None
            if child:
                try:
                    os.killpg(child, signal.SIGKILL)
                except OSError:
                    try:
                        os.kill(child, signal.SIGKILL)
                    except OSError:
                        pass

    def test_a_failed_start_does_not_close_the_trace_record(self):
        # cmd_start calls trace.replaced(m) before checking the goal, machine and recipe. A start that fails after that
        # has already stopped and archived the trace record, and leaves no mission at all.
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        r = self.perfctl("start", "faster", "--replace-record", "--run", "python3 app.py", "--output", "-", "--keep", "all", "--guard", "bad=nope:1")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.m.tracing(), f"a failed start closed the trace record: {r.stderr[-300:]}")

    def test_a_target_is_not_kept_bare_when_the_field_unit_is_unknown(self):
        # `_open` writes the user's number as the target before any measurement; when the measured field has no unit,
        # fields.target returns [] (D-037 F8: no target rather than a guess), but _name_the_number keeps the bare 200.
        # A value of 0.4 s then looks below a target of 200 and the report says the target is 200.
        self.perf("latency must be under 200 ms")
        self.bash("./ctl bench --json", json.dumps({"latency": 0.4}))
        self.stop()
        self.assertIsNone(self.m.raw()["slo"]["target"], "a target in ms was kept against a field of unknown unit")

    def test_a_command_that_never_ends_is_not_left_running_after_the_stop_timeout(self):
        # The Stop hook gives finish 540 s; on timeout it kills only the finish process. The program runs in its own
        # session (guard.run), so it keeps running after the timeout. STOP_S is shortened here; the child is killed after.
        import signal
        pidf = self.tmp / "pid"
        (self.p / "app.py").write_text("print(42)\n")
        self.perf("make app.py faster")
        self.bash("python3 app.py", "42\n")
        waiting = f"import os, pathlib, time\npathlib.Path({str(pidf)!r}).write_text(str(os.getpid()))\ntime.sleep(60)\n"
        self.edit("app.py", waiting)
        child = None
        try:
            with mock.patch.object(trace, "STOP_S", 3), mock.patch.dict(os.environ, dict(self.env, AIPERF_GUARD_CGROUP="off")):
                trace.stop(self.m, "s", "done", False)
            try:
                child = int(pidf.read_text())
            except (OSError, ValueError):
                child = None
            self.assertIsNotNone(child, "the never-ending program did not start before the timeout")
            alive = False
            if child:
                try:
                    os.kill(child, 0)
                    alive = True
                except OSError:
                    alive = False
            self.assertFalse(alive, f"the program (pid {child}) is still running after the Stop timeout")
        finally:
            if child is None:
                try:
                    child = int(pidf.read_text())
                except (OSError, ValueError):
                    child = None
            if child:
                try:
                    os.killpg(child, signal.SIGKILL)
                except OSError:
                    try:
                        os.kill(child, signal.SIGKILL)
                    except OSError:
                        pass


class OtherSideTest(Base):
    """The repairs in the other direction: what was right stays right."""

    def test_a_hit_rate_that_rises_and_a_miss_rate_that_falls_are_gains(self):
        for goal, name, was, now in (("make the cache hit rate better", "hit_rate", 20, 90), ("lower the miss rate", "miss_rate", 60, 10)):
            self.assertFalse(trace._judge((None, [was], []), (None, [now], []), name, trace._lower(name, None, goal))["verdict"] != "accept", goal)

    def test_a_change_and_then_a_measurement_in_one_line(self):
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        self.bash("./ctl set a 1 && ./ctl bench --json", "ok\n" + p95(150))
        self.stop()
        self.assertEqual([v["verdict"] for v in self.verdicts()], ["accept"])

    def test_a_python_program_that_was_changed_is_still_compared_by_itself(self):
        (self.p / "app.py").write_text(SLOW)
        self.perf("make app.py faster")
        self.bash("python3 app.py")
        self.edit("app.py", FAST)
        self.bash("python3 app.py")
        self.stop()
        self.assertEqual([v["verdict"] for v in self.verdicts()], ["accept"])

    def test_a_file_that_somebody_else_changed_is_named_and_left(self):
        (self.p / "app.py").write_text(SLOW)
        (self.p / "notes.py").write_text("A = 1\n")
        self.perf("p95 must be under 200 ms")
        self.bash("./ctl bench --json", p95(400))
        (self.p / "notes.py").write_text("A = 2\n")
        self.bash("./ctl set a 1", "ok")
        self.bash("./ctl bench --json", p95(100))
        self.stop()
        self.assertIn("left as it is: notes.py", (self.m.root / "reports/report.md").read_text())
        self.assertEqual([v["verdict"] for v in self.verdicts()], ["accept"])


if __name__ == "__main__":
    unittest.main()

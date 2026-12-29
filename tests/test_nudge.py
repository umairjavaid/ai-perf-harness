"""After /perf was called, a hook says beside a command's result what the record still lacks, and perfctl prints the nearest guide itself."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT
from test_agent_context import Api
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import liveload, nudge, scenarios  # noqa: E402
from aiperf.state import Mission  # noqa: E402


def setUpModule():
    """The light route step by step, as it works with the record of flag `trace` switched off (tests/test_trace.py has the other)."""
    was = os.environ.get("AIPERF_FLAG_TRACE")
    os.environ["AIPERF_FLAG_TRACE"] = "off"
    unittest.addModuleCleanup(lambda: os.environ.pop("AIPERF_FLAG_TRACE") if was is None else os.environ.update(AIPERF_FLAG_TRACE=was))


class NudgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.far = Path(tmp.name) / "far"
        self.far.mkdir()
        (Path(tmp.name) / "project").mkdir()
        self.s = Session(self, str(Path(tmp.name) / "project"))
        self.env = dict(os.environ, AIPERF_MEMORY_DIR=str(self.far / "store"), AIPERF_HOOK_PROFILE="minimal")

    def hook(self, script, **data):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/hooks" / script)], input=json.dumps(dict(data, cwd=str(self.s.dir), session_id="s1")), env=self.env,
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout else ""

    def ran(self, cmd, **more):
        return self.hook("post_bash.py", tool_name="Bash", tool_input={"command": cmd}, **more)

    def test_only_after_perf_was_called_and_not_after_every_command(self):
        self.assertEqual(self.ran("./jobctl status"), "")
        self.hook("prompt_submit.py", prompt="/aiperf:perf-status")
        self.assertEqual(self.ran("./jobctl status"), "")
        self.hook("prompt_submit.py", prompt="/aiperf:perf make the job faster")
        self.assertEqual(self.ran("ls -la"), "")  # reading the program comes first
        said = [self.ran("./jobctl status") for _ in range(4)]
        self.assertIn("no program in this folder, and none is needed", said[0])
        self.assertEqual(self.ran("python3 /x/perfctl.py scenario general"), "")  # reading a guide opens nothing, so the count goes on
        said += [self.ran("./jobctl status") for _ in range(8)]
        self.assertEqual([i for i, x in enumerate(said, 1) if "start \"<goal>\" --system" in x], list(nudge.IN_FULL))
        self.assertEqual([i for i, x in enumerate(said, 1) if not x], [11, 12])
        self.assertEqual(self.ran("./jobctl status", agent_id="a1"), "")

    def test_every_command_leaves_a_line_also_without_a_mission(self):
        log = self.s.dir / ".perf" / nudge.LOG
        self.ran("./jobctl set workers 8", tool_response={"stdout": "step 90 ms\n"})
        self.assertFalse(log.exists())  # only after /perf
        self.hook("prompt_submit.py", prompt="/perf make the job faster")
        self.ran("ls")
        self.ran("./jobctl set workers 8 --token=abcdefgh1234", tool_response={"stdout": "step 90 ms\n-> step 40 ms\n", "stderr": ""})
        text = log.read_text()
        self.assertIn("step 90 ms -> step 40 ms", text)
        self.assertNotIn("abcdefgh1234", text)
        self.assertIn("perfctl did not measure", text)
        self.assertEqual(len([x for x in text.splitlines() if x.startswith("- ")]), 1)
        self.assertIn(nudge.LOG, (self.s.dir / ".perf/.gitignore").read_text())
        (self.s.dir / "app.py").write_text("print(42)\n")
        self.s.run('start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')  # the folder is no obstacle
        self.s.run("report")
        self.assertIn("## Commands outside perfctl", (self.s.dir / ".perf/reports/report.md").read_text())

    def test_nothing_is_said_after_the_mission_was_closed(self):
        s = self.s
        (s.dir / "app.py").write_text("print(42)\n")
        self.hook("prompt_submit.py", prompt="/perf make this faster")
        s.run('start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')
        self.ran("python3 perfctl.py measure")
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        s.run('close --stopped "the user has enough"')
        self.assertEqual(self.ran("ls data && python3 other.py"), "")
        self.hook("prompt_submit.py", prompt="/perf and now the other program")
        self.assertIn("no mission is open", self.ran("python3 other.py"))

    def test_times_printed_outside_perfctl_are_asked_for(self):
        s = self.s
        (s.dir / "app.py").write_text("import time\ntime.sleep(0.2)\nprint(42)\n")
        self.hook("prompt_submit.py", prompt="/perf make this faster")
        s.run('start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        out = {"stdout": "load=0.15\nscore=0.05\n42\n"}
        self.assertIn("time -- <command>", self.ran("docker run x python3 /tmp/timed.py", tool_response=out))
        self.assertEqual(self.ran("docker run x python3 app.py", tool_response={"stdout": "42\n"}), "")

    def test_a_guide_says_first_how_to_open_the_mission(self):
        text = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "scenario", "slow-start"], cwd=self.s.dir, capture_output=True, text=True).stdout
        self.assertLess(text.index("start \"<goal>\" --system"), text.index("Measure first"))
        (self.s.dir / "app.py").write_text("print(42)\n")
        self.s.run('start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')
        text = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "scenario", "slow-start"], cwd=self.s.dir, capture_output=True, text=True).stdout
        self.assertTrue(text.startswith("Slow start"), text)

    def test_the_skill_tool_counts_as_calling_it(self):
        self.hook("post_bash.py", tool_name="Skill", tool_input={"skill": "aiperf:perf", "args": "x"})
        self.assertIn("no mission is open", self.ran("./jobctl status"))

    def test_the_command_that_just_measured_and_the_users_number_stand_in_the_start_line(self):
        self.env["AIPERF_FLAG_OPEN_RECORD"] = "off"  # with it on, the hook opens the record itself (next test)
        self.hook("prompt_submit.py", prompt="/perf bring the p95 under 30 ms, same answers")
        said = self.ran("./jobctl bench --short", tool_response={"stdout": '{"p95_ms": 41, "completed": 200, "ok": true}\n'})
        self.assertIn("--system --run './jobctl bench --short' --metric <one of them> --target <the number in the user's \"under 30 ms\">", said)
        self.assertIn("(p95_ms, completed)", said)
        self.assertEqual(nudge._measures("./jobctl bench", {"stdout": "p95 latency: 41 ms, completed 200 requests\n"})[1], ["p95_latency", "completed"])
        for cmd, out in (("python3 app.py", '{"p95_ms": 41}'), ("./jobctl set", "done")):
            self.assertEqual(nudge._measures(cmd, {"stdout": out}), ("", []), cmd)

    def test_the_measuring_command_is_found_in_a_line_of_several(self):
        out = {"stdout": '{"p95_ms": 41}'}
        for cmd, want in (("./jobctl bench | tail -1", "./jobctl bench"), ("./jobctl bench --json 2>&1 | head -40; ./jobctl info", "./jobctl bench --json"), ("for i in 1 2 3; do ./jobctl bench; done", "./jobctl bench"),
                          ("./jobctl info && ./jobctl bench | grep p95", "./jobctl bench"), ("echo hi; ./jobctl bench", "./jobctl bench"),
                          # alone it would measure something else, or nobody can tell which one measures
                          ("cd other && ./jobctl bench", ""), ("./jobctl set workers=4 && ./jobctl bench", ""), ("N=2; ./jobctl bench $N", ""), ("for i in 1 2; do ./jobctl bench --n $i; done", ""), ("./jobctl a; ./jobctl b", ""),
                          ("kubectl delete pod x; ./jobctl bench", "")):
            self.assertEqual(nudge._measures(cmd, out)[0], want, cmd)

    def test_the_record_opens_itself_when_nothing_has_to_be_guessed_and_can_be_declined(self):
        self.hook("prompt_submit.py", prompt="/perf make it nicer")  # which number?
        self.assertIn("no mission is open", self.ran("./jobctl bench", tool_response={"stdout": '{"p95_ms": 41, "p50_ms": 9, "completed": 200}'}))
        self.hook("prompt_submit.py", prompt="/perf bring the p95 under 30 ms, only through ./jobctl")
        said = self.ran("./jobctl bench", tool_response={"stdout": '{"p95_ms": 41, "errors": 0, "completed": 200}\n'})
        for text in ("a record is open", "measures `p95_ms`", "errors=max:0, completed=min:200", "is its target", "confirm-slo", "perfctl.py decline"):
            self.assertIn(text, said)
        raw = self.s.read(".perf/mission.json")
        self.assertEqual((raw["slo"]["target"], raw["in_system"], self.s.run("next")["action"]), (30.0, True, "intake"))  # the user still confirms
        self.ran("./jobctl bench", tool_response={"stdout": '{"p95_ms": 20, "errors": 0, "completed": 200}\n'})
        self.assertIn("p95_ms 41 to 20 over", nudge.readings(Mission(self.s.dir / ".perf")))
        self.s.run("decline")
        self.assertEqual(self.ran("./jobctl bench", tool_response={"stdout": '{"p95_ms": 19, "errors": 0, "completed": 200}\n'}), "")
        self.hook("prompt_submit.py", prompt="/perf and now the p95 again")
        self.assertIn("a record is open", self.ran("./jobctl bench", tool_response={"stdout": '{"p95_ms": 19, "errors": 0, "completed": 200}\n'}))

    def test_no_load_on_a_system_that_serves_live_users_before_the_user_allows_it(self):
        self.hook("prompt_submit.py", prompt="/perf make our endpoint faster")
        self.assertEqual(self.pre("./svcctl loadtest --rps 50")[0], 0)
        self.ran("./svcctl info", tool_response={"stdout": "endpoint: chat\nserves live users: 40 requests/s\n"})
        code, why = self.pre("./svcctl loadtest --rps 50")
        self.assertEqual((code, "serves live users" in why, "a copy or a staging system" in why), (2, True, True))
        for cmd, want in (("./svcctl metrics", 0), ("bash -c 'wrk -c 9 http://chat'", 2), ("python3 /h/perfctl.py start g --run './svcctl bench'", 2), ("./svcctl loadtest --help", 0)):
            self.assertEqual(self.pre(cmd)[0], want, cmd)
        self.s.run("allow-live-load --by dana", human=True)
        self.assertEqual(self.pre("./svcctl loadtest --rps 50")[0], 0)

    def test_real_traffic_in_the_users_words_leads_to_a_question_and_not_to_a_refusal(self):
        said = subprocess.run([sys.executable, str(ROOT / "scripts/hooks/prompt_submit.py")], input=json.dumps(dict(cwd=str(self.s.dir), session_id="s1", prompt="/perf the endpoint is slow under real traffic")),
                              env=self.env, capture_output=True, text=True).stdout
        self.assertIn('the user speaks of "real traffic"', said)
        self.assertEqual(self.pre("./svcctl loadtest --rps 5")[0], 0)

    def test_what_says_that_a_system_is_live(self):
        for text, live in (("it serves live users", True), ("this runs in production", True), ("a copy of the production cluster", False), ("it does not serve real users yet", False),
                           ("a staging system without live traffic", False), ("train the production model faster", False), ("make our production endpoint faster", True), ("it slows while serving live users", True),
                           ("slow under real traffic but fine in a quick test", False), ("Production traffic uses the same network", False), ("it shares the node with a production service", False)):
            self.assertEqual(bool(liveload.says_live(text)), live, text)

    def test_a_target_that_start_left_out_is_named_once_before_the_measurement(self):
        (self.s.dir / "app.py").write_text("print(42)\n")
        self.hook("prompt_submit.py", prompt="/perf make it at least 3x faster")
        start = 'start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5'
        self.s.run(start)
        self.assertIn('the user wrote "at least 3x faster"', self.ran("python3 /x/perfctl.py start x"))
        self.s.run(start + " --ratio 0.33")
        self.assertEqual(self.ran("python3 /x/perfctl.py start x"), "")

    def pre(self, cmd, **more):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/hooks/pre_bash.py")], input=json.dumps(dict(more, cwd=str(self.s.dir), session_id="s1", tool_name="Bash", tool_input={"command": cmd})),
                           env=self.env, capture_output=True, text=True)
        return r.returncode, r.stderr

    def test_numbers_that_are_no_target(self):
        for text, want in (("3 files, make it faster", None), ("p95 under 200 ms, please", "under 200 ms"), ("throughput > 1,000 req/s", "> 1,000 req/s"), ("run 2 times faster", "2 times faster"),
                           ("Serving on a 4x L40S node. Today p95 is 900 ms, we need it under 300 ms.", "under 300 ms"), ("run it on 8x A100", None), ("under real traffic p95 is 900 ms", None),
                           ("it is 3x slower than before", None), ("four GPUs are only 2.3x faster than one; we need the step under 69 ms", "under 69 ms"), ("make it 3x", "3x"), ("the target p95 is 250 ms", "target p95 is 250 ms"),
                           ("optimize fused<128>(Params), we need it under 5 ms", "under 5 ms"), ("over 8 GPUs it scales badly", None)):
            self.assertEqual(nudge.wanted(text), want, text)

    def test_a_change_of_the_system_asks_for_its_check(self):
        s, state, tool = self.s, self.far / "state.json", self.far / "jobctl"
        state.write_text('{"wait": 1600, "work": 400}')
        tool.write_text("#!/usr/bin/env python3\nimport json, sys\nf = %r\nd = json.load(open(f))\n"
                        "if sys.argv[1] == 'bench':\n    [print(json.dumps({'step_ms': sum(d.values()) + i, 'completed': 1})) for i in range(3)]\n"
                        "elif sys.argv[1] == 'report':\n    print('data wait %%s ms, compute %%s ms' %% (d['wait'], d['work']))\n"
                        "else:\n    d[sys.argv[2]] = int(sys.argv[3]); json.dump(d, open(f, 'w'))\n" % str(state))
        tool.chmod(0o755)
        self.hook("prompt_submit.py", prompt="/perf make the training step shorter")
        res = s.run(f'start "a cheaper nightly job" --system --run "{tool} bench" --metric step_ms --unit ms --guard completed=min:1 --keep "all data" --changes-with "{tool} set" '
                    "--device cpu --memory-gb 0.5")
        self.assertIn("general", res["about_the_guide"])
        self.assertIn("nothing is measured yet", self.ran(f"{tool} report"))
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        self.assertEqual(self.ran(f"{tool} report"), "")
        s.run(f"time -- {tool} report")
        res = s.run('left "data wait=1600" "compute=400" --from report-1')
        self.assertIn("[gpu-waits-for-data]", res["guide"][0])
        self.assertNotIn("guide", s.run("left"))  # once
        said = self.ran(f"cd /tmp && {tool} set wait 100")
        self.assertIn("that changed the system", said)
        self.assertIn('--part "data wait"', said)

    def test_a_program_gets_the_guide_for_programs_when_no_words_fit(self):
        (self.s.dir / "app.py").write_text("print(42)\n")
        res = self.s.run('start "make this faster" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')
        self.assertIn("[ordinary-program]", res["guide"][0])

    def test_the_nearest_guide(self):
        for words, want in {"the GPU idles while it waits for the next batch": "gpu-waits-for-data", "time to first token is 3 seconds": "slow-first-token",
                            "p99 latency spikes": "tail-latency", "training across nodes is slow": "weak-multi-node-scaling", "cold start of the pod": "slow-start"}.items():
            self.assertEqual(scenarios.closest(words), want, words)
        self.assertIsNone(scenarios.closest("make this faster"))
        every = [(q, s["id"]) for s in scenarios.load()["scenarios"] for q in s["seen_as"]]
        self.assertGreater(sum(scenarios.closest(q) == k for q, k in every) / len(every), 0.9)


@unittest.skipUnless(shutil.which("claude"), "Claude Code is not installed")
class LiveNudgeTest(unittest.TestCase):
    def test_claude_code_keeps_the_record_from_the_first_command_to_the_end_of_the_turn(self):
        """The real client against a stand-in for the model that runs one command after /aiperf:perf. No model is called."""
        import threading
        from http.server import ThreadingHTTPServer

        class OneCommand(Api):
            seen: list = []
            call = ("Bash", {"command": "uname -a && true", "description": "x"})
        srv = ThreadingHTTPServer(("127.0.0.1", 0), OneCommand)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as home:
                env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "AIPERF"))}
                env.update(HOME=home, ANTHROPIC_BASE_URL=f"http://127.0.0.1:{srv.server_port}", ANTHROPIC_API_KEY="none", NO_PROXY="127.0.0.1", AIPERF_HOOK_PROFILE="minimal")
                subprocess.run(["claude", "-p", "/aiperf:perf make the job faster", "--plugin-dir", str(ROOT), "--allowedTools", "Bash"], cwd=t, env=env, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=90)
                m = Mission(Path(t) / ".perf")
                ended, ran = (m.status(), m.raw()["stopped_because"]), (m.root / "trace/001/log.jsonl").read_text()
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual((ended[0], ended[1].split(".")[0]), ("stopped", "nothing was changed"))
        self.assertIn("uname -a", ran)


if __name__ == "__main__":
    unittest.main()

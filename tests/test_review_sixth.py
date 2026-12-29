"""Faults a sixth independent review found in 5195ef1..ab45024.

Each test fails on ab45024 because of one fault. The comment says what the right behaviour is and why.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT
from test_light import app, timers
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import ending, light, liveload, nudge, specialist  # noqa: E402
from aiperf.state import Mission, confirmed_hash, goal_problems, write_json  # noqa: E402


def setUpModule():
    """The light route step by step, as it works with the record of flag `trace` switched off (tests/test_trace.py has the other)."""
    was = os.environ.get("AIPERF_FLAG_TRACE")
    os.environ["AIPERF_FLAG_TRACE"] = "off"
    unittest.addModuleCleanup(lambda: os.environ.pop("AIPERF_FLAG_TRACE") if was is None else os.environ.update(AIPERF_FLAG_TRACE=was))


class SixthTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.proj = self.dir / "project"
        self.proj.mkdir()
        self.env = dict(os.environ, AIPERF_MEMORY_DIR=str(self.dir / "store"), AIPERF_HOOK_PROFILE="minimal")

    def hook(self, script, **data):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/hooks" / script)], input=json.dumps(dict(data, cwd=str(self.proj), session_id="s1")),
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def said(self, **data):
        r = self.hook("post_bash.py", **data)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout else ""

    def bash(self, cmd, out=""):
        return self.said(tool_name="Bash", tool_input={"command": cmd}, tool_response={"stdout": out})

    def pre(self, cmd):
        return subprocess.run([sys.executable, str(ROOT / "scripts/hooks/pre_bash.py")],
                              input=json.dumps({"cwd": str(self.proj), "session_id": "s1", "tool_name": "Bash", "tool_input": {"command": cmd}}),
                              env=self.env, capture_output=True, text=True)

    def perfctl(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "--perf-dir", str(self.proj / ".perf"), *args],
                              cwd=self.proj, env=self.env, capture_output=True, text=True)

    def mission(self, parts, *, system=True, title="training steps wait for storage", slo=None, baseline=None):
        perf = self.proj / ".perf"
        (perf / "recipes").mkdir(parents=True, exist_ok=True)
        raw = {"title": title, "mode": "light", "status": "active", **({"in_system": True} if system else {}), "changes_with": "jobctl set",
               "slo": slo or {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 100},
               "guards": [], "thresholds": {}, "budget": {}, "constraints": {"work_to_keep": ["all data"]}}
        write_json(perf / "mission.json", raw)
        write_json(perf / "baseline.json", baseline or {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0, "noise_pct": 0.5})
        write_json(perf / "recipes" / "main.json", {"command": ["jobctl", "bench"], "device": "cpu"})
        write_json(perf / "left.json", {"version": 0, "unexplained": round(1 - sum(s for _, s in parts), 4),
                                       "parts": [{"name": n, "share": s, "measured": True, "why": None} for n, s in parts]})
        return Mission(perf)

    # --- 1. the record that opens itself and decline ---

    def test_the_users_words_name_the_field_not_an_unrelated_one(self):
        # The user asked to reduce errors. Opening a mission that measures latency_ms (less is better) and guards errors
        # is the wrong field; either errors is measured (lower is better) or the reminder leaves the choice to the user.
        self.hook("prompt_submit.py", prompt="/perf reduce the error rate, only through ./jobctl")
        self.bash("./jobctl bench", '{"errors": 3, "latency_ms": 50, "completed": 200}\n')
        p = self.proj / ".perf/mission.json"
        if p.exists():
            self.assertNotEqual(json.loads(p.read_text())["slo"]["outcome_metric"], "latency_ms")

    def test_a_help_command_does_not_open_the_record(self):
        # `bench --help` prints usage or an example JSON line; it measures nothing. A record must not be opened with
        # `--run "./svcctl bench --help"`, which `perfctl measure` would then run as the measuring command.
        self.hook("prompt_submit.py", prompt="/perf bring the p95 under 30 ms")
        said = self.bash("./svcctl bench --help", 'Examples:\n{"p95_ms": 41, "errors": 0, "completed": 200}\n')
        self.assertFalse((self.proj / ".perf/mission.json").exists(), said)
        self.assertNotIn("a record is open", said)

    def test_a_changing_command_does_not_open_the_record(self):
        # `jobctl set` changes the system (the same shape as the tests' jobctl tool). Opening the record with it as the
        # measuring command makes `perfctl measure` repeat the change to get its baseline, and records no measurement.
        self.hook("prompt_submit.py", prompt="/perf bring the p95 under 30 ms")
        self.bash("./jobctl set workers 8", '{"p95_ms": 41, "errors": 0, "completed": 200}\n')
        p = self.proj / ".perf/mission.json"
        self.assertFalse(p.exists() and json.loads(p.read_text()).get("started_with", {}).get("command") == "./jobctl set workers 8")

    def test_calling_perf_through_the_skill_tool_ends_decline(self):
        # A test already says the Skill tool counts as calling /perf. D-033: decline ends when /perf is called again.
        # The prompt hook removes `.perf/declined`; the Skill path must do the same, or reminders never come back.
        self.hook("prompt_submit.py", prompt="/perf bring the p95 under 30 ms")
        self.assertEqual(self.perfctl("decline").returncode, 0)
        self.assertTrue((self.proj / ".perf/declined").exists())
        self.hook("post_bash.py", tool_name="Skill", tool_input={"skill": "aiperf:perf", "args": "again"})
        said = self.bash("./jobctl bench", '{"p95_ms": 41, "errors": 0, "completed": 200}\n')
        self.assertFalse((self.proj / ".perf/declined").exists())
        self.assertIn("a record is open", said)

    def test_after_decline_nothing_asks_about_a_claim(self):
        # `perfctl decline`: "nothing is asked or reminded any more until /perf is called again". ending.ask still sends
        # Claude back for a gain claim when the stopped mission has a baseline (recorded 1 times), after the user declined.
        perf = self.proj / ".perf"
        write_json(perf / "mission.json", {"title": "faster", "mode": "light", "status": "active",
                                           "slo": {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 100},
                                           "guards": [], "thresholds": {}, "budget": {}, "constraints": {}})
        write_json(perf / "baseline.json", {"iteration": 0, "metric": "step_ms", "direction": "lower", "unit": "ms", "median": 1000.0})
        (perf / "baselines.jsonl").write_text(json.dumps({"iteration": 0, "median": 1000.0}) + "\n")
        self.hook("prompt_submit.py", prompt="/perf make it faster")
        self.assertEqual(self.perfctl("decline").returncode, 0)
        with mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(self.dir / "store")}):
            self.assertIsNone(ending.ask(Mission(perf), "s1", "It is 2x faster now"))

    # --- 2. no load on live systems ---

    def test_the_users_later_words_that_the_system_is_live_refuse_load(self):
        # D-033: user, goal or the system's output says it serves live users. The user's words arrive on every prompt,
        # not only on the first /perf one; a later "it serves live users" must still refuse a load generator.
        self.hook("prompt_submit.py", prompt="/perf make our endpoint faster")
        self.hook("prompt_submit.py", prompt="by the way, it serves live users, please be careful")
        r = self.pre("./svcctl loadtest --rps 50")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("live users", r.stderr)

    def test_a_command_hidden_in_command_substitution_is_judged(self):
        # livecheck.segments splits `$(...)` at `$` and `(`, so the subcommand is not marked nested and vanishes.
        # Bash runs it: this bypasses both the human-only allow-live-load gate and the no-load-on-live gate.
        self.hook("prompt_submit.py", prompt="/perf it serves live users, make it faster")
        for cmd in ("python3 scripts/perfctl.py $(echo allow-live-load) --by claude", "$(echo wrk) -c 9 http://chat"):
            r = self.pre(cmd)
            self.assertEqual(r.returncode, 2, f"{cmd}: {r.stderr}")

    def test_reading_statistics_named_load_is_allowed_on_a_live_system(self):
        # D-033's refusal offers the numbers the system has recorded already, which may be read now. Reading a metric
        # whose name contains "load" puts no load anywhere; WORDS matches any argument token, not a load generator.
        self.hook("prompt_submit.py", prompt="/perf it serves live users, make it faster")
        r = self.pre("./svcctl metrics cpu-load")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_file_named_like_a_load_tool_is_not_a_load(self):
        # `stat wrk` reads a file whose name happens to be a load tool. Only a program actually run as wrk is load; the
        # check `any(basename in TOOLS for t in toks)` matches any argument or path in the line.
        self.hook("prompt_submit.py", prompt="/perf it serves live users, make it faster")
        r = self.pre("stat wrk")
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- 3. the goal check before the first change ---

    def test_a_rate_target_also_says_what_the_parts_allow(self):
        # D-033: before the first change `next` says how many times faster, what the parts allow, and asks for the
        # hardware limit. With more is better, reach computes the factor but `if doc and lower` skips the parts entirely.
        perf = self.proj / ".perf"
        m = self.mission([("waiting for storage reads", 0.6), ("other", 0.3)],
                         slo={"outcome_metric": "tokens_per_s", "direction": "higher", "unit": None, "target": 10000},
                         baseline={"iteration": 0, "metric": "tokens_per_s", "direction": "higher", "unit": None, "median": 1000.0, "noise_pct": 0.5})
        text = light.reach(m)
        self.assertIn("gone altogether", text)
        self.assertIn("2.5 times", text)

    def test_a_part_share_of_one_does_not_crash_the_goal_check(self):
        # A share rounded to 1.0 (a single part timed at the whole run) with a large target passes the guard
        # `min(top["share"], 0.999)` but then divides by 1 - top["share"] in the message, crashing `perfctl next`.
        m = self.mission([("load", 1.0)], slo={"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 0.5})
        self.assertIsInstance(light.reach(m), str)

    def test_a_zero_target_is_refused_or_called_unreachable(self):
        # A target of zero for a lower-is-better time is impossible; start accepts it and reach returns "" as if no
        # target had been named, so `next` says nothing about it before the first change.
        slo = {"outcome_metric": "step_ms", "direction": "lower", "unit": "ms", "target": 0}
        m = self.mission([], slo=slo)
        self.assertTrue(goal_problems({"slo": slo}) or light.reach(m))

    # --- 4. the shorter path for small programs ---

    def test_measure_time_runs_when_the_original_was_measured_already(self):
        # `measure --time "<copy>"` promises to run the copy with timers and record its part times. After a measurement
        # (or a first measure --time whose timers failed) `had` is true, so the --time command is silently not run.
        s = Session(self, str(self.proj))
        (s.dir / "app.py").write_text(app(0.4, 0.1))
        s.run('start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        copy = self.dir / "copy.py"
        copy.write_text(timers(load=0.4, score=0.1) + f"open(r'{s.dir}/out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n")
        s.run(f'measure --time "python3 {copy}"')
        self.assertTrue((s.dir / ".perf/left.json").exists())

    # --- 5. overlapping part times ---

    def test_a_total_beside_small_parts_is_not_itself_a_part(self):
        # `overall` is the total of the run printed beside its parts (the old _whole word list drops it). The new
        # `fits` check passes 0.0 to _whole when the shares add to 1, so a huge total-named line is kept as the largest part.
        perf = self.proj / ".perf"
        self.mission([])
        doc = light.list_times(Mission(perf), {"overall": 0.99, "load": 0.01})
        self.assertEqual([p["name"] for p in doc["parts"]], ["load"])

    # --- 6. the rest ---

    def test_a_failed_try_at_a_tied_part_does_not_take_the_largest_open_part_s_call(self):
        # D-032: next names one specialist for the largest open part. With two parts of 50% and one rejected try, the
        # tried part is no longer open; `p["share"] > share` is strict, so the tried part wins over the open one.
        m = self.mission([("waiting for storage reads", 0.5), ("memory copies between host and gpu", 0.5)])
        raw = json.loads((m.root / "mission.json").read_text())
        write_json(m.root / "approvals" / "mission.json",
                   {"slo_confirmed": {"by": "u", "at": "2026-01-01T00:00:00+00:00", "hash": confirmed_hash(raw), "slo": raw["slo"]}})
        with (m.root / "ledger.jsonl").open("a") as f:
            f.write(json.dumps({"iteration": 1, "bottleneck": "waiting for storage reads", "share": 0.5, "change": "a try", "before": 1000.0,
                                "after": 1000.0, "gain_pct": 0.0, "verdict": "reject", "at": "2026-01-01T00:01:00+00:00"}) + "\n")
        d = specialist.due(Mission(m.root))
        self.assertEqual((d.get("part"), d.get("agent")), ("memory copies between host and gpu", "kernel-optimizer"))

    # --- added with the repairs ---

    def test_what_puts_load_on_a_system_and_what_only_names_it(self):
        for cmd in ("wrk -c 9 http://a", "python3 -m locust -f x", "docker run --rm img wrk -c 9 http://a", "kubectl exec pod -- hey http://a", "./svc exec host1 wrk -t2",
                    "./svc run loadtest", "./svc load", "./svc run-load", "./svc bench", "./svc status; ./svc soak"):
            self.assertTrue(liveload.puts_load(cmd), cmd)
        for cmd in ("./svc metrics load", "./svc show bench", "./svc stats --rate 5m", "python3 analyze.py ab", "curl -s http://a/metrics"):
            self.assertIsNone(liveload.puts_load(cmd), cmd)

    def test_the_field_that_the_words_name(self):
        fields = {"errors": 3, "latency_ms": 50, "completed": 200}
        for goal, field in (("make it faster without errors", "latency_ms"), ("cut latency, keep errors low", "latency_ms"), ("improve it", "latency_ms"), ("reduce errors", None), ("reduce the error rate", None)):
            self.assertEqual(nudge._metric(goal, {k: {"value": v, "unit": None} for k, v in fields.items()})[0], field, goal)

    def test_only_a_measuring_command_is_taken_for_one(self):
        out = {"stdout": '{"p95_ms": 41, "errors": 0, "completed": 200}'}
        for cmd in ("./svc bench", "./svc measure --json"):
            self.assertEqual(nudge._measures(cmd, out)[0], cmd)
        for cmd in ("./svc bench -h", "./svc help bench", "./svc set-workers 8", "./svc run --set a=1", "python3 -c 'print(1)'"):
            self.assertEqual(nudge._measures(cmd, out)[0], "", cmd)


if __name__ == "__main__":
    unittest.main()

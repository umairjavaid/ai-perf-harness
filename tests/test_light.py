"""The light route: a whole mission without a model (hooks included), and the rules that decide which version is kept."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, ROOT, machine_path, perfctl
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import light, outputs, snapshot  # noqa: E402
from aiperf.state import Mission  # noqa: E402

TH = {"noise_multiple": 2.0, "min_effect_pct": 1.0}
APP = '''import json
import time


def load():
    time.sleep(LOAD)
    return list(range(100))


def score(xs):
    time.sleep(SCORE)
    return sum(xs)


with open("out.json", "w") as f:
    json.dump({"total": score(load())}, f)
'''


def app(load, score):
    return APP.replace("LOAD", str(load)).replace("SCORE", str(score))


def timers(**parts):
    """A scratch copy with timers: it prints the time of each part."""
    return "import time\nt = time.time()\n" + "".join(f"time.sleep({v})\nprint('{k}={v}')\n" for k, v in parts.items())


def judge(before, after, output_ok=True, **kw):
    runs = [{"outcome": {"values": v}, "guards": {}} for v in (before, after)]
    if kw.pop("rounds", False):
        for r in runs:
            r["rounds"] = [{"before": b, "after": a} for b, a in zip(before, after)]
    out = {"name": "output_match", "held": output_ok, "check": "x"}
    return light.judge(*runs, TH, kw.pop("direction", "lower"), [], out, **kw)["verdict"]


class JudgeTest(unittest.TestCase):
    def test_a_clear_gain_counts_only_with_the_same_answer(self):
        self.assertEqual(judge([10, 10.1, 9.9], [5, 5.1, 4.9]), "accept")
        self.assertEqual(judge([10, 10.1, 9.9], [5, 5.1, 4.9], output_ok=False), "reject")
        self.assertEqual(judge([100, 101, 99], [200, 201, 199], direction="higher"), "accept")

    def test_small_old_or_overlapping_gains_run_in_turn(self):
        self.assertEqual(judge([10, 10.1, 9.9], [9, 9.1, 8.9]), "turns")
        self.assertEqual(judge([10, 10.1, 9.9], [5, 5.1, 4.9], is_fresh=False), "turns")
        self.assertEqual(judge([10, 10.1, 5], [6, 7.9, 5.9]), "turns")

    def test_without_turns_only_a_clear_gain_counts(self):
        self.assertEqual(judge([10, 10.1, 9.9], [9, 9.1, 8.9], turns=False), "reject")

    def test_rounds_must_agree(self):
        self.assertEqual(judge([10, 10.1, 9.9], [9, 9.1, 8.9], rounds=True), "accept")
        self.assertEqual(judge([10, 10.1, 9.9], [9, 10.2, 8.9], rounds=True), "reject")

    def test_slower_is_rejected_and_two_runs_are_not_enough(self):
        self.assertEqual(judge([10, 10.1, 9.9], [12, 12.1, 11.9]), "reject")
        self.assertEqual(judge([10, 10.1], [5, 5.1]), "void")


class RoundsTest(unittest.TestCase):
    """Rounds in turn: the gain per round decides, with a fixed number of looks."""

    def tries(self, gain, noise=0.05, n=400):
        import random
        rnd, kept = random.Random(7), 0
        for _ in range(n):
            rounds = []
            for _ in range(light.LOOKS[-1]):
                rounds.append({"before": rnd.gauss(1, noise), "after": rnd.gauss(1 - gain, noise)})
                runs = [{"outcome": {"values": [r[k] for r in rounds]}, "guards": {}, "rounds": rounds} for k in ("before", "after")]
                if light.settled(*runs, TH, "lower"):
                    break
            kept += light.judge(*runs, TH, "lower", [], None)["verdict"] == "accept"
        return kept / n

    def test_real_gains_are_kept_and_equal_versions_are_not(self):
        self.assertGreater(self.tries(0.10), 0.9)  # the old rule dropped about 7 of 10 of these
        self.assertLess(self.tries(0), 0.05)

        self.assertLess(self.tries(0, noise=0.08, n=1500), 0.03)

    def test_rounds_that_a_call_ended_early_keep_nothing(self):
        rounds = [{"before": 10, "after": 8}] * 4
        runs = [{"outcome": {"values": [r[k] for r in rounds]}, "guards": {}, "rounds": rounds, "looks": "open"} for k in ("before", "after")]
        res = light.judge(*runs, TH, "lower", [], None)
        self.assertEqual((res["verdict"], res["flags"]), ("reject", ["undecided"]))
        self.assertIn("given up", res["reason"])


class SharesTest(unittest.TestCase):
    def test_the_time_that_parts_are_shares_of(self):
        def whole(found, **base):
            return light.whole_seconds({"metric": "seconds", "median": 2.0, "unit": None, "direction": "lower", **base}, 9.0, found)
        self.assertEqual(whole({"a": 1.0}), 2.0)
        self.assertEqual(whole({"a": 1.0, "setup": 5.0}), 2.0)
        self.assertEqual(whole({"a": 5.0}), 9.0)  # added up over many requests: the command's time, as before
        self.assertEqual(whole({"a": 0.1}, metric="latency_ms", median=200.0), 0.2)
        self.assertEqual(whole({"a": 0.1}, metric="p99", unit="ms", median=200.0), 0.2)
        self.assertEqual(whole({"a": 0.1}, metric="tokens_per_s", direction="higher"), 9.0)
        self.assertEqual(whole({"a": 0.1}, metric="loss"), 9.0)

    def test_commands_that_compile_the_program(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "bench.sh").write_text("# make sure\ndocker compose run --build app\n")
            (Path(t) / "plain.sh").write_text("# make\npython3 app.py --cc 3\ndocker run app\n")
            for cmd, want in (("sh bench.sh", True), ("sh plain.sh", False), ("cargo run --release", True), ("make bench", True), ("./app", False),
                              ("python3 makefile_reader.py", False), ("bash -c 'g++ -O2 a.cc && ./a.out'", True)):
                self.assertEqual(light.builds_itself({"command": cmd.split()}, t), want, cmd)


class ReadTimesTest(unittest.TestCase):
    def test_metrics_where_more_is_better(self):
        for name in ("tokens_per_s", "throughput_rps", "goodput", "cache_hit_rate", "gpu_util_pct"):
            self.assertTrue(light.RATE.search(name), name)
        for name in ("p95_ms", "seconds", "step_ms", "cost_usd", "error_rate", "ms_per_step", "futile"):
            self.assertFalse(light.RATE.search(name), name)

    def test_lines_that_name_a_part(self):
        text = "load=0.5\npart score = 250 ms\nscore: 0.05 s\n{\"write\": 0.1, \"name\": \"x\"}\nrows=1000\nhello world\n"
        self.assertEqual({k: round(v, 3) for k, v in light.read_times(text, 1.0).items()}, {"load": 0.5, "score": 0.3, "write": 0.1})

    def test_json_ml_metrics_are_not_scraped_as_part_times(self):
        text = "forward=5.0\nbackward=9.8\n{\"steps\": \"80\", \"loss_last20\": 7.0852, \"val_loss\": 7.0845, \"accuracy\": 0.91}\n"
        self.assertEqual(light.read_times(text, 20.0), {"forward": 5.0, "backward": 9.8})

    def test_dominant_part_slightly_above_whole_is_not_dropped_as_total(self):
        from aiperf.state import Mission, write_json
        with tempfile.TemporaryDirectory() as d:
            perf = Path(d) / ".perf"
            perf.mkdir(parents=True)
            m = Mission(perf)
            write_json(m.mission_path, {"id": "m", "mode": "light", "status": "active", "slo": {"outcome_metric": "wall_seconds", "direction": "lower"}})
            write_json(m.baseline_path, {"iteration": 0, "median": 2.45})
            doc = light.list_times(m, {"pool_imap_ipc_and_encode": 1.03, "digest_update": 0.04, "pool_start": 0.001})
            self.assertIsNotNone(doc)
            names = {x["name"] for x in doc["parts"]}
            self.assertIn("pool_imap_ipc_and_encode", names)
            self.assertLess(doc["unexplained"], 0.1)
            # A genuine duplicate total beside parts that sum to it is still dropped.
            doc2 = light.list_times(m, {"run": 1.01, "load": 0.55, "compute": 0.45})
            self.assertIsNotNone(doc2)
            self.assertNotIn("run", {x["name"] for x in doc2["parts"]})


class LightMissionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Session(self, tmp.name)
        self.app = self.s.dir / "app.py"
        self.app.write_text(app(0.5, 0.3))

    def start(self, run="python3 app.py", more="--output out.json"):
        return self.s.run(f'start "faster scoring" --keep "loads the scores" --run "{run}" {more} --device cpu --memory-gb 0.5')

    def time_parts(self, tried="", answer=True, **parts):
        """Time a scratch copy that prints these times and, with `answer`, writes the result file beside itself like the program."""
        out = self.s.dir / "out.json"
        with tempfile.TemporaryDirectory() as t:
            gives = f"open(r'{t}/out.json', 'w').write({out.read_text()!r})\n" if answer and out.exists() else ""
            (Path(t) / "copy.py").write_text(timers(**parts) + gives)
            return self.s.run(f"time {tried} -- python3 {t}/copy.py")

    def confirm(self):
        self.s.run("confirm-slo --by tester", human=True)

    def test_from_the_goal_to_the_report(self):
        s = self.s
        res = self.start()
        self.assertIn("confirm-slo", res["for_the_user_only"])
        self.assertIn("No number was asked for", res["goal"])
        self.assertEqual(s.run("next")["action"], "intake")
        s.write("app.py", app(0, 0), refused=True)  # not before the original is timed
        s.env["AIPERF_FLAG_PROVISIONAL_GOAL"] = "off"  # with it on, the measurement goes on with a provisional goal (tests/test_provisional.py)
        self.assertIn("confirm", s.run("measure", ok=False))
        del s.env["AIPERF_FLAG_PROVISIONAL_GOAL"]
        self.confirm()
        self.assertIn("perfctl measure", s.write("app.py", app(0, 0), refused=True))  # nor before the original is timed
        self.assertIn("perfctl measure", s.run("check early", ok=False))
        res = s.run("measure")
        self.assertGreater(res["original"], 0.7)
        self.assertEqual(s.run("stats .perf/runs/base.json")["median"], res["original"])
        self.assertIn("one run file", s.run("stats app.py", ok=False))

        self.assertEqual(s._hook("pre_bash", tool_input={"command": "time python3 app.py"}).returncode, 0)  # known to be small now

        # Edits are free now: no contract, no agent, several files at once.
        s.write("app.py", app(0.05, 0.3))
        s.write("notes.py", "x = 1\n")
        r = s.stop()
        self.assertEqual((r.returncode, s.stop().returncode), (2, 0))
        self.assertIn("perfctl check", r.stderr)
        (s.dir / "notes.md").write_text("the user's own file")
        res = s.run('check "load once" --part load=0.5 --less none')
        self.assertEqual(res["verdict"], "kept", res)
        self.assertGreater(res["times_better"], 1.5)
        v = s.read(".perf/verdicts/001.json")
        self.assertEqual((v["verdict"], sorted(v["files"])), ("accept", ["app.py", "notes.py"]))
        self.assertEqual((v["measured"], v["claimed"][0]["part"]), ([], "load"))  # nobody but Claude saw that time
        self.assertIn("load", res["claimed_not_measured"])

        # A faster version with another answer is dropped, kept as a copy, and can be brought back for a repair.
        wrong = app(0.05, 0.01).replace("sum(xs)", "sum(xs) + 1")
        s.write("app.py", wrong)
        res = s.run('check "score faster" --part load=0.1 --less none')
        self.assertEqual((res["verdict"], res["put_back"]), ("not kept", ["app.py"]))
        self.assertIn("result is not the same", res["reason"])
        self.assertEqual(self.app.read_text(), app(0.05, 0.3))
        s.run("use 2")
        self.assertEqual(self.app.read_text(), wrong)
        s.write("app.py", app(0.05, 0.01))
        self.assertEqual(s.run('check "score faster, sum repaired" --part load=0.1 --less none')["verdict"], "kept")

        # A crash judges nothing and leaves the files alone; `use best` drops them.
        s.write("app.py", "raise SystemExit(1)\n")
        self.assertIn("as you left them", s.run('check "broken" --part load=10% --less none', ok=False))
        self.assertEqual(self.app.read_text(), "raise SystemExit(1)\n")
        self.assertIn("not measured", s.run("close --left x", ok=False))
        s.run("use best")
        self.assertEqual(self.app.read_text(), app(0.05, 0.01))
        self.assertIn("no program file differs", s.run('check "nothing" --part load=10% --less none', ok=False))

        self.assertIn("parts of the best version are not known", s.run("close", ok=False))
        res = s.run('left "load=90%" "start-up=9%" --why "load=not ours: a fixed wait of the task" --why "start-up=Python"')
        self.assertIn("only claimed", res["next"])
        base = s.read(".perf/baseline.json")["median"]
        self.time_parts(load=round(base * 0.9, 4), start=round(base * 0.05, 4))
        res = s.run('left load start --why "load=not ours: a fixed wait of the task"')
        self.assertIn("perfctl close", res["next"])
        res = s.run("close")
        self.assertEqual(res["status"], "done")
        self.assertGreater(res["original_and_best_in_turn"]["times_better"], 2)
        self.assertEqual(self.app.read_text(), app(0.05, 0.01))
        report = (s.dir / ".perf/reports/report.md").read_text()
        to = Path(tempfile.mkdtemp(dir=s.dir.parent)) / "again"  # any version can be run again, also a dropped one
        self.addCleanup(shutil.rmtree, to.parent, True)
        text = perfctl(s.dir / ".perf", "reproduce", "2", "--to", to).stdout
        self.assertIn("Decision: reject", text)
        self.assertIn("score faster", text)
        self.assertEqual([(to / x / "app.py").read_text() for x in ("before", "after")], [app(0.05, 0.3), wrong])
        for text in ("load once", "Closing comparison", "not ours"):
            self.assertIn(text, report)
        self.assertEqual(s.stop().returncode, 0)
        self.assertIn("ok", s.run("verify"))
        self.assertFalse((s.dir / ".perf/delegations.jsonl").exists())
        self.assertFalse((s.dir / ".perf/profiles.jsonl").exists())  # nobody needed a profiler
        self.assertIn("load once", " ".join(self.start()["tried_here_before"]))  # the next goal, in the same project
        self.assertEqual(s.run("next")["action"], "intake")

    def test_a_mission_keeps_its_records_in_a_folder_named_like_a_key(self):
        self.whole_mission("hf_inference_server")

    def test_a_mission_keeps_its_records_in_an_ordinary_folder(self):
        self.whole_mission("inference_server")

    def test_a_mission_keeps_its_records_below_two_such_folders(self):
        self.whole_mission("npm_server/sk-learn-pipeline-with-a-very-long-name-v2")

    def whole_mission(self, folder):
        s = Session(self, str(Path(self.s.dir) / folder))
        s.dir.mkdir(parents=True)
        self.s, name = s, "hf_generate_benchmark.py"
        prog, helper = s.dir / name, s.dir / "npm_install_all_packages.py"
        other = s.dir / "sk-FlashAttention2-Llama-3-8B-results-2026.py"
        prog.write_text(app(0.5, 0.3))
        helper.write_text("x = 1\n")
        other.write_text("y = 1\n")
        self.start(run=f"python3 {name}")
        self.confirm()
        s.run("measure")
        s.write(name, app(0.05, 0.3))
        self.assertEqual(s.run(f'check "load once in {name}" --part load=0.5 --less none')["verdict"], "kept")
        good = prog.read_text()
        for text, why in ((app(0.05, 0.01).replace("sum(xs)", "sum(xs) + 1"), "result is not the same"), (app(0.05, 0.6), "")):  # wrong, then slower
            s.write(name, text)
            s.write(helper.name, "x = 2\n")
            s.write(other.name, "y = 2\n")
            res = s.run('check "score" --part score=0.1 --less none')
            self.assertEqual((res["verdict"], sorted(res["put_back"])), ("not kept", sorted([name, helper.name, other.name])))
            self.assertIn(why, res["reason"])
            self.assertEqual((prog.read_text(), helper.read_text(), other.read_text()), (good, "x = 1\n", "y = 1\n"))
        s.run("use 2")
        self.assertIn("+ 1", prog.read_text())
        s.run("use best")
        self.assertEqual((prog.read_text(), helper.read_text()), (good, "x = 1\n"))
        self.time_parts(load=0.05, score=0.3, start=round(max(s.read(".perf/baseline.json")["median"] - 0.35, 0.01), 4))  # start-up is slow on a busy machine
        s.run('left load score start --why "load=the user\'s own data" --why "score=11.8 of 12 GB/s" --why "start=Python itself"')
        self.assertEqual(s.run("close")["status"], "done")
        self.assertIn("ok", s.run("verify"))
        self.assertEqual(s.read(".perf/verdicts/001.json")["files"], {name: "modified"})
        report = (s.dir / ".perf/reports/report.md").read_text()
        self.assertIn(name, report)
        rows = [s.read(f".perf/verdicts/00{n}.json")["files"] for n in (2, 3)]
        self.assertEqual([set(r) for r in rows], [{name, helper.name, other.name}] * 2)
        self.assertEqual(s.read(".perf/recipes/main.json")["command"][-1], name)
        for f in (s.dir / ".perf").rglob("*"):
            if f.is_file():
                self.assertNotIn(b"[removed]", f.read_bytes(), f)

    def test_a_small_gain_is_decided_in_turn_and_a_useless_change_is_dropped(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.42, 0.3))
        res = s.run('check "a little less" --part load=0.1 --less none')
        self.assertEqual(res["verdict"], "kept", res)
        self.assertIn(len(s.read(".perf/verdicts/001.json")["outcome"]["round_gains_pct"]), light.LOOKS)  # 3 when quiet, more on a busy machine
        same = app(0.42, 0.3)
        s.write("app.py", same + "# nothing\n")
        self.assertEqual(s.run('check "a comment" --part load=0.1 --less none')["verdict"], "not kept")
        self.assertEqual(self.app.read_text(), same)
        s.write("app.py", same + "# still nothing\n")
        res = s.run('check "another comment" --part load=0.1 --less none')
        self.assertIn("perfctl time", res["next"])  # never told to give up before the second pass
        self.assertIn("aiperf:research-scout", [x["agent"] for x in s.run("stuck")["specialists"]])

    def test_the_answer_can_be_what_the_program_prints(self):
        s = self.s
        self.app.write_text("import time\ntime.sleep(0.3)\nprint('total', 42)\n")
        self.start(more="--output -")
        self.confirm()
        s.run("measure")
        s.write("app.py", "import time\nprint('total', 41)\n")
        self.assertEqual(s.run('check "guess" --part load=0.1 --less none')["verdict"], "not kept")
        s.write("app.py", "print('total', 42)\n")
        self.assertEqual(s.run('check "no wait" --part load=0.1 --less none')["verdict"], "kept")

    def test_a_program_that_disagrees_with_itself_is_refused(self):
        self.app.write_text("import time\nprint(time.time())\n")
        self.start(more="--output -")
        self.confirm()
        self.assertIn("same answer twice", self.s.run("measure", ok=False))

    def test_a_benchmark_with_its_own_metric_and_guard(self):
        s = self.s
        s.write(".perf/bench/load.py", "import json, app2\nfor i in range(3):\n    print(json.dumps({'ms': app2.MS + i / 100, 'errors': 0}))\n")
        (s.dir / "app2.py").write_text("MS = 2000\n")
        self.start(run="python3 .perf/bench/load.py", more="--metric ms --unit ms --guard errors=max:0 --target 1200")
        self.confirm()
        s.run("measure")
        s.write("app2.py", "MS = 1000.0\n")  # another size: Python would reuse the bytecode of a file with the same size and second
        why = s.run('check "halved" --part load=0.1 --less none', ok=False)  # this program only says that it is faster, by far more than its start varies
        self.assertIn("whole run only by", why)
        res = s.run('check "halved" --part load=0.1 --less none --because "the test program prints a fixed number"')
        self.assertEqual((res["verdict"], "target" in res), ("kept", False), res)
        s.write(".perf/bench/load.py", "print('{\"ms\": 1, \"errors\": 0}\\n' * 3)")  # a benchmark made easier does not count
        s.write("app2.py", "MS = 900\n")
        self.assertIn("benchmark script changed", s.run('check "cheat" --part load=0.1 --less none', ok=False))

    def test_start_names_a_variable_the_program_will_not_get(self):
        (self.s.dir / "client").write_text("#!/bin/sh\ncurl -H $SHOP_TOKEN\n")
        with mock.patch.dict(os.environ, SHOP_TOKEN="x"):
            self.assertIn("SHOP_TOKEN", self.start()["not_given_to_the_program"])

    def test_an_answer_check_is_required(self):
        self.assertIn("--output", self.s.run('start "x" --run "python3 app.py"', ok=False))

    def test_handing_over_to_the_team_keeps_the_confirmation_but_not_the_other_way_round(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.run("mode quick")
        self.assertTrue(Mission(s.dir / ".perf").mission()["confirmed_by_user"])
        self.assertIn("no experiment contract is open", s.write("app.py", app(0, 0), refused=True))
        doc = s.read(".perf/mission.json")
        s.write(".perf/mission.json", dict(doc, mode="full"))
        self.assertTrue(Mission(s.dir / ".perf").mission()["confirmed_by_user"])
        self.s.run("confirm-slo --by tester", human=True)
        s.write(".perf/mission.json", dict(doc, mode="light"), told=True)
        self.assertTrue(Mission(s.dir / ".perf").mission()["confirmation_stale"])

    def test_a_check_that_was_cut_off_is_repaired(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.1))
        m = Mission(s.dir / ".perf")
        snapshot.take(m, 1, "after")
        snapshot.swap(m, 1, "before")
        self.assertEqual(self.app.read_text(), app(0.5, 0.3))
        self.assertEqual(s.run('check "both" --part load=0.1 --less none')["verdict"], "kept")
        self.assertEqual(self.app.read_text(), app(0.1, 0.1))

    def test_the_second_pass_asks_for_every_big_part_once(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.2, 0.3))
        self.assertIn("what was slow", s.run('check "load faster"', ok=False))  # no record without a measured part
        self.assertIn("loads the scores", s.run('check "load less" --part load=0.5 --less "half of it"', ok=False))
        self.assertIn("where do the 0.", s.run('check "load faster" --part load=0.5 --less none')["next"])
        v = s.read(".perf/verdicts/001.json")
        self.assertEqual((v["claimed"][0]["part"], v["work_kept"]), ("load", ["loads the scores (app.py: the same loops do it)"]))
        self.assertIn("load faster", (s.dir / ".perf/reports/report.md").read_text())  # readable before the mission is closed
        res = s.run('left "score=0.3"')
        self.assertIn("no name yet", res["next"])  # the rest of the time was left out
        self.time_parts(**{"score": 0.3, "load": 0.2, "start-up": 0.02})
        res = s.run('left score load start-up --why "start-up=nothing to cut"')
        self.assertEqual({p["part"]: p["state"] for p in res["parts"]}, {"score": "open", "load": "open", "start-up": "nothing to cut"})
        self.assertIn("score", s.run("close", ok=False))
        s.write("app.py", app(0.2, 0.3) + "# no faster\n")
        self.assertEqual(s.run('check "a try" --part "score, load" --less none')["verdict"], "not kept")
        self.assertIn("perfctl close", s.run("left")["next"])  # both were tried
        s.write("app.py", app(0.05, 0.05))
        res = s.run('check "both at once" --part "score, load" --less none')
        self.assertEqual(res["verdict"], "kept", res)
        self.assertNotIn("target", res)  # met, and no reason to stop
        self.assertIn("time them again", res["next"])  # a new best version needs a new timing at the end

    def test_one_change_at_a_time_from_the_largest_part_down(self):
        s = self.s
        self.start()
        self.confirm()
        self.assertIn("--guide <id>", s.run("measure")["next"])
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "copy.py").write_text(timers(load=0.5, score=0.3))
            said = s.run(f"time --guide ordinary-program -- python3 {t}/copy.py")
        self.assertIn("Measure first:", said)  # the guide comes with the times, in one call
        res = json.loads(said[said.index("{\n"):])
        self.assertIn("largest part still open is load", res["next"])
        self.assertNotIn("Its guide", res["next"])  # it was read
        self.assertIn("load, score", s.run('check "x" --less none', ok=False))  # a refusal names the parts

        # Not the largest, and no reason: judged all the same, and the record says so.
        s.write("app.py", app(0.5, 0.05))
        res = s.run('check "score in blocks" --part score --less none')
        self.assertEqual(res["verdict"], "kept")
        self.assertIn("load", res["order"])
        self.assertRegex(res["next"], r"where do the .* go now\? .*You timed the version before with `python3 .*copy.py`")  # nothing is worked out from old times
        v = s.read(".perf/verdicts/001.json")
        self.assertEqual((v["order"]["largest_first"], v["order"]["larger"]["part"], v["order"]["parts_at_once"]), (False, "load", 1))

        # One change to the largest part; the recorded name is found from a part of it.
        self.time_parts(load=0.5, score=0.05)
        s.write("app.py", app(0.2, 0.05))
        res = s.run('check "load in one go" --part loading --less none')
        self.assertEqual((res["verdict"], res.get("order"), res.get("claimed_not_measured")), ("kept", None, None))
        v = s.read(".perf/verdicts/002.json")
        self.assertEqual((v["order"]["largest_first"], v["measured"][0]["part"], v["claimed"]), (True, "load", []))
        self.assertAlmostEqual(v["measured"][0]["time"], 0.5, delta=0.1)

        # Two at once, with the reason.
        self.time_parts(load=0.2, score=0.05)
        s.write("app.py", app(0.05, 0.02))
        res = s.run('check "one pass over the rows" --part "load, score" --why "the loop is shared" --less none')
        self.assertNotIn("order", res)
        self.assertEqual(s.read(".perf/verdicts/003.json")["order"]["parts_at_once"], 2)

        # `close` names all that is missing at once, and takes the reasons.
        self.assertIn("parts have changed", s.run("close", ok=False))
        self.assertIn("each gets its own before and after", res["next"])
        base = s.read(".perf/baseline.json")["median"]
        self.time_parts(load=round(base * 0.55, 4), score=round(base * 0.25, 4), start=round(base * 0.18, 4))
        self.assertEqual(s.run('close --why "load=the disk: 480 of 500 MB/s" --why "score=memory speed" --why "start=Python"')["status"], "done")
        report = (s.dir / ".perf/reports/report.md").read_text()
        for text in ("1 of 3 were one change to the largest part", "load (62%) was larger and still open (no reason was given)", "the loop is shared"):
            self.assertIn(text.split(" (62%)")[0], report)

    def test_a_part_that_nobody_timed_is_judged_and_marked(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.3))
        res = s.run('check "load in one go" --part load --less none')
        self.assertEqual(res["verdict"], "kept")
        self.assertIn("load", res["claimed_not_measured"])
        v = s.read(".perf/verdicts/001.json")
        self.assertEqual((v["claimed"], v["order"]["largest_first"]), ([{"part": "load", "share": None}], None))
        self.assertIn("load (time not known)", (s.dir / ".perf/reports/report.md").read_text())
        self.time_parts(load=0.1, score=0.3)
        # A name that is not in the list, or the time of the whole run given for a part, gets its verdict too. Only the note is missing.
        s.write("app.py", app(0.1, 0.1))
        res = s.run('check "x" --part reading --less none')
        self.assertEqual(res["verdict"], "kept")
        self.assertIn("recorded parts are score, load", res["claimed_not_measured"])
        self.assertNotIn("order", res)  # nobody knows whether that part was the largest
        s.write("app.py", app(0.02, 0.1))
        self.assertEqual(s.run('check "y" --part load=5 --less none')["verdict"], "kept")
        self.assertEqual(s.read(".perf/verdicts/003.json")["claimed"], [{"part": "load", "share": None}])

    def test_times_of_a_command_that_did_not_do_the_work_are_only_claimed(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        res = s.run('time -- bash -c "sleep 0.8; echo load=0.7; echo score=0.05"')
        self.assertIn("did not give the program's answer", res["claimed_not_measured"])
        self.assertFalse(any(p["measured"] for p in s.read(".perf/left.json")["parts"]))
        self.assertIn("only claimed", s.run("close", ok=False))
        self.time_parts(load=0.5, score=0.3)
        self.assertTrue(all(p["measured"] for p in s.read(".perf/left.json")["parts"]))
        for echo in (True, False):  # an attempt counts only when the copy did the work
            tried = '--tried "nothing real" --part load'
            res = s.run(f'time {tried} -- bash -c "sleep 0.8; echo load=0.6"') if echo else self.time_parts(tried, load=0.6)
            self.assertEqual(("not_counted_as_tried" in res, "load" in str(light.open_parts(Mission(s.dir / ".perf"), s.read(".perf/left.json")))), (echo, echo))

    def test_part_times_printed_under_the_guard_are_recorded(self):
        s = self.s
        self.start()
        self.confirm()

        def guarded(answer=True, **parts):
            gives = f"open(r'{t}/out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n" if answer else ""
            (Path(t) / "copy.py").write_text(timers(**parts) + gives)
            return subprocess.run([sys.executable, str(PERFCTL), "guard", "--memory-gb", "0.5", "--device", "cpu", "--", "python3", f"{t}/copy.py"],
                                  cwd=s.dir, env={**os.environ, **s.env}, capture_output=True, text=True)
        with tempfile.TemporaryDirectory() as t:
            self.assertIn("perfctl measure", guarded(False, load=0.5, score=0.3).stderr)  # the original has no time yet
            s.run("measure")
            self.assertIn("Claimed only", guarded(False, load=0.5, score=0.3).stderr)
            self.assertFalse(any(p["measured"] for p in s.read(".perf/left.json")["parts"]) if (s.dir / ".perf/left.json").exists() else False)
            res = guarded(load=0.5, score=0.3)
            self.assertIn("load=", res.stdout)  # what the command prints still arrives
            self.assertIn("recorded as part times of the best version: load", res.stderr)
        s.write("app.py", app(0.1, 0.3))
        self.assertEqual(s.run('check "load in one go" --part load --less none')["verdict"], "kept")
        self.assertTrue(s.read(".perf/verdicts/001.json")["order"]["largest_first"])
        self.assertIn("no number was asked for", (s.dir / ".perf/reports/report.md").read_text())

    def test_check_asks_for_part_times_and_for_the_work_before_it_times_anything(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.3))
        check = 'check "load in one go" --part load --less none'
        says = s.run(check, ok=False, bare=True)
        self.assertIn("No part times", says)
        copy = Path(re.search(r"without your change is in (\S+):", says).group(1))
        self.addCleanup(shutil.rmtree, copy, True)
        self.assertEqual((copy / "app.py").read_text(), app(0.5, 0.3))  # the best version, although the change is in the project
        (copy / "timed.py").write_text(timers(load=0.5, score=0.3) + f"open('{copy}/out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n")
        self.assertEqual(s.run(f"time -- python3 {copy}/timed.py")["recorded"], {"load": 0.5, "score": 0.3})
        says = s.run(check, ok=False, bare=True)
        self.assertIn("- loads the scores", says)
        self.assertIn("time.sleep(0.5)", says)  # the lines that this version takes out
        self.assertFalse((s.dir / ".perf/runs/001-after.json").exists())
        self.assertEqual(s.run(check + ' --does "load() still reads every score"', bare=True)["verdict"], "kept")
        v = s.read(".perf/verdicts/001.json")
        self.assertTrue(v["order"]["largest_first"])
        self.assertEqual(v["work_kept"], ["loads the scores (load() still reads every score)"])

    def test_a_gain_larger_than_its_part_asks_for_new_times(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.3, score=0.5)
        s.write("app.py", app(0.05, 0.05))  # as if load and score now ran at the same time
        self.assertEqual(s.run('check "in parallel" --part load --less none')["verdict"], "kept")
        self.assertIsNone(light.leftovers(Mission(s.dir / ".perf")))
        self.assertIn("make the same change in that copy", s.run("next")["why"])

    def test_a_mission_that_measured_nothing_can_be_opened_again(self):
        s = self.s
        self.app.write_text("import json\nprint(json.dumps({'seconds': 0.1, 'rows': 7}))\n")
        self.assertEqual(next(iter(self.start(more="--output -"))), "its_own_time")
        self.confirm()
        res = self.start(more="--output - --metric seconds --unit s")
        self.assertIn("for_the_user_only", res)  # another goal: the yes to the first one does not count for it
        self.assertIn("confirm", s.run("measure", ok=False))
        self.confirm()
        self.assertNotIn("for_the_user_only", self.start(more="--output - --metric seconds --unit s"))  # the same goal again
        s.run("measure")
        self.assertIn("open here already", self.s.run('start "x" --keep "y" --run "python3 app.py" --output - --device cpu --memory-gb 0.5', ok=False))

    def test_a_bare_claim_about_the_largest_part_does_not_close(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.3)
        s.write("app.py", app(0.3, 0.05))
        self.assertEqual(s.run('check "x" --part load,score --less none')["verdict"], "kept")
        self.time_parts(load=0.3, score=0.05)
        says = s.run('close --why "load=already near what the hardware can do" --why "score=the same"', ok=False)
        self.assertIn("gives no rate", says)
        self.assertIn(light.KINDS[1], says)
        self.assertEqual(s.run('close --why "load=3.1 GB/s of 3.3 GB/s that the disk reaches" --why "time without a name=start-up, 0.04 s"')["status"], "done")

    def test_times_of_a_copy_with_a_dropped_change_are_only_claimed(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.3)
        s.write("app.py", app(0.5, 0.3) + "time.sleep(0.2)  # an idea that was slower\n")
        self.assertEqual(s.run('check "x" --part load --less none')["verdict"], "not kept")
        with tempfile.TemporaryDirectory() as t:
            gives = f"open(r'{t}/out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n"
            for extra, bad in (("", False), ("time.sleep(0.2)  # an idea that was slower\n", True)):
                (Path(t) / "app.py").write_text(timers(load=0.3, score=0.2) + extra + gives)
                says = s.run(f"time -- python3 {t}/app.py").get("claimed_not_measured") or ""
                self.assertEqual("version 1, which was not kept" in says, bad, says)

    def test_a_change_to_the_whole_program_and_no_invented_target(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.1)
        s.write("app.py", app(0.3, 0.2))
        self.assertEqual(s.run('check "another build" --part "whole program" --less none --does "app.py:load() loads them"', bare=True)["verdict"], "kept")
        text = (s.dir / ".perf/reports/report.md").read_text()
        self.assertIn("a change to the whole program", text)
        self.assertNotIn("Claimed by the agent, not measured: whole program", text)
        self.assertIn("nobody named a number", s.run("status"))
        self.time_parts(load=0.02, score=0.3)
        self.assertIn("has no number", s.run('close --why "time without a name=start-up" --why "score=not ours: a fixed wait of the task"', ok=False))
        res = s.run('close --why "time without a name=start-up, 0.2 s with an empty program"')
        self.assertFalse({"target", "target_met"} & set(res))

    def test_times_taken_beside_an_unchecked_change_are_measured_only_in_the_copy_of_the_best_version(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.3))
        says = s.run('check "x" --part load --less none --does "app.py:load() loads them"', ok=False, bare=True)
        folder = Path(re.search(r"\S*/aiperf-best-\w+-\d+", says).group(0).rstrip(":"))
        self.addCleanup(shutil.rmtree, folder, True)
        res = self.time_parts(load=0.5, score=0.2)  # some other folder: it may hold the changed files
        self.assertIn(str(folder), res["not_the_best_version"])
        self.assertNotIn("claimed_not_measured", res)
        self.assertEqual(light.timings(Mission(s.dir / ".perf")), {})
        gives = f"open(r'{folder}/out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n"
        (folder / "timed.py").write_text(timers(load=0.5, score=0.2) + gives)
        self.assertNotIn("claimed_not_measured", s.run(f"time -- python3 {folder}/timed.py"))
        self.assertEqual(set(light.timings(Mission(s.dir / ".perf"))), {"load", "score"})
        self.time_parts(load=0.01, score=0.3)  # the changed program, after a right timing: that one stays in force
        self.assertGreater(light.timings(Mission(s.dir / ".perf"))["load"], 0.3)

    def test_a_script_that_measures_the_program_gives_the_number_and_the_rest_is_the_answer(self):
        s = self.s
        s.write("measure.py", "import json, subprocess, sys, time\nfor _ in range(2):\n    t = time.time()\n    said = subprocess.run([sys.executable, 'app.py'], capture_output=True, text=True).stdout\n"
                              "    print(json.dumps({'seconds': time.time() - t, 'ok': True, 'said': said}))\n")
        s.write("app.py", "import time\ntime.sleep(0.3)\nprint('mean 12.345678')\n")
        res = self.start(run="python3 measure.py", more="--output -")
        self.assertIn("`seconds`", res["measured_by"])
        self.assertIn("apart from `seconds`", res["must_hold"][0])
        self.confirm()
        self.assertLess(s.run("measure")["original"], 1.0)  # one run, and the time in the line does not count as another answer
        s.write("app.py", "import time\ntime.sleep(0.05)\nprint('mean 12.345679')\n")
        self.assertEqual(s.run('check "x" --part "whole program" --less none')["verdict"], "not kept")

    def test_the_whole_command_can_still_be_timed(self):
        self.s.write("measure.py", "import json, subprocess\nprint(json.dumps({'seconds': 1.0}))\n")
        res = self.start(run="python3 measure.py", more="--output - --metric wall_seconds")
        self.assertIn("wall_seconds", res["goal"])
        self.assertFalse({"measured_by", "its_own_time"} & set(res))

    def test_what_the_measured_field_leaves_out(self):
        rule = {"file": "-", "leave_out": ["seconds", "run.ms"]}
        self.assertEqual(outputs.without('{"seconds": 1.5, "rows": 7, "run": {"ms": 3, "n": 1}}\ntext seconds=2\n', rule), '{"rows": 7, "run": {"n": 1}}\ntext seconds=2\n')
        self.assertEqual(outputs.problems(rule), [])
        self.assertTrue(outputs.problems({"file": "out.json", "leave_out": ["seconds"]}))

    def test_a_part_added_up_over_several_workers_is_not_dropped(self):
        text = "load=0.1\nscore=1.8\nrows=3\nmean=1.7\nrate=900.5\n"
        with mock.patch("os.cpu_count", return_value=4):
            found, alone, out = light.longer_than_the_run(text, 1.0, {"load": 0.1}, "mean=1.7\n")
        self.assertEqual((found, alone, out), ({"load": 0.1, "score": 1.8}, True, {"rate": 900.5}))
        self.assertAlmostEqual(light.side_by_side(found, 1.0, alone)["score"], 1.8 / 1.9)

    def test_an_ordinary_program_gets_no_guide_about_models(self):
        res = self.s.run('start "faster token decoding feature" --run "python3 app.py" --output - --keep "all of it" --device cpu --memory-gb 0.5')
        self.assertIn("[ordinary-program]", res["guide"][0])

    def test_a_program_changed_before_its_parts_were_timed(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.app.write_text(app(0.1, 0.3))
        hook = lambda: s._hook("post_write", tool_name="Edit", tool_input={"file_path": str(s.dir / "app.py")}).stdout  # noqa: E731
        said = hook()
        folder = Path(re.search(r"/\S*aiperf-best-\w+-\d+", said).group(0))
        self.addCleanup(shutil.rmtree, folder, True)
        self.assertIn("before any part time", said)
        self.assertIn("load", (folder / "app.py").read_text())
        self.assertEqual(hook(), "")  # once
        (folder / "app.py").write_text("# with timers\n")
        says = s.run('check "x" --part load --less none --does "app.py:load() loads them"', ok=False, bare=True)
        self.assertIn(str(folder), says)
        self.assertEqual((folder / "app.py").read_text(), "# with timers\n")
        self.time_parts(answer=False, load=0.1, score=0.3)
        self.assertRegex(s.run("status --json") and (s.dir / ".perf/timings.jsonl").read_text(), '"why"')

    def test_check_says_why_the_last_timing_did_not_count(self):
        row = {"version": 0, "best": False, "shares": {"load": 0.5}, "why": "the project held a change that was not checked yet"}
        with mock.patch.object(light, "read_jsonl", return_value=[row]):
            self.assertIn("The last timing (load) did not count: the project held", light.not_counted(mock.Mock(baseline=lambda: {"iteration": 0}, root=Path("/x"))))
            self.assertEqual(light.not_counted(mock.Mock(baseline=lambda: {"iteration": 1}, root=Path("/x"))), "")

    def test_a_number_that_is_of_one_run_already_is_not_divided(self):
        m = lambda metric: mock.Mock(root=Path("/nowhere"), baseline=lambda: {"metric": metric})  # noqa: E731
        five = {"command": ["python3", "measure.py", "--trials", "5"]}
        with mock.patch.object(light, "read_jsonl", return_value=[]), mock.patch.object(light.snapshot, "project", return_value=Path("/nowhere")):
            self.assertEqual(light.one_run(m("seconds"), 10.0, 1.0, {"fetch": 0.9}, five, {}), (10.0, None))
            self.assertEqual(light.one_run(m("wall_seconds"), 50.0, 10.0, {"fetch": 9.7}, five, {}), (10.0, 5))
        self.assertIn("another version", light.too_quick(m("seconds"), 10.0, 1.0, None))
        self.assertIsNone(light.too_quick(m("seconds"), 10.0, 9.0, 1))
        self.assertIsNone(light.too_quick(m("wall_seconds"), 10.0, 1.0, None))

    def test_the_time_without_a_name_may_get_one(self):
        import perfctl as engine
        self.assertEqual(engine._reasons(["container start=0.4 s with an empty script"], ["load"], True), {light.REST: "container start: 0.4 s with an empty script"})
        with self.assertRaises(SystemExit):
            engine._reasons(["container start=0.4 s"], ["load"], False)

    def test_the_next_idea_is_of_a_kind_that_was_not_taken(self):
        def says(*changes):
            m = mock.Mock(root=Path("/nowhere"), ledger=lambda: [{"iteration": i, "bottleneck": "score", "change": c, "verdict": v} for i, (c, v) in enumerate(changes, 1)])
            with mock.patch.object(light, "read_jsonl", return_value=[]):
                return light.idea(m, "score")
        self.assertIn(light.KINDS[0], says())
        self.assertIn(light.KINDS[0], says(("score in batches", "accept")))  # that kind is taken, the first is not
        self.assertNotIn(light.KINDS[2], says(("keep the sum once", "accept"), ("score in batches", "accept")))
        self.assertIn(light.KINDS[1], says(("something else", "accept")))
        self.assertIn("a clearly different value", says(("blocks of 64", "reject")))
        self.assertNotIn("a clearly different value", says(("blocks of 64", "reject"), ("blocks of 1024", "reject")))  # once
        self.assertNotIn("a clearly different value", says(("blocks of 64", "accept")))

    def test_the_work_of_the_measured_container_is_not_another_programs(self):
        self.assertTrue(light.elsewhere({"command": ["docker", "run", "x", "python3", "app.py"]}, "/nowhere"))
        self.assertFalse(light.elsewhere({"command": ["python3", "app.py"]}, "/nowhere"))

    def test_a_number_for_the_time_without_a_name_has_to_cover_half_of_it(self):
        doc = {"unexplained": 0.4, "parts": [{"name": "score"}]}
        with mock.patch.object(light, "timed_whole", return_value=1.0):
            says = lambda why: light.explains_rest(None, dict(doc, why_unexplained=why))  # noqa: E731
            self.assertFalse(says("start-up"))
            self.assertFalse(says("start-up, 120 ms"))
            self.assertTrue(says("start-up, 0.35 s with an empty program"))
            self.assertTrue(says("container 0.1 s, interpreter 0.15 s"))
            self.assertTrue(says("40% in the profile"))

    def test_a_tiny_part_that_got_slower_is_no_reason_to_take_a_change_out(self):
        for now, slower in ((0.0026, []), (0.1, ["setup"])):
            with mock.patch.object(light, "part_history", return_value={"setup": {0: 0.002, 1: now}}), mock.patch.object(light, "timed_whole", return_value=1.0):
                self.assertEqual(light.since_before(mock.Mock(baseline=lambda: {"iteration": 1}))[1], slower)

    def test_parts_that_ran_side_by_side_share_the_time(self):
        self.assertEqual(light.side_by_side({"read": 3.0, "score": 1.0}, 1.0), {"read": 0.75, "score": 0.25})
        nested = {"load": 0.9, "parse": 0.6}
        self.assertEqual(light.side_by_side(nested, 1.0), nested)
        self.assertEqual({k: round(v, 6) for k, v in light.side_by_side(nested, 1.0, said=True).items()}, {"load": 0.6, "parse": 0.4})

    def test_the_answer_may_go_through_a_script_with_other_fields(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.txt").write_text('{"rows": 7, "mean": 2.5, "checked": true}\n')
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            told = lambda text, script: outputs.gave_answer(Path(t), original, ["python3", "x.py"], text, {}, light.is_time, script)  # noqa: E731
            says = 'load=0.3\n{"rows": 7, "mean": 2.5, "seconds": 1.2}\n'
            self.assertTrue(told(says, True))
            self.assertFalse(told(says, False))
            self.assertFalse(told(says.replace("2.5", "2.6"), True))
            self.assertFalse(told("load=0.3\n", True))  # nothing is shared
            self.assertFalse(told('load=0.3\n{"other": 2.5}\n', True))
            self.assertFalse(told('load=0.3\n{"rows": 7, "checked": true}\n', True))  # a count and a yes prove no work
            (Path(t) / "a.txt").write_text('{"mean": 2.5, "p50": 1.5, "p95": 9.5, "top": "a1b2c3d4e5"}\n')
            self.assertFalse(told('load=0.3\n{"mean": 2.5}\n', True))  # one of four
            self.assertTrue(told('load=0.3\n{"mean": 2.5, "top": "a1b2c3d4e5"}\n', True))

    def test_an_answer_shown_only_as_a_digest_and_printed_once_per_run(self):
        import hashlib
        answer = hashlib.sha256(b"the result").hexdigest()
        line = json.dumps({"ok": True, "returncode": 0, "output_sha": hashlib.sha256(answer.encode()).hexdigest()[:16], "stderr": "", "output_matches": 1})
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.txt").write_text((line + "\n") * 5)
            original = {"outputs": {"copy": "a.txt", "rule": {"file": "-", "compare": "exact"}}}
            told = lambda text: outputs.gave_answer(Path(t), original, ["python3", "x.py"], text, {}, light.is_time)  # noqa: E731
            self.assertTrue(told(f"setup=0.1\nfetch=9.7\n{answer}\n"))
            self.assertTrue(told(f"fetch=9.7\n{line}\n"))  # one run instead of five
            wrong = answer[:-1] + ("0" if answer[-1] != "0" else "1")
            self.assertFalse(told(f"fetch=9.7\n{wrong}\n"))
            self.assertFalse(told("fetch=9.7\n"))
            self.assertFalse(outputs.comparable(Path(t), original, f"fetch=9.7\n{wrong}\n"))
            self.assertTrue(outputs.comparable(Path(t), original, line.replace("true", "false")))
            (Path(t) / "a.txt").write_text(f"True {answer} 1\n")  # a digest among other words
            self.assertTrue(told(f"fetch=9.7\n{answer}\n"))
            self.assertFalse(told(f"fetch=9.7\n{wrong}\n"))
        self.assertEqual(outputs.once("a\nb\na\nb\n"), ("a\nb\n", 2))
        self.assertEqual(outputs.once("a\nb\na\n")[1], 1)

    def test_parts_of_one_run_are_no_shares_of_a_command_that_runs_the_program_five_times(self):
        s = self.s
        s.write("measure.py", "import subprocess, sys\nfor _ in range(int(sys.argv[2])):\n    print(subprocess.run([sys.executable, 'app.py'], capture_output=True, text=True).stdout.strip())\n")
        s.write("app.py", "import time\ntime.sleep(0.4)\nprint('mean 12.345678')\n")
        self.start(run="python3 measure.py --trials 5", more="--output -")
        self.confirm()
        s.run("measure")
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "copy.py").write_text(timers(fetch=0.4) + "print('mean 12.345678')\n")
            res = s.run(f"time -- python3 {t}/copy.py")
        self.assertIn("5 times", res["about_the_runs"])
        self.assertNotIn("claimed_not_measured", res)
        self.assertGreater(light.timings(Mission(s.dir / ".perf"))["fetch"], 0.6)  # not a fifth of that
        s.write("app.py", "import time\ntime.sleep(0.05)\nprint('mean 12.345678')\n")
        s.run('check "shorter wait" --part fetch --less none')
        for _ in range(light.MOST_REFUSALS):
            s.run("close", ok=False)
        end = s.run("close")
        self.assertRegex(end["claim"], r"for 5 runs of the program, so [\d.]+ and [\d.]+ for one. Both ran in turn just now, so no further timing is needed")

    def test_parts_that_ran_side_by_side_in_one_of_several_runs(self):
        with mock.patch.object(light, "read_jsonl", return_value=[]):
            whole, runs = light.one_run(mock.Mock(root=Path("/nowhere")), 50.0, 10.0, {"read": 10.0, "score": 20.0}, {}, {}, 5)
        self.assertEqual((whole, runs), (10.0, 5))
        self.assertEqual({k: round(v, 3) for k, v in light.side_by_side({"read": 10.0, "score": 20.0}, whole).items()}, {"read": 3.333, "score": 6.667})

    def test_much_longer_than_the_timed_copy_and_nothing_says_why(self):
        s = self.s
        s.write("app.py", "import time\ntime.sleep(1.5)\nprint('mean 12.345678')\n")
        self.start(more="--output -")
        self.confirm()
        s.run("measure")
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "copy.py").write_text(timers(fetch=0.3) + "print('mean 12.345678')\n")
            res = s.run(f"time -- python3 {t}/copy.py")
            self.assertIn("--runs", res["several_runs?"])
            self.assertLess(light.timings(Mission(s.dir / ".perf"))["fetch"], 0.3)
            res = s.run(f"time --runs 3 -- python3 {t}/copy.py")
            self.assertGreater(light.timings(Mission(s.dir / ".perf"))["fetch"], 0.4)
            self.assertNotIn("several_runs?", s.run(f"time -- python3 {t}/copy.py"))  # asked once
            self.assertIn("several_runs?", s.run(f"time --runs 50 -- python3 {t}/copy.py"))  # does not fit into the measured time

    def test_a_failed_idea_is_followed_by_another_kind_and_names_come_from_the_list(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.3)
        s.write("app.py", app(0.1, 0.3))
        self.assertIn("too vague: 'it loads'", s.run('check "x" --part load --less none --does "it loads"', ok=False, bare=True))
        says = s.run('check "x" --part reading --less none --does "load() reads the scores"', ok=False, bare=True)
        self.assertIn("Not in the list of parts: reading", says)
        self.assertIn("load, score", says)
        res = s.run('check "x" --part load --less none')
        self.assertNotIn("still open is", res["next"])  # which part is the largest now, only a new timing can say
        self.assertIn("No part times of the best version", self.changed_again(app(0.1, 0.2)))
        res = self.time_parts(load=0.1, score=0.3)
        self.assertIn("still open is score", res["next"])
        self.assertIn(light.KINDS[0], res["next"])
        m = Mission(s.dir / ".perf")
        self.assertIn(light.KINDS[1], light.idea(m, "load"))  # one version was about it
        refused = s.run("close", ok=False)
        self.assertIn("Now score", refused)
        self.assertNotIn(light.KINDS[1], refused)  # one idea, not the whole list
        self.assertRegex(refused, r"All of it in one call: `perfctl time --tried .* --part \"score\" -- .*; perfctl close")

    def test_check_times_the_parts_of_a_kept_version_in_the_same_call(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.3)
        with tempfile.TemporaryDirectory() as t:
            gives = f"open(r'{t}/out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n"
            (Path(t) / "copy.py").write_text(timers(load=0.1, score=0.3) + gives)
            s.write("app.py", app(0.1, 0.3))
            said = s.run(f'check "load faster" --part load --less none --time "python3 {t}/copy.py"')
            self.assertIn('"verdict": "kept"', said)
            self.assertIn("still open is score", said)
            self.assertTrue(light.timings(Mission(s.dir / ".perf")))
            s.write("app.py", app(0.1, 0.7))
            said = s.run(f'check "score slower" --part score --less none --time "python3 {t}/copy.py"')
            self.assertEqual(said["verdict"], "not kept")  # one answer: nothing is timed for a dropped version

    def test_perfctl_finds_the_mission_from_the_copy_of_the_best_version(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.3))
        said = s.run('check "x" --part load --less none --does "load() reads the scores"', ok=False, bare=True)
        folder = Path(re.search(r"is in (\S+?aiperf-best-[\w-]+)", said).group(1))
        self.addCleanup(shutil.rmtree, folder)
        (folder / "timed.py").write_text(timers(load=0.5, score=0.3) + f"open('out.json', 'w').write({(s.dir / 'out.json').read_text()!r})\n")
        r = __import__("subprocess").run([sys.executable, str(ROOT / "scripts/perfctl.py"), "time", "--", "python3", "timed.py"], cwd=folder, capture_output=True, text=True, env=dict(os.environ, **s.env))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("load", json.loads(r.stdout)["recorded"])

    def test_a_system_that_prints_its_number_in_words(self):
        s = self.s
        with tempfile.TemporaryDirectory() as far:
            tool = Path(far) / "jobctl"
            tool.write_text("#!/bin/sh\necho 'p95 latency: 41 ms, completed 200 requests'\n[ \"$1\" = twice ] && echo 'p95 latency: 50 ms'\nexit 0\n")
            tool.chmod(0o755)
            start = 'start "shorter waits" --system --run "%s %s" --metric p95_latency --unit ms --target 30 --guard completed=min:1 --keep "all requests" --device cpu --memory-gb 0.5'
            s.run(start % (tool, "twice"))
            self.confirm()
            self.assertIn("2 times in one run", s.run("measure", ok=False))
            s.run(start % (tool, "bench"))
            self.confirm()
            self.assertEqual(set(s.run("measure")["runs"]), {41.0})

    def test_start_prints_the_guide_that_is_asked_for(self):
        start = 'start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5 --guide '
        self.assertIn("no guide 'nothing'", self.s.run(start + "nothing", ok=False))
        self.assertIn("Measure first", " ".join(self.s.run(start + "slow-storage")["guide"]))

    def changed_again(self, text):
        """What `check` says to a second change right after a kept one."""
        self.s.write("app.py", text)
        said = self.s.run('check "y" --part score --less none --does "load() reads the scores"', ok=False, bare=True)
        self.s.run("use best")
        return said

    def test_a_reason_with_numbers_far_from_the_record_is_asked_about(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        whole = s.read(".perf/baseline.json")["median"]
        self.time_parts(load=0.5, score=round(whole - 0.52, 3))
        said = s.run('close --why "load=0.004 s of 0.03 s" --why "score=not ours: the user\'s own rule"', ok=False)
        self.assertRegex(said, r"the reason for load names 0.03 s, but perfctl measured 0\.\d+ s")

    def test_a_cpu_program_is_judged_on_a_machine_with_a_gpu(self):
        s = self.s
        with tempfile.TemporaryDirectory() as t:
            smi = Path(t) / "bin/nvidia-smi"
            smi.parent.mkdir()
            smi.write_text("#!/usr/bin/env python3\nimport sys\nq = next((a.split('=')[1] for a in sys.argv if a.startswith('--query-gpu=')), '')\n"
                           "v = {'index': 0, 'name': 'Test GPU', 'memory.total': 8000, 'memory.used': 10, 'memory.free': 7990, 'utilization.gpu': 0, 'temperature.gpu': 40, 'power.draw': 10}\n"
                           "print(', '.join(str(v.get(k, 0)) for k in q.split(',')) if q else '')\n")
            smi.chmod(0o755)
            with mock.patch.dict(s.env, PATH=f"{smi.parent}:{os.environ['PATH']}", PYTHONPATH=machine_path(Path(t) / "machine")):
                self.app.write_text(app(1.2, 0.3))
                self.s.run('start "faster scoring" --keep "loads the scores" --run "python3 app.py" --output out.json --memory-gb 0.5')
                self.assertEqual(s.read(".perf/recipes/main.json")["device"], "gpu")
                self.confirm()
                self.assertIn("never used it", s.run("measure")["gpu_not_used"])
                self.time_parts(load=1.2, score=0.3)
                s.write("app.py", app(0.9, 0.3))
                self.assertEqual(s.run('check "load faster" --part load --less none')["verdict"], "kept")

    def test_time_that_may_not_be_changed_is_a_reason_to_close(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.4)
        self.assertIn("time without a name", s.run('close --why "load=not ours: the loader belongs to the task"', ok=False))
        self.assertEqual(s.run('close --why "time without a name=start of the interpreter, 0.4 s with an empty script"')["status"], "stopped")
        self.assertRegex((s.dir / ".perf/reports/report.md").read_text(), r"time without a name \d+% \(start of the interpreter")

    def test_the_fields_of_a_measuring_script_are_no_parts(self):
        read = lambda t: light.read_times(t, 5.0)  # noqa: E731
        self.assertEqual(read('{"seconds": 1.2, "returncode": 0, "output_matches": true}'), {})
        self.assertEqual(read('{"seconds": 1.2, "returncode": 0, "stderr": "load=0.7\\nscore=0.4\\n"}'), {"load": 0.7, "score": 0.4})
        self.assertEqual(read('load=0.7\n{"rows_read": 3, "seconds": 1.2}'), {"load": 0.7})
        self.assertEqual(read('{"load": 0.7, "score": 0.4}'), {"load": 0.7, "score": 0.4})

    def test_times_from_outside_the_container_are_only_claimed(self):
        run = {"command": ["bash", "bench.sh"]}
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "bench.sh").write_text("docker run --cpus 2 x python3 app.py\n")
            self.assertIn("in a container", light.other_place(run, ["python3", "/tmp/copy.py"], t))
            self.assertIsNone(light.other_place(run, ["docker", "run", "--cpus", "2", "x", "python3", "copy.py"], t))
            self.assertIsNone(light.other_place({"command": ["python3", "app.py"]}, ["python3", "/tmp/copy.py"], t))

    def test_start_names_the_guide_that_was_opened_and_the_time_the_command_prints(self):
        self.s.run("scenario gpu-waits-for-data")
        self.app.write_text(app(0, 0) + "import json\nprint(json.dumps({'seconds': 0.1}))\n")
        res = self.start()
        self.assertIn("gpu-waits-for-data", res["guide_you_opened"])
        self.assertNotIn("guide", res)
        self.assertIn("--metric seconds", res["its_own_time"])

    def test_an_unattended_session_is_not_told_to_confirm(self):
        self.s.env["AIPERF_UNATTENDED"] = "1"
        res = self.start()
        self.assertNotIn("for_the_user_only", res)
        self.assertIn("perfctl measure", res["next"])

    def test_the_answer_of_a_timed_copy_can_be_printed_between_the_times(self):
        s = self.s
        self.app.write_text("import time\ntime.sleep(0.4)\nprint('rows 7')\nprint('mean 2.5')\n")
        self.start(more="--output -")
        self.confirm()
        s.run("measure")
        for text, claimed in (("print('rows 7')\nprint('load=0.3')\nprint('mean 2.5')", False), ("print('rows 7')\nprint('load=0.3')\nprint('mean 9')", True)):
            with tempfile.TemporaryDirectory() as t:
                (Path(t) / "copy.py").write_text("import time\ntime.sleep(0.4)\n" + text)
                self.assertEqual("claimed_not_measured" in s.run(f"time -- python3 {t}/copy.py"), claimed)

    def test_a_system_reached_only_through_commands_is_tracked_too(self):
        s = self.s
        with tempfile.TemporaryDirectory() as far:  # the system: its state is not in the project
            state, tool = Path(far) / "state.json", Path(far) / "jobctl"
            state.write_text('{"wait": 1612, "work": 388}')
            tool.write_text("#!/usr/bin/env python3\nimport json, sys\nf = %r\nd = json.load(open(f))\n"
                            "if sys.argv[1] == 'bench':\n    [print(json.dumps({'step_ms': sum(d.values()) + i, 'completed': 1})) for i in range(3)]\n"
                            "elif sys.argv[1] == 'report':\n    print('data wait %%s ms\\ncompute %%s ms' %% (format(d['wait'], ','), d['work']))\n"
                            "else:\n    d[sys.argv[2]] = int(sys.argv[3]); json.dump(d, open(f, 'w'))\n" % str(state))
            tool.chmod(0o755)
            start = f'start "shorter steps" --system --run "{tool} bench" --metric step_ms --unit ms --keep "trains on all data" --device cpu --memory-gb 0.5'
            self.assertIn("--guard", s.run(start + " --output -", ok=False))
            s.run(start + " --guard completed=min:1")
            self.confirm()
            self.assertIn("perfctl left", s.run("measure")["next"])
            said = s.run(f"time -- {tool} report")
            self.assertIn("data wait 1,612 ms", said)
            self.assertIn("report-1", said)
            self.assertIn("does not show", s.run('left "data wait=1500" --from report-1', ok=False))  # not a number of the system
            res = s.run('left "data wait=1612" "compute=388" --from report-1')
            self.assertIn("largest part still open is data wait (81%", res["next"])
            self.assertTrue(all(p["measured"] for p in s.read(".perf/left.json")["parts"]))

            __import__("subprocess").run([str(tool), "set", "wait", "1700"], check=True)
            res = s.run('check "fewer workers" --part "data wait" --less none')
            self.assertEqual((res["verdict"], "put_back" in res), ("not kept", False))
            self.assertIn("still in place where you made it", res["still_active"])
            self.assertNotIn("back in place", res["next"])
            self.assertIn("still active where you made it: fewer workers", res["next"])
            self.assertIn("NOT shown to be undone", (s.dir / ".perf/reports/report.md").read_text())
            undo = f'use best --undid "{tool} set wait 1612"'
            self.assertIn("number is not back", s.run(undo, ok=False))  # it was only said
            self.assertIn("still active", s.run("next")["why"])
            __import__("subprocess").run([str(tool), "set", "wait", "1612"], check=True)
            res = s.run(undo)
            self.assertEqual((res["undone"], res["measured_now"], "not_shown" in res), (["fewer workers"], 2001, False))
            self.assertIn("dropped, and undone with", (s.dir / ".perf/reports/report.md").read_text())
            self.assertIn("waiting to be undone", s.run(undo, ok=False))
            # Files of this folder are not what is judged: another program's notes are neither put back nor in the way of `close`.
            s.write("notes.json", '{"turn": 1}')
            res = s.run('check "even fewer workers" --part "data wait" --less none')
            self.assertEqual((res["verdict"], "put_back" in res, (s.dir / "notes.json").read_text()), ("not kept", False, '{"turn": 1}'))
            s.write("notes.json", '{"turn": 2}')
            said = s.run("close", ok=False)
            self.assertIn("perfctl close --stopped", said)
            self.assertIn("even fewer workers", said)
            self.assertIn("cannot show that the change is gone", s.run('use best --undid "the system did so itself"')["not_shown"])
            __import__("subprocess").run([str(tool), "set", "wait", "100"], check=True)
            res = s.run('check "more workers" --part "data wait" --less none')
            self.assertEqual((res["verdict"], res["times_better"] > 4), ("kept", True))
            self.assertIn("Let the system say", res["next"])
            self.assertIn("earlier version", s.run('left "compute=388" --from report-1', ok=False))
            s.run(f"time -- {tool} report")
            s.run('left "data wait=100" "compute=388" --from report-2')
            self.assertRegex(s.run('close --why "compute=x" --why "data wait=one pass over the disk"', ok=False), r"compute \(\d+%, not tried yet\)")
            s.run('check "another data type" --part compute --less none')
            res = s.run("close")
            self.assertIn(res["status"], ("done", "stopped"))
            report = (s.dir / ".perf/reports/report.md").read_text()
            self.assertIn("fewer workers", report)
            self.assertIn("4 of 4 were one change to the largest part", report)
            self.assertIn("not shown to be undone in the system: another data type", res["tell_the_user"])
            self.assertIn("compared no answers itself. It read `completed`", report)

    def test_each_part_gets_its_own_before_and_after(self):
        s = self.s
        self.app.write_text(app(0.5, 0.1))
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.1)
        s.write("app.py", app(0.1, 0.25))  # one gain for the whole run hides that one part got slower
        res = s.run('check "two things" --part "load, score" --less none')
        self.assertEqual(res["verdict"], "kept")
        self.assertIn("each gets its own before and after", res["next"])
        res = self.time_parts(load=0.1, score=0.25)
        self.assertEqual(res["before_and_now"], {"load": [0.5, 0.1], "score": [0.1, 0.25]})
        self.assertIn("score: a change since version 0", res["got_slower"])
        s.run("report")
        self.assertIn("| score | 0.1 | 0.25 |", (s.dir / ".perf/reports/report.md").read_text())

    def test_after_two_failed_tries_the_guide_and_its_specialist_are_named(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.3)
        for n in (1, 2):
            s.write("app.py", app(0.7, 0.3) + f"# {n}\n")
            res = s.run(f'check "try {n}" --part load --less none')
            self.assertEqual((res["verdict"], "tries at load gained nothing" in res["next"]), ("not kept", n == 2))
        self.assertIn("by the guide ordinary-program", res["next"])  # the one `start` printed; another may fit better
        self.assertIn("still open is score", res["next"])  # and the work goes on
        s.run("scenario ordinary-program")
        from aiperf import scenarios
        self.assertIn(f"\"{scenarios.stuck_agent('ordinary-program')}: run", s.run("next")["why"])

    def test_a_small_program_needs_three_calls(self):
        s = self.s
        copy = s.dir.parent / "copy.py"

        def timed(load):
            copy.write_text(app(load, 0.02).replace('open("out.json"', f'open(r"{copy.parent}/out.json"') + f"print('load={load}')\nprint('score=0.02')\n")  # its output stays out of the working directory
        s.write("app.py", app(0.9, 0.02))
        self.start(more="--output out.json")
        self.confirm()
        timed(0.9)
        res = s.dir and __import__("helpers").perfctl(s.dir / ".perf", "measure", "--time", f"python3 {copy}").stdout
        self.assertIn("The part times of the original:", res)
        self.assertEqual(s.read(".perf/left.json")["parts"][0]["name"], "load")
        s.write("app.py", app(0.0, 0.02))
        timed(0.0)
        text = __import__("helpers").perfctl(s.dir / ".perf", "check", "load once", "--part", "load", "--less", "none", "--does", "app.py:load", "--time", f"python3 {copy}", "--close").stdout
        self.assertIn("The part times of the kept version:", text)
        self.assertEqual("Nothing big is left" in text, s.read(".perf/mission.json")["status"] in ("done", "stopped"), text)

    def test_a_second_mission_learns_from_the_first(self):
        s = self.s
        original = self.app.read_text()
        self.start()
        self.confirm()
        s.run("measure")
        self.time_parts(load=0.5, score=0.3)
        s.write("app.py", app(0.7, 0.3))
        s.run('check "a slower loader" --part load --less none')
        s.run('close --stopped "enough"')
        shutil.rmtree(s.dir / ".perf")  # the same program with none of its own records, as in a fresh copy
        s.write("app.py", original)
        self.assertIn("a slower loader", " ".join(self.start()["tried_here_before"]))
        self.confirm()
        s.run("measure")
        res = self.time_parts(load=0.5, score=0.3)
        self.assertRegex(res["next"], r"An earlier mission on this program tried here: not kept \(-\d+%, load\): a slower loader")
        s.write("app.py", app(0.05, 0.3))
        s.run('check "load once" --part load --less none')
        self.assertNotIn("An earlier mission", s.run("next")["why"])

    def test_steps_inside_a_part_replace_it_in_the_list(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        base = s.read(".perf/baseline.json")["median"]
        self.time_parts(load=round(base * 0.6, 4), score=round(base * 0.35, 4))
        self.time_parts(read=round(base * 0.4, 4), parse=round(base * 0.19, 4))
        self.assertEqual([p["name"] for p in s.read(".perf/left.json")["parts"]], ["read", "score", "parse"])
        for total in ("total_seconds", "everything"):  # the run's own time beside its parts is no part
            res = self.time_parts(load=round(base * 0.6, 4), score=round(base * 0.35, 4), **{total: round(base * 0.99, 4)})
            self.assertEqual([p["name"] for p in s.read(".perf/left.json")["parts"]], ["load", "score"])
            self.assertIn("largest part still open is load", res["next"])
        self.assertIn("overlap", self.time_parts(load=round(base * 0.6, 4), inner=round(base * 0.6, 4)))

    def test_the_method_and_going_back_work_without_the_blocking_rules(self):
        with mock.patch.dict(os.environ, AIPERF_HOOK_PROFILE="minimal"):
            states = self.three_versions()
            self.go_through(states)
            self.assertEqual(self.s.stop().returncode, 0)
            self.end()
            self.go_through(states)

    def test_a_part_counts_as_measured_only_when_perfctl_saw_it(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.3))
        res = self.time_parts(load=0.1, score=0.3)
        self.assertIn("not checked yet", res["not_the_best_version"])
        s.run("use best")
        self.assertIn("load", self.time_parts(load=0.5, score=0.3)["recorded"])
        s.write("app.py", app(0.1, 0.3))
        res = s.run('check "load in one go, since it waits" --part load --less none')
        v = s.read(".perf/verdicts/001.json")
        self.assertEqual((res["verdict"], v["claimed"], v["measured"][0]["part"]), ("kept", [], "load"))
        self.assertAlmostEqual(v["measured"][0]["time"], 0.5, delta=0.05)
        self.assertIn("Measured before the change: load", (s.dir / ".perf/reports/report.md").read_text())
        self.assertIn("recorded no time for this part", s.run("left load score", ok=False))  # the old times say nothing about this version

    def test_an_attempt_in_a_scratch_copy_is_recorded(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.3))
        s.run('check "load faster" --part load=0.5 --less none')
        tried = '--tried "score in blocks" --part score'
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "copy.py").write_text(timers(score=0.3))
            self.assertIn("nothing to compare", s.run(f"time {tried} -- python3 {t}/copy.py", ok=False))
        self.time_parts(score=0.3, load=0.1, start=0.02)
        self.assertIn("bring it into the project", self.time_parts(tried, score=0.1)["next"])
        self.assertIn("score", s.run('left score load start --why "load=the disk: 480 of 500 MB/s"')["split"])
        said = s.run("close", ok=False)  # an attempt on record is never called "not tried"
        self.assertRegex(said, r"score \(\d+%, tried in a scratch copy, where its own timer showed less time")
        self.assertNotIn("not tried yet", said)
        self.assertRegex(s.run("next")["why"], r"score .*faster in a scratch copy: bring that change into the project")
        self.assertIn("not faster", self.time_parts(tried, score=0.35)["next"])
        self.assertIn("score is still the largest part", s.run("left")["next"])  # one lost try is not enough for so much time
        self.assertIn("All of it in one call: `perfctl time --tried", s.run("close", ok=False))
        self.assertIn("not faster", self.time_parts(tried, score=0.36)["next"])
        self.assertIn("perfctl close", s.run("left")["next"])
        self.assertIn("score in blocks", s.run("close")["report"] and (s.dir / ".perf/reports/report.md").read_text())

    def three_versions(self):
        """Three kept versions of app.py; the second also adds a file, the third changes it."""
        s = self.s
        (s.dir / "own.py").write_text("mine = 1\n")
        self.start()
        self.confirm()
        self.assertIn("confirmed by tester", s.run("measure")["goal"])
        states = {"original": {"app.py": self.app.read_text()}}
        for n, (load, more) in enumerate(((0.3, {}), (0.1, {"extra.py": "x = 1\n"}), (0.0, {"extra.py": "x = 2\n"})), start=1):
            states[str(n)] = {"app.py": app(load, 0.02), **more}
            for f, text in states[str(n)].items():
                s.write(f, text)
            self.assertEqual(s.run(f'check "version {n}" --part load=0.01 --less none')["verdict"], "kept")
        states["best"] = states["3"]
        return states

    def is_in_place(self, state):
        self.assertEqual({f: (self.s.dir / f).read_text() for f in ("app.py", "extra.py") if (self.s.dir / f).exists()}, state)

    def go_through(self, states):
        for v in ("1", "best", "2", "original", "3", "1", "best"):
            res = self.s.run(f"use {v}")
            self.assertEqual(res["in_place"], v)
            self.is_in_place(states[v])
            self.assertNotIn("your_edits_are_kept_in", res)

    def end(self):
        self.assertIn(self.s.run('close --stopped "enough"')["status"], ("done", "stopped"))

    def test_every_version_can_be_put_back_before_and_after_the_end(self):
        s = self.s
        states = self.three_versions()
        self.go_through(states)
        s.run("use 1")
        self.assertIn("app.py", s.run("next")["why"])  # not the best version, so it counts as a change
        s.run("use best")
        self.end()
        record = {f: (s.dir / ".perf" / f).read_bytes() for f in ("ledger.jsonl", "baseline.json", "status.jsonl")}
        self.go_through(states)
        s.run("use 1")
        report = lambda: (s.dir / ".perf/reports/report.md").read_text()  # noqa: E731
        self.assertIn("**In the project now**: version 1", report())
        self.assertIn("**Goal**: confirmed by tester", report())
        self.assertEqual(s.stop().returncode, 0)  # the user chose it: nothing asks to put the best version back
        self.assertNotIn("reapply", s.run("next")["why"])
        s.run("use best")
        self.assertNotIn("In the project now", report())
        self.assertEqual(record, {f: (s.dir / ".perf" / f).read_bytes() for f in record})
        self.assertIn("ok", s.run("verify"))
        self.assertIn("There are: best, original, 1, 2, 3", s.run("use 7", ok=False))

    def test_an_edit_of_the_user_is_kept_when_a_version_is_put_back(self):
        s = self.s
        states = self.three_versions()
        for ended in (False, True):
            if ended:
                self.end()
            mine = states["3"]["app.py"] + f"# mine {ended}\n"
            self.app.write_text(mine)
            if ended:  # no version ever changed this one, so it stays
                (s.dir / "own.py").write_text("mine = 2\n")
            res = s.run("use 1")
            self.assertEqual(res["in_place"], "1")
            self.is_in_place(states["1"])
            kept = s.dir / res["your_edits_are_kept_in"]["app.py"]
            self.assertTrue(any(p.read_text() == mine for p in kept.parent.glob("app.py*")))
            s.run("use best")
        self.assertEqual((s.dir / "own.py").read_text(), "mine = 2\n")

    def test_permissions_that_follow_the_umask_are_no_change(self):
        s = self.s
        states = self.three_versions()
        self.app.chmod(0o600)
        self.assertNotIn("changed since", s.run("next")["why"])
        self.assertEqual(s.run("use best")["files"], [])
        self.app.chmod(0o700)
        self.assertIn("app.py changed since", s.run("next")["why"])  # a file that can be run is another matter
        self.assertEqual(s.run("use best")["files"], ["app.py"])
        self.assertFalse(self.app.stat().st_mode & 0o100)
        self.is_in_place(states["best"])

    def test_a_file_that_cannot_be_put_back_is_no_success(self):
        s = self.s
        self.three_versions()
        self.end()
        self.app.unlink()
        self.app.mkdir()
        r = perfctl(s.dir / ".perf", "use", "1", check=False)
        self.assertEqual(r.returncode, 1)
        res = json.loads(r.stdout)
        self.assertEqual((res["not_in_place"], res["left_alone"][0]["file"]), ("1", "app.py"))
        self.assertNotIn("in_place", res)
        self.assertIn("not completely in place", r.stderr)

    def test_the_trail_claims_nothing_for_unchecked_attempts(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        base = s.read(".perf/baseline.json")["median"]
        self.time_parts(load=round(base * 0.6, 4), score=round(base * 0.3, 4), main=round(base * 0.99, 4))
        self.assertIn("whole program", s.run("left main", ok=False))
        self.assertIn("with commas", s.run("left load+other", ok=False))
        self.time_parts('--tried "skip the work" --part load --part score', load=0.001, score=round(base * 0.3, 4))
        s.write("app.py", "raise SystemExit(1)\n")
        s.run('check "broken idea" --part load --part score --less none', ok=False)
        s.write("app.py", app(0.1, 0.02))
        s.run('check "load and score" --part load --part score --less none')
        self.assertEqual({x["part"] for x in s.read(".perf/verdicts/001.json")["measured"]}, {"load", "score"})
        report = (s.dir / ".perf/reports/report.md").read_text()
        self.assertIn("skip the work: load: the copy's own timer showed less time; not verified, score: not faster", report)
        self.assertIn("none of them is a result", report)
        self.assertIn("- broken idea: ", report)

    def test_the_users_own_files_stay(self):
        s = self.s
        (s.dir / "part-1.csv").write_text("1\n2\n")
        self.start()
        self.confirm()
        s.run("measure")
        mine = s.dir / "my-results.json"
        mine.write_text("{}")
        mine.write_text("{ }")
        self.assertIn("nothing was timed", s.run('check "nothing" --part load=0.5 --less none', ok=False))
        self.assertEqual(s.stop().returncode, 2)  # the reminder after the confirmation, not one about this file
        self.assertNotIn("check", s.stop().stderr)
        s.write("app.py", app(0.5, 0.3) + "import helper\n")
        s.write("helper.py", "x = 1\n")
        s.write("cache.json", "{}")
        s.write("app.py", app(0.5, 0.3) + "import helper  # cache.json\n")
        res = s.run('check "no faster" --part load=0.5 --less none')
        self.assertEqual((res["verdict"], sorted(res["put_back"])), ("not kept", ["app.py", "helper.py"]))
        self.assertEqual(res["new_files_left_in_place"], ["cache.json"])
        self.assertTrue((s.dir / res["copies_of_what_was_replaced"] / "helper.py").is_file())
        self.assertTrue(mine.exists())
        self.assertNotIn("changed since the best version", s.run("next")["why"])
        s.write("app.py", app(0.1, 0.3))
        s.run('check "load faster" --part load=0.5 --less none')
        s.script(lambda: (s.dir / "part-1.csv").write_text("1\n"))  # an input nobody names, changed next to the program: on record and put back
        s.write("app.py", app(0.1, 0.3) + "# nothing\n")
        self.assertIn("part-1.csv", s.run('check "less input" --part load=0.1 --less none')["put_back"])
        self.assertEqual((s.dir / "part-1.csv").read_text(), "1\n2\n")
        s.write("app.py", app(0.1, 0.2) + "# other.json\n")
        (s.dir / "other.json").write_text("{}")
        s.run("use best")
        self.assertTrue(mine.exists() and (s.dir / "other.json").exists())
        self.assertEqual(self.app.read_text(), app(0.1, 0.3))

    def test_a_slow_program_goes_on_in_the_next_call(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.38, 0.3))  # under the 20% that needs no rounds, and far enough from noise on a busy machine
        check = 'check "a little less" --part load=0.5 --less none'
        with mock.patch.dict("os.environ", AIPERF_CALL_SECONDS="0"):  # the first call only measures, then one round in each
            res = s.run(check)
            self.assertEqual((res["verdict"], res["rounds_done"], res["rounds_at_most"]), ("not decided yet", 0, 12), res)
            self.assertIn("run the same `perfctl check` again", res["next"])
            self.assertEqual(self.app.read_text(), app(0.38, 0.3))
            self.assertIn("not decided yet", s.run("next")["why"])
            self.assertIn("not measured", s.run("close", ok=False))
            f = s.dir / ".perf/rounds.json"  # as a killed call leaves it
            f.write_text(json.dumps({k: v for k, v in json.loads(f.read_text()).items() if k != "tree"}))
            self.assertEqual([s.run(check)["rounds_done"] for _ in range(2)], [1, 2])
            for _ in range(10):
                res = s.run(check)
                if res["verdict"] != "not decided yet":
                    break
        self.assertEqual(res["verdict"], "kept", res)
        self.assertIn(len(s.read(".perf/verdicts/001.json")["outcome"]["round_gains_pct"]), light.LOOKS)
        self.assertFalse((s.dir / ".perf/rounds.json").exists())
        self.assertEqual(len((s.dir / ".perf/ledger.jsonl").read_text().splitlines()), 1)

        # Another version, or `use best`, gives the undecided one up; the record keeps it.
        with mock.patch.dict("os.environ", AIPERF_CALL_SECONDS="0"):
            s.write("app.py", app(0.38, 0.29))
            self.assertEqual(s.run('check "score a bit" --part score=0.3 --less none')["verdict"], "not decided yet")
            s.write("app.py", app(0.38, 0.28))
            for done in (0, 1):
                res = s.run('check "score a bit more" --part score=0.3 --less none')
                self.assertEqual((res["verdict"], res["version"], res["rounds_done"]), ("not decided yet", 2, done))
            s.run("use best")
        self.assertEqual(self.app.read_text(), app(0.38, 0.3))
        rows = [json.loads(x) for x in (s.dir / ".perf/ledger.jsonl").read_text().splitlines()]
        self.assertEqual([(r["change"], r["verdict"], r["flags"]) for r in rows[1:]],
                         [("score a bit more", "reject", ["undecided"])])
        self.assertEqual([r["unjudged"] for r in light.unjudged(Mission(s.dir / ".perf"))], ["score a bit"])

    def test_one_passing_failure_does_not_end_the_rounds(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        # fails exactly once, in the first round after the runs that `check` starts with
        flaky = "import os\nn = len(open('.perf/runs/n').read()) if os.path.exists('.perf/runs/n') else 0\nopen('.perf/runs/n', 'a').write('x')\n"
        s.write("app.py", flaky + "if os.path.exists('.perf/runs/001-after.json') and not os.path.exists('.perf/runs/failed'):\n"
                "    open('.perf/runs/failed', 'w').close()\n    print('image build failed')\n    raise SystemExit(2)\n" + app(0.42, 0.3))
        res = s.run('check "a little less" --part load=0.5 --less none')
        self.assertEqual(res["verdict"], "kept", res)
        self.assertTrue((s.dir / ".perf/runs/failed").exists())
        self.assertTrue(any("image build failed" in (json.loads(f.read_text()).get("failed_once") or "") for f in (s.dir / ".perf/runs").glob("*-round*.json")))

    def test_a_failed_run_shows_what_the_program_printed(self):
        self.app.write_text("print('no input file given')\nraise SystemExit(2)\n")
        self.start()
        self.confirm()
        self.assertIn("no input file given", self.s.run("measure", ok=False))

    def test_a_closing_comparison_that_was_cut_off_keeps_the_best_version(self):
        s = self.s
        self.start()
        self.confirm()
        s.run("measure")
        s.write("app.py", app(0.1, 0.1))
        s.run('check "both" --part load=0.1 --less none')
        m = Mission(s.dir / ".perf")
        path = snapshot.store(m) / "002-before.json"  # as `close` leaves it when it is killed in the middle
        now, first = (json.loads((path.parent / f).read_text()) for f in ("002-before.json", "001-before.json"))
        path.write_text(json.dumps(dict(now, files=first["files"], best_files=now["files"])))
        snapshot.take(m, 2, "after")
        snapshot.swap(m, 2, "before")
        self.assertEqual(self.app.read_text(), app(0.5, 0.3))
        for _ in range(light.MOST_REFUSALS):
            s.run('close --left "nothing"', ok=False)  # sent back to the second pass, but never more often than this
        res = s.run('close --left "nothing"')
        self.assertIn("confirmed by tester", res["goal"])
        self.assertIn("before the work on everything big was finished", res["tell_the_user"])
        self.assertEqual(self.app.read_text(), app(0.1, 0.1))

    @unittest.skipUnless(shutil.which("cc"), "no C compiler")
    def test_a_compiled_program_is_rebuilt_for_every_swap(self):
        s = self.s
        src = '#include <stdio.h>\n#include <unistd.h>\nint main(void){usleep(%d);puts("42");return 0;}\n'
        (s.dir / "p.c").write_text(src % 500000)
        build = "cc -o p p.c"
        import subprocess
        subprocess.run(build.split(), cwd=s.dir, check=True)
        (s.dir / ".gitignore").write_text("p\n")
        subprocess.run(["git", "init", "-q"], cwd=s.dir, check=True)
        self.start(run="./p", more="--output -")
        self.confirm()
        s.run("measure")
        s.write("p.c", src % 430000)
        res = s.run(f'check "sleep less" --part load=0.1 --less none --build "{build}"')
        self.assertEqual(res["verdict"], "kept", res)
        s.write("p.c", src % 800000)
        res = s.run(f'check "sleep more" --part load=0.1 --less none --build "{build}"')
        self.assertEqual((res["verdict"], (s.dir / "p.c").read_text()), ("not kept", src % 430000))
        t = __import__("time").perf_counter()
        subprocess.run(["./p"], cwd=s.dir, check=True, capture_output=True)
        self.assertLess(__import__("time").perf_counter() - t, 0.7)  # the program was rebuilt from the best source

    @unittest.skipUnless(shutil.which("cc"), "no C compiler")
    def test_a_program_that_its_command_compiles_runs_in_turn(self):
        s = self.s
        src = '#include <stdio.h>\n#include <unistd.h>\nint main(void){usleep(%d);puts("42");return 0;}\n'
        (s.dir / "p.c").write_text(src % 1500000)  # long enough that a compiler on a busy machine does not hide the gain
        (s.dir / "run.sh").write_text("cc -o /tmp/aiperf-p-$$ p.c && /tmp/aiperf-p-$$; rm -f /tmp/aiperf-p-$$\n")
        self.start(run="sh run.sh", more="--output -")
        self.confirm()
        s.run("measure")
        s.write("p.c", src % 1215000)
        res = s.run('check "sleep less" --part load=0.1 --less none')
        self.assertEqual(res["verdict"], "kept", res)
        self.assertTrue(list((s.dir / ".perf/runs").glob("001-*-round*.json")))  # too small a gain for separate runs
        self.end_with_final_check()

    @unittest.skipUnless(shutil.which("cc"), "no C compiler")
    def test_a_missing_build_command_is_asked_for_and_drops_nothing(self):
        s = self.s
        src = '#include <stdio.h>\n#include <unistd.h>\nint main(void){usleep(%d);puts("42");return 0;}\n'
        (s.dir / "p.c").write_text(src % 500000)
        (s.dir / "tool.py").write_text("import subprocess\nC = 'c' + 'c'\nsubprocess.run([C, '-o', '.perf/runs/p', 'p.c'], check=True)\n"
                                       "print(subprocess.run(['.perf/runs/p'], capture_output=True, text=True).stdout)\n")
        self.start(run="python3 tool.py", more="--output -")
        self.confirm()
        s.run("measure")
        s.write("p.c", src % 430000)
        self.assertIn("--build none", s.run('check "sleep less" --part load=0.1 --less none', ok=False))
        self.assertEqual((s.dir / "p.c").read_text(), src % 430000)
        self.assertEqual((s.dir / ".perf/ledger.jsonl").read_text() if (s.dir / ".perf/ledger.jsonl").exists() else "", "")
        self.assertEqual(s.run('check "sleep less" --part load=0.1 --less none --build none')["verdict"], "kept")

    def end_with_final_check(self):
        for _ in range(light.MOST_REFUSALS):
            self.s.run('close --left "nothing"', ok=False)
        self.assertGreater(self.s.run('close --left "nothing"')["original_and_best_in_turn"]["times_better"], 1.05)

    def test_parts_are_shares_of_the_goals_own_time(self):
        s = self.s
        self.app.write_text("import time\ntime.sleep(0.8)\nt = time.time()\ntime.sleep(0.4)\nprint('{\"seconds\": %.4f}' % (time.time() - t))\n"
                            "open('out.json', 'w').write('{\"total\": 1}')\n")
        self.start(more="--output out.json --metric seconds")
        self.confirm()
        self.assertLess(s.run("measure")["original"], 0.6)
        res = self.time_parts(setup=0.8, search=0.2, sort=0.1)
        self.assertEqual(res["not_in_the_goal"], {"setup": 0.8})
        self.assertAlmostEqual(light.timings(Mission(s.dir / ".perf"))["search"], 0.5, delta=0.05)
        res = self.time_parts('--tried "sort less" --part sort', sort=0.05)
        self.assertIn("faster for sort", res["next"])

    def test_where_does_not_profile_the_client_of_a_container(self):
        s = self.s
        (s.dir / "run.sh").write_text("docker() { python3 app.py; }\ndocker run app\n")
        self.assertIn("cpu.max", self.start(run="sh run.sh")["cpu_limit"])
        self.confirm()
        s.run("measure")
        res = s.run("where")
        self.assertIn("container", res["not_profiled"])
        self.assertIn("scratch", res["do_this"])

    def test_where_downloads_nothing_by_itself(self):
        s = self.s
        self.start(more="--output out.json")
        self.confirm()
        s.run("measure")
        with tempfile.TemporaryDirectory() as t, mock.patch.dict("os.environ", PATH=f"{t}:/usr/bin:/bin", AIPERF_TOOLS_DIR=t):
            if shutil.which("py-spy", path=os.environ["PATH"]):
                self.skipTest("py-spy is a system package here")
            self.assertIn("nothing was downloaded", s.run("where", ok=False))

    @unittest.skipUnless(shutil.which("py-spy"), "py-spy is not installed")
    def test_where_lists_the_largest_parts(self):
        s = self.s
        self.app.write_text("def hot():\n    return sum(i * i for i in range(25000000))\n\n\nprint(hot())\n")  # long enough for py-spy to read a large Python first
        self.start(more="--output -")
        self.confirm()
        s.run("measure")
        res = s.run("where")
        self.assertIn("app.py", res["own_time"][0]["part"])
        self.assertIn("seconds", res["own_time"][0])
        self.assertNotIn("waits", res)

    def test_where_tries_again_when_the_profiler_was_not_ready(self):
        s, tools = self.s, Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tools, True)
        fake = tools / "py-spy"  # finds no Python the first time, as on a slow machine, and one the second time
        fake.write_text(f"""#!{sys.executable}
import pathlib, sys
seen = pathlib.Path({str(tools / 'seen')!r})
if not seen.exists():
    seen.touch()
    sys.exit("Error: No python processes found in process 7 or any of its subprocesses")
pathlib.Path(sys.argv[sys.argv.index("-o") + 1]).write_text("hot (app.py:2) 40\\n")
""")
        fake.chmod(0o755)
        self.start(more="--output out.json")
        self.confirm()
        s.run("measure")
        with mock.patch.dict("os.environ", PATH=f"{tools}:{os.environ['PATH']}"):
            self.assertIn("app.py", s.run("where")["own_time"][0]["part"])

    @unittest.skipUnless(shutil.which("py-spy"), "py-spy is not installed")
    def test_where_says_when_the_program_only_waits(self):
        s = self.s
        self.app.write_text("import subprocess\n\nn = sum(i * i for i in range(3000000))\nsubprocess.run(['sleep', '1.5'])\nprint(n)\n")
        self.start(more="--output -")
        self.confirm()
        s.run("measure")
        res = s.run("where")
        self.assertIn("child process", res["waits"])
        self.assertLess(sum(r["seconds"] for r in res["own_time"]), 1)

    def test_an_uneven_program_can_still_be_judged(self):
        s = self.s
        uneven = "import os\nimport time\n\nk = len(os.listdir('.perf/runs')) + int(time.time() * 10) % 4\ntime.sleep(0.4 + 0.2 * (k % 4))\nprint(7)\n"
        self.app.write_text(uneven)
        self.start(more="--output -")
        self.confirm()
        s.run("measure")
        self.app.write_text("print(7)\n")
        res = s.run('check "no waiting" --part load=0.1 --less none')
        self.assertEqual(res["verdict"], "kept", res)


class CpuLimitTest(unittest.TestCase):
    def test_a_limit_that_libraries_do_not_see_is_reported(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("os.cpu_count", return_value=8):
            say = lambda cmd, inv={}: light.cpu_limit({"command": cmd.split()}, t, inv)  # noqa: E731
            self.assertIn("1 of 8", say("docker run --cpus=1 app"))
            self.assertIn("1.5 of 8", say("docker run --cpus 1.5 app"))
            self.assertIn("2 of 8", say("python3 app.py", {"host": {"cgroup_limits": {"cpu_quota_cores": 2.0}}}))
            self.assertIsNone(say("docker run --cpus 8 app"))
            self.assertIsNone(say("python3 app.py"))
            (Path(t) / "bench.py").write_text('run(["docker", "run", "--cpus", "1", "app"])\n')
            self.assertIn("1 of 8", say("python3 bench.py"))
            (Path(t) / "compose.yaml").write_text("services:\n  app:\n    cpus: '0.5'\n")
            self.assertIn("0.5 of 8", say("docker compose up"))


class SpecialistsTest(unittest.TestCase):
    def test_every_specialist_exists(self):
        from aiperf import roster, scenarios
        asks = scenarios.specialists()
        self.assertLessEqual(set(asks), roster.agent_ids())
        self.assertIn("research-scout", asks)
        self.assertTrue(all(asks.values()))

    def test_commands_that_belong_to_light_say_so_elsewhere(self):
        from helpers import Project
        p = Project()
        self.addCleanup(p.cleanup)
        for cmd in (["check", "x"], ["use", "best"], ["where"], ["mode", "quick"]):
            r = perfctl(p.perf, *cmd, check=False)
            self.assertIn("full mode", r.stderr)


if __name__ == "__main__":
    unittest.main()

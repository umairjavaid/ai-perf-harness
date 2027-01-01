"""Snapshots and automatic undo, the output check, and alternating before/after captures, on a real small program."""
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, Project, hook, perfctl, write

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import integrity, outputs, snapshot  # noqa: E402
from aiperf.state import Mission  # noqa: E402

# The outcome is a number the program prints, not wall time, so these tests do not depend on how busy the machine is.
PROGRAM = '''import json
import knob
json.dump({"answer": knob.ANSWER}, open("result.json", "w"))
for i in range(%d):
    print(json.dumps({"step_time_ms": knob.MS + i * 0.01, "link_bw_gbs": knob.BW, "peak_mem_gb": 1}))
'''
KNOB = "MS = %s\nBW = %s\nANSWER = %s\n"


class Loop(Project):
    def __init__(self, git=False, rows=5, repeat=1, outputs_rule=True):
        super().__init__()
        (self.dir / "bench.py").write_text(PROGRAM % rows)
        self.knob(100, 40, 1.0)
        if git:
            subprocess.run("git init -q && git add bench.py knob.py", shell=True, cwd=self.dir, check=True)
        self.recipe = write(self.perf / "recipes/main.json", {
            "command": [sys.executable, "bench.py"], "cwd": "../..", "device": "cpu", "limits": {"memory_gb": 0.3}, "repeat": repeat,
            "outcome_metric": "step_time_ms", "unit": "ms",
            "parse": {"outcome": "step_time_ms", "mechanism": {"link_bw_gbs": "link_bw_gbs"}, "guards": {"peak_mem_gb": "peak_mem_gb"}},
            **({"outputs": {"file": "result.json", "compare": "json", "rtol": 0.01}} if outputs_rule else {})})
        self.hash = json.loads(perfctl(self.perf, "recipe-hash", self.recipe).stdout)["recipe_hash"]

    def knob(self, ms, bw, answer=1.0):
        (self.dir / "knob.py").write_text(KNOB % (ms, bw, answer))

    def open(self, n=1, files=None):
        path = self.contract(n, recipe=self.hash, key=f"k{n}")
        if files:
            c = json.loads(path.read_text())
            c["change"]["files"] = files
            write(path, c)
        r = hook("post_write.py", {"cwd": str(self.dir), "tool_input": {"file_path": str(path)}})
        assert r.returncode == 0, r.stderr
        return path

    def capture(self, n, side, check=True):
        return perfctl(self.perf, "capture", "--recipe", self.recipe, "--out", self.perf / f"runs/{n:03d}-{side}.json", check=check)

    def verdict(self, n=1, *extra, check=True):
        r = perfctl(self.perf, "verdict", "--contract", self.perf / f"contracts/{n:03d}.json", "--before", self.perf / f"runs/{n:03d}-before.json",
                    "--after", self.perf / f"runs/{n:03d}-after.json", *extra, check=check)
        return json.loads(r.stdout) if r.returncode == 0 else r


class Undo(unittest.TestCase):
    def loop(self, change, **kw):
        p = Loop(**kw)
        p.open()
        p.capture(1, "before")
        change(p)
        p.capture(1, "after")
        return p

    def test_reject_puts_files_back(self):
        for git in (False, True):
            with self.subTest(git=git):
                def change(p):
                    p.knob(120, 40)
                    (p.dir / "helper.py").write_text("x = 1\n")
                p = self.loop(change, git=git)
                res = p.verdict()
                self.assertEqual(res["verdict"], "reject")
                self.assertEqual((p.dir / "knob.py").read_text(), KNOB % (100, 40, 1.0))
                self.assertFalse((p.dir / "helper.py").exists())
                self.assertTrue((p.perf / "snapshots/001-removed/helper.py").exists())
                self.assertTrue((p.dir / "result.json").exists(), "the benchmark's own output is not part of the change")
                self.assertEqual(res["undo"]["also"], "restore last-known-good env")
                self.assertEqual(perfctl(p.perf, "verify").returncode, 0)

    def test_accept_and_keep_changes_leave_files(self):
        p = self.loop(lambda p: p.knob(80, 95))
        self.assertEqual(p.verdict()["verdict"], "accept")
        self.assertIn("MS = 80", (p.dir / "knob.py").read_text())
        r = perfctl(p.perf, "snapshot", "restore", "--iteration", "1", check=False)
        self.assertIn("without a contract", r.stderr)
        p = self.loop(lambda p: p.knob(120, 40))
        self.assertNotIn("undo", p.verdict(1, "--keep-changes"))
        self.assertIn("MS = 120", (p.dir / "knob.py").read_text())

    def test_later_edits_are_not_overwritten(self):
        p = self.loop(lambda p: p.knob(120, 40))
        p.knob(130, 41)
        res = p.verdict()
        self.assertEqual(res["undo"]["left_alone"][0]["file"], "knob.py")
        self.assertIn("MS = 130", (p.dir / "knob.py").read_text())

    def test_files_the_contract_does_not_name_are_left_and_listed(self):
        p = Loop()
        (p.dir / "other.py").write_text("a = 1\n")
        p.open(files=["./knob.py", "lib/"])
        p.capture(1, "before")
        p.knob(120, 40)
        (p.dir / "lib").mkdir()
        (p.dir / "lib/new.py").write_text("x = 1\n")
        (p.dir / "notes.py").write_text("mine = 1\n")
        (p.dir / "other.py").write_text("a = 2\n")
        p.capture(1, "after")
        undo = p.verdict()["undo"]
        self.assertEqual((undo["restored"], undo["moved_aside"]), (["knob.py"], ["lib/new.py"]))
        self.assertEqual(undo["not_declared"]["files"], ["notes.py", "other.py"])
        self.assertEqual((p.dir / "notes.py").read_text(), "mine = 1\n")
        self.assertEqual((p.dir / "other.py").read_text(), "a = 2\n")
        perfctl(p.perf, "snapshot", "restore", "--iteration", "1", "--all")
        self.assertEqual((p.dir / "other.py").read_text(), "a = 1\n")
        self.assertEqual((p.perf / "snapshots/001-removed/other.py").read_text(), "a = 2\n")

    def test_everything_an_undo_replaces_is_kept(self):
        p = self.loop(lambda p: p.knob(120, 40))
        undo = p.verdict()["undo"]
        self.assertIn("MS = 120", (p.dir / undo["copies"] / "knob.py").read_text())
        self.assertIn("change.files", undo["note"])

    def test_deleted_file_and_mode_come_back(self):
        def change(p):
            (p.dir / "run.sh").unlink()
        p = Loop()
        (p.dir / "run.sh").write_text("echo\n")
        (p.dir / "run.sh").chmod(0o755)
        p.open()
        p.capture(1, "before")
        change(p)
        p.capture(1, "after")
        p.verdict()
        self.assertEqual((p.dir / "run.sh").stat().st_mode & 0o777, 0o755)

    def test_first_edit_takes_the_copy_when_the_contract_came_from_the_shell(self):
        p = Loop()
        p.contract(1, recipe=p.hash)
        hook("pre_bash.py", {"cwd": str(p.dir), "tool_input": {"command": "sed -i s/100/120/ knob.py"}})
        self.assertIsNotNone(snapshot.manifest(Mission(p.perf), 1, "before"))

    def test_damaged_copy_is_refused(self):
        p = self.loop(lambda p: p.knob(120, 40))
        for blob in (p.perf / "snapshots/objects").iterdir():
            blob.write_text("evil")
        res = p.verdict()
        self.assertIn("damaged", res["undo"]["left_alone"][0]["why"])
        self.assertIn("MS = 120", (p.dir / "knob.py").read_text())


class Outputs(unittest.TestCase):
    def test_a_faster_wrong_answer_is_rejected(self):
        for answer, want in ((1.005, "accept"), (1.5, "reject")):
            p = Loop()
            p.open()
            p.capture(1, "before")
            p.knob(80, 95, answer)
            p.capture(1, "after")
            res = p.verdict()
            self.assertEqual(res["verdict"], want, res["reason"])
        self.assertIn("output_match", res["reason"])

    def test_stale_result_file_is_refused(self):
        p = Loop()
        p.capture(1, "before")
        (p.dir / "bench.py").write_text((PROGRAM % 5).replace("json.dump(", "(lambda *a: None)("))
        text = (p.dir / "result.json").read_text()
        (p.dir / "bench.py").write_text("\n".join(l for l in (PROGRAM % 5).splitlines() if "result.json" not in l))
        r = p.capture(1, "after", check=False)
        self.assertIn("left over from an earlier one", r.stderr)
        self.assertEqual((p.dir / "result.json").read_text(), text)

    def test_edited_copy_voids_and_missing_rule_warns(self):
        p = Loop()
        p.open()
        p.capture(1, "before")
        p.knob(80, 95, 9)
        p.capture(1, "after")
        for f in (p.perf / "outputs").glob("001-after*"):
            f.write_text('{"answer": 1.0}')
        self.assertEqual(p.verdict()["verdict"], "void")
        p = Loop(outputs_rule=False)
        p.open()
        p.capture(1, "before")
        p.knob(80, 95)
        p.capture(1, "after")
        res = p.verdict()  # the fixture's user decided to go without the check, with a reason
        self.assertEqual((res["verdict"], res["answer"]["by"]), ("accept", "nobody"))
        self.assertTrue(any("answer was not checked" in w for w in res["warnings"]))
        perfctl(p.perf, "report")
        self.assertIn("Answer: **not checked**; test decided to go without: test: made-up runs", (p.perf / "reports/report.md").read_text())

    def test_the_report_names_what_checked_the_answer_and_what_became_of_the_files(self):
        def report(p):
            perfctl(p.perf, "report")
            return (p.perf / "reports/report.md").read_text()
        p = Loop()
        p.open()
        p.capture(1, "before")
        p.knob(80, 95)
        p.capture(1, "after")
        self.assertEqual(p.verdict()["answer"], {"by": "outputs"})
        self.assertIn("Answer: the outputs before and after were compared and match", report(p))
        p = Loop(outputs_rule=False)
        doc = json.loads((p.perf / "mission.json").read_text())
        doc["guards"] = [{"name": "peak_mem_gb", "kind": "max", "limit": 75, "checks_answer": True}]
        p.put_mission(doc, waive=False)
        p.open()
        p.capture(1, "before")
        p.knob(80, 95)
        p.capture(1, "after")
        res = p.verdict()
        self.assertEqual((res["verdict"], res["answer"]["by"]), ("accept", "guards"))
        self.assertIn("Answer: checked by peak_mem_gb", report(p))
        for extra, said in (((), "Rolled back."), (("--keep-changes",), "**Not rolled back**: --keep-changes was given.")):
            p = Loop()
            p.open()
            p.capture(1, "before")
            p.knob(80, 95, 9.0)  # faster and wrong
            p.capture(1, "after")
            self.assertEqual(p.verdict(1, *extra)["verdict"], "reject")
            self.assertIn(said, report(p))
            self.assertEqual("MS = 80" in (p.dir / "knob.py").read_text(), bool(extra))

    def test_nothing_is_accepted_without_a_check_of_the_answer(self):
        p = Loop(outputs_rule=False)
        mission = p.perf / "mission.json"
        p.put_mission(json.loads(mission.read_text()), waive=False)
        p.open()
        r = perfctl(p.perf, "capture-pair", "--contract", p.perf / "contracts/001.json", "--recipe", p.perf / "recipes/main.json", check=False)
        self.assertIn("same answer", r.stderr)  # before the time is spent
        p.capture(1, "before")
        p.knob(80, 95)
        p.capture(1, "after")
        res = p.verdict()
        self.assertEqual(res["verdict"], "void")
        self.assertIn("same answer", res["reason"])
        self.assertFalse((p.perf / "ledger.jsonl").exists() and (p.perf / "ledger.jsonl").read_text().strip())
        self.assertNotEqual(perfctl(p.perf, "confirm-slo", "--by", "me", "--no-answer-check", " ", check=False).returncode, 0)
        perfctl(p.perf, "confirm-slo", "--by", "me", "--no-answer-check", "random by design")
        res = p.verdict()  # the same two runs, now that a person has decided
        self.assertEqual((res["verdict"], res["answer"]["reason"]), ("accept", "random by design"))

    def test_rules(self):
        p = Project()
        a, b = p.dir / "a", p.dir / "b"

        def same(rule, x, y):
            a.write_text(x), b.write_text(y)
            return outputs.compare(rule, a, b)[0]
        self.assertFalse(same({}, "1", "1 "))
        self.assertTrue(same({"compare": "text", "min_match": 0.5}, "a\nb", "a\nc"))
        self.assertFalse(same({"compare": "text"}, "a\nb", "a"))
        self.assertTrue(same({"compare": "text", "rtol": 0.05}, "steps 80 loss_last20 7.0852 val_loss 7.0845\n", "steps 80 loss_last20 7.1719 val_loss 7.1758\n"))
        self.assertFalse(same({"compare": "text", "rtol": 0.05}, "steps 80 loss_last20 7.0852 val_loss 7.0845\n", "steps 80 loss_last20 8.5000 val_loss 7.0845\n"))
        self.assertFalse(same({"compare": "text", "rtol": 0.05}, "steps 80 loss_last20 7.0852\n", "steps 40 loss_last20 7.0852\n"))
        self.assertFalse(same({"compare": "text", "rtol": 0.05}, "steps 80 loss_last20 7.0852\n", "steps 80 other_key 7.0852\n"))
        self.assertTrue(same({"compare": "text", "rtol": 0.01}, "step #1 loss=-1.2e-3", "step #1 loss=-0.00121"))
        for loss in ("1e999", "-1e999", "NaN", "inf"):
            with self.subTest(loss=loss):
                self.assertFalse(same({"compare": "text", "rtol": 0.01}, "loss=1.2", f"loss={loss}"))
                self.assertFalse(same({"compare": "text", "rtol": 0.01}, f"loss={loss}", f"loss={loss}"))
        self.assertTrue(same({"compare": "json", "atol": 0.1}, '{"x": 1}\n{"x": [2]}', '{"x": 1.05}\n{"x": [2]}'))
        self.assertFalse(same({"compare": "json", "rtol": 1}, '{"x": NaN}', '{"x": NaN}'))
        self.assertFalse(same({"compare": "json"}, "", " \n"))
        self.assertFalse(same({"compare": "json"}, '{"x": [1], "x[0]": 2}', '{"x": [3], "x[0]": 2}'))
        self.assertTrue(same({"compare": "json"}, '{"x.y": 1, "x": {"y": 2}}', '{"x": {"y": 2}, "x.y": 1}'))
        self.assertFalse(same({"compare": "json"}, '{"x": 1}', '{"x": 1, "y": null}'))
        self.assertFalse(same({"compare": "json"}, '{"x": true}', '{"x": 1}'))
        self.assertFalse(same({"compare": "text"}, "", ""))
        self.assertTrue(outputs.problems({"file": "x", "compare": "vibes"}))
        self.assertTrue(outputs.problems({"file": "x", "min_match": 0}))


class Pairs(unittest.TestCase):
    def pair(self, p, *extra, check=True):
        return perfctl(p.perf, "capture-pair", "--contract", p.perf / "contracts/001.json", "--recipe", p.recipe, *extra, check=check)

    def test_rounds_alternate_and_end_in_the_after_state(self):
        p = Loop(rows=1, repeat=5)
        p.open()
        self.assertIn("make the change first", self.pair(p, check=False).stderr)
        p.knob(80, 95)
        res = json.loads(self.pair(p, "--rounds", "3").stdout)
        self.assertEqual([r["gain_pct"] for r in res["rounds"]], [20.0, 20.0, 20.0])
        self.assertEqual(res["before"]["n"], 6)
        self.assertIn("MS = 80", (p.dir / "knob.py").read_text())
        order = [Path(x["run"]).name for x in map(json.loads, (p.perf / "captures.jsonl").read_text().splitlines()) if "round" in x["run"]]
        self.assertEqual([o.split("-")[1] for o in order], ["before", "after", "after", "before", "before", "after"])
        v = p.verdict()
        self.assertEqual(v["verdict"], "accept", v["reason"])
        self.assertEqual(len(v["outcome"]["round_gains_pct"]), 3)
        self.assertFalse(any("not produced by" in w for w in v["warnings"]))

    def test_a_long_pair_goes_on_in_the_next_call(self):
        p = Loop(rows=1, repeat=5)
        p.open()
        p.knob(80, 95)
        with mock.patch.dict("os.environ", AIPERF_CALL_SECONDS="0"):  # one round in each call
            res = json.loads(self.pair(p).stdout)
            self.assertEqual((res["open"]["rounds_done"], res["open"]["rounds_at_most"]), (1, 12))
            self.assertIn("run the same command again", res["next"])
            self.assertEqual(json.loads(self.pair(p).stdout)["open"]["rounds_done"], 2)
            p.knob(80, 96)  # another version: its rounds start again
            self.assertEqual(json.loads(self.pair(p).stdout)["open"]["rounds_done"], 1)
            f = p.perf / "runs/001-after-round1.json"
            f.write_text(f.read_text().replace("80", "70"))  # and so do rounds that somebody edited
            self.assertEqual(json.loads(self.pair(p).stdout)["open"]["rounds_done"], 1)
            for _ in range(2):
                res = json.loads(self.pair(p).stdout)
        self.assertNotIn("open", res)
        self.assertEqual(len(res["rounds"]), 3)
        self.assertEqual(p.verdict()["verdict"], "accept")

    def test_rounds_so_far_are_kept_when_another_measurement_holds_the_machine(self):
        import perfctl as engine
        p = Loop(rows=5)
        p.open()
        p.knob(80, 95)
        real, calls = engine.do_capture, []

        def busy(*args, **kw):  # the machine is taken in the middle of the second round
            calls.append(1)
            if len(calls) == 4:
                raise engine.window.Busy("perfctl: not measured: another run is measuring")
            return real(*args, **kw)
        argv = ["--perf-dir", str(p.perf), "capture-pair", "--contract", str(p.perf / "contracts/001.json"), "--recipe", str(p.recipe)]
        with mock.patch.object(engine, "do_capture", busy), mock.patch.object(engine, "STARTED", time.monotonic()), \
                mock.patch("builtins.print") as said:  # STARTED: the engine may have been imported long ago by another test
            engine.main(argv)
        res = json.loads(said.call_args_list[-1].args[0])
        self.assertEqual((res["open"]["rounds_done"], len(res["rounds"])), (1, 1))
        self.assertIn("another run", res["open"]["waits_for"])
        self.assertIn("MS = 80", (p.dir / "knob.py").read_text())
        res = json.loads(self.pair(p).stdout)  # goes on with the second round
        self.assertEqual(len(res["rounds"]), 3)
        self.assertEqual(p.verdict()["verdict"], "accept")

    def test_a_verdict_on_undecided_rounds_gives_the_change_up(self):
        p = Loop(rows=3)
        p.open()
        p.knob(80, 95)
        with mock.patch.dict("os.environ", AIPERF_CALL_SECONDS="0"):
            self.pair(p)
        v = p.verdict()
        self.assertEqual((v["verdict"], v["flags"]), ("reject", ["undecided"]), v["reason"])

    def test_verdicts_at_the_same_moment_count_once(self):
        for _ in range(3):
            p = Loop()
            p.open()
            p.knob(80, 95)
            self.pair(p, "--rounds", "3")
            runs = [str(p.perf / f"runs/001-{s}.json") for s in ("before", "after")]
            cmd = [sys.executable, str(ROOT / "scripts/perfctl.py"), "--perf-dir", str(p.perf), "verdict", "--contract", str(p.perf / "contracts/001.json"),
                   "--before", runs[0], "--after", runs[1]]
            procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(3)]
            ends = [(x.communicate()[1], x.returncode) for x in procs]
            self.assertEqual(sum(code == 0 for _, code in ends), 1, ends)
            self.assertEqual(sum("already has a final verdict" in err for err, _ in ends), 2, ends)
            for f in ("ledger.jsonl", "tried.jsonl"):
                self.assertEqual(len((p.perf / f).read_text().splitlines()), 1)

    def test_a_judging_command_is_refused_while_another_runs_and_after_a_kill_it_is_not(self):
        p = Loop()
        hold = subprocess.Popen([sys.executable, "-c", "import sys, time; sys.path.insert(0, sys.argv[1])\nfrom aiperf import integrity\n"
                                 "with integrity.alone(sys.argv[2], 'check'):\n    print('held', flush=True); time.sleep(60)", str(ROOT / "scripts"), str(p.perf)],
                                stdout=subprocess.PIPE, text=True)
        self.addCleanup(hold.stdout.close)
        self.assertEqual(hold.stdout.readline().strip(), "held")
        with self.assertRaises(integrity.Busy) as e, integrity.alone(p.perf, "verdict", wait_s=0.1):
            pass
        self.assertIn("perfctl check", str(e.exception))
        hold.kill()
        hold.wait()
        with integrity.alone(p.perf, "try", wait_s=0.1), integrity.alone(p.perf, "verdict", wait_s=0.1):  # one command inside another
            pass

    def test_pooled_rounds_do_not_count_gpu_hours_twice(self):
        p = Loop()
        p.open()
        p.knob(80, 95)
        self.pair(p, "--rounds", "3")
        rows = [json.loads(x) for x in (p.perf / "captures.jsonl").read_text().splitlines()]
        self.assertEqual([r["gpu_hours"] for r in rows if "round" not in Path(r["run"]).name and Path(r["run"]).name.startswith("001-")], [0, 0])

    def test_edited_rounds_void(self):
        p = Loop()
        p.open()
        p.knob(80, 95)
        self.pair(p)
        f = p.perf / "runs/001-after.json"
        run = json.loads(f.read_text())
        run["rounds"][0]["after"] = 1
        f.write_text(json.dumps(run))
        self.assertEqual(p.verdict()["verdict"], "void")

    def test_an_edit_during_a_pair_is_kept_and_reported(self):
        # The program edits a file itself, once, while a chosen side is in place: the same as a person saving it then.
        for named in (True, False):
            for side, ms in (("before", 100), ("after", 80)):
                with self.subTest(named=named, side=side):
                    p = Loop(rows=1, repeat=5)
                    (p.dir / "bench.py").write_text((PROGRAM % 1) + f"""
import os
if knob.MS == {ms} and not os.path.exists("/{p.dir}/.perf/once"):
    open("/{p.dir}/.perf/once", "w").close()
    open("knob.py", "a").write("MINE = 1\\n")
""")
                    p.open(files=["knob.py"] if named else None)
                    p.knob(80, 95)
                    r = self.pair(p, check=False)
                    copies = [f.read_text() for f in (p.perf / "snapshots/001-removed").glob("knob.py*")]
                    now = (p.dir / "knob.py").read_text()
                    self.assertIn("MS = 80", now)
                    self.assertTrue(any("MINE" in x for x in [*copies, now]), r.stderr)
                    self.assertEqual(r.returncode != 0, named, r.stderr)
                    if copies:
                        self.assertIn("001-removed/knob.py", r.stderr)

    def test_a_pair_leaves_files_the_contract_does_not_name(self):
        p = Loop(rows=1, repeat=5)
        p.open(files=["knob.py"])
        (p.dir / "notes.py").write_text("mine = 1\n")
        self.assertIn("nothing to swap", self.pair(p, check=False).stderr)
        p.knob(80, 95)
        res = json.loads(self.pair(p).stdout)
        self.assertEqual((res["swapped"], res["not_swapped"]["files"]), (["knob.py"], ["notes.py"]))

    def test_a_failing_side_still_leaves_the_after_files(self):
        p = Loop()
        p.knob("1/0", 40)
        p.open()
        p.knob(80, 95)
        r = self.pair(p, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("MS = 80", (p.dir / "knob.py").read_text())
        self.assertIsNone(snapshot.swapped(Mission(p.perf)))

    def test_a_killed_pair_blocks_captures_until_restored(self):
        p = Loop()
        p.open()
        p.knob(80, 95)
        m = Mission(p.perf)
        snapshot.take(m, 1, "after")
        snapshot.swap(m, 1, "before")  # as if the process died here
        self.assertIn("cut off", p.capture(1, "after", check=False).stderr)
        perfctl(p.perf, "snapshot", "restore", "--iteration", "1", "--to", "after")
        self.assertIn("MS = 80", (p.dir / "knob.py").read_text())
        p.capture(1, "after")

    def test_compiled_sources_need_a_build_command(self):
        p = Loop()
        (p.dir / "a.c").write_text("int a;\n")
        p.open()
        (p.dir / "a.c").write_text("int b;\n")
        self.assertIn("--build", self.pair(p, check=False).stderr)
        self.assertEqual(self.pair(p, "--build", "cp a.c a.out").returncode, 0)
        self.assertEqual((p.dir / "a.out").read_text(), "int b;\n")


if __name__ == "__main__":
    unittest.main()

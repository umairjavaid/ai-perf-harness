"""Two measurements at once make each other slower: perfctl lets one run at a time per machine or device, across projects."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, ROOT, Project, perfctl, write

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import window  # noqa: E402

# Notes when it starts and ends, so a test can see whether two runs overlapped. It ends when the test says so, however slow the machine is.
JOB = """import json, os, sys, time
def note(what):
    with open(sys.argv[1], "a") as f:
        f.write(what + "\\n")
note("start")
for _ in range(600):
    if os.path.exists(sys.argv[1] + ".go"):
        break
    time.sleep(0.1)
note("end")
print(json.dumps({"step_time_ms": 1.0}))
"""


class Locks(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        env = mock.patch.dict(os.environ, AIPERF_LOCK_DIR=d.name)
        env.start()
        self.addCleanup(env.stop)

    def together(self, a, b) -> bool:
        with window.alone(a, "first", 0):
            try:
                with window.alone(b, "second", 0):
                    return True
            except window.Busy as e:
                self.assertIn("first (process", str(e))
                return False

    def test_who_may_run_together(self):
        cpu = window.needs("cpu", None, {})
        gpu0, gpu1 = (window.needs("gpu", None, {"CUDA_VISIBLE_DEVICES": x}) for x in ("0", "1"))
        both, every = window.needs("gpu", None, {"CUDA_VISIBLE_DEVICES": "0,1"}), window.needs("gpu", None, {})
        named = window.needs("gpu", None, {"CUDA_VISIBLE_DEVICES": "GPU-6f2a"})  # a name cannot be matched with a number
        far, farther = window.needs("gpu", "cluster", {}, "a"), window.needs("gpu", "cluster", {}, "b")
        for a, b, fine in ((cpu, cpu, False), (cpu, gpu0, False), (gpu0, cpu, False), (gpu0, gpu0, False), (gpu0, gpu1, True), (gpu0, both, False),
                           (gpu1, every, False), (every, gpu1, False), (named, gpu0, False), (far, cpu, True), (far, far, False), (far, farther, True),
                           (window.needs(None, None, {}), gpu0, False), (window.needs("tpu", None, {}), window.needs("tpu", None, {}), False)):
            self.assertEqual(self.together(a, b), fine, (a, b))
        with window.alone(cpu, "after", 0) as note:  # every lock was given back
            self.assertTrue(note["exclusive"])

    def test_no_lock_is_said_and_links_are_not_followed(self):
        victim = write(self.dir / "victim", {"keep": 1})
        (self.dir / "machine.lock").symlink_to(victim)
        with mock.patch("sys.stderr"), window.alone(window.needs("cpu", None, {}), "x", 0) as note:
            self.assertFalse(note["exclusive"])
        self.assertEqual(json.loads(victim.read_text()), {"keep": 1})

    def test_the_folder_is_shared_and_never_a_link(self):
        with mock.patch.dict(os.environ), mock.patch.object(window, "Path", lambda x: self.dir if x == "/tmp" else Path(x)):
            del os.environ["AIPERF_LOCK_DIR"]
            d = window.folder()
            self.assertEqual((d, d.stat().st_mode & 0o7777, window.folder()), (self.dir / "aiperf-locks", 0o1777, d))
            d.rmdir()
            d.symlink_to(self.dir)
            self.assertRaises(OSError, window.folder)

    def test_load_of_others(self):
        since = window.load()
        other = subprocess.Popen([sys.executable, "-c", "while True: pass"])
        try:
            time.sleep(1)
            seen = window.others(since)
            if seen is None:
                self.skipTest("this system does not count the work of its CPUs")
            self.assertGreater(seen, 0.5)
        finally:
            other.kill()
            other.wait()
        self.assertIsNone(window.crowded({"other_cpus": 0.4}))
        self.assertIn("other programs", window.crowded({"other_cpus": 10_000}))
        self.assertIsNone(window.crowded(None))


@unittest.skipIf(os.name == "nt", "no file locks")
class Captures(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.log = Path(d.name) / "log"
        self.env = dict(os.environ, AIPERF_LOCK_DIR=d.name)

    def project(self):
        p = Project()
        self.addCleanup(p.cleanup)
        (p.dir / "job.py").write_text(JOB)
        write(p.perf / "recipes/main.json", {"command": [sys.executable, "job.py", str(self.log)], "cwd": str(p.dir), "device": "cpu",
                                             "limits": {"memory_gb": 0.2}, "outcome_metric": "step_time_ms", "parse": {"outcome": "step_time_ms"}})
        return p

    def start(self, p):
        return subprocess.Popen([sys.executable, str(PERFCTL), "--perf-dir", str(p.perf), "capture", "--recipe", str(p.perf / "recipes/main.json"),
                                 "--out", str(p.perf / "runs/x.json")], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def started(self):
        for _ in range(600):
            if self.log.exists():
                return
            time.sleep(0.1)
        self.fail("the job did not start")

    def test_two_projects_take_turns(self):
        a, b = self.project(), self.project()
        first = self.start(a)
        self.started()
        second, said = self.start(b), ""
        for line in second.stderr:  # ends at the latest when the second one gives up waiting
            said += line
            if "waiting for" in line:
                break
        Path(f"{self.log}.go").touch()
        runs = [first, second]
        for r in runs:
            said += r.communicate(timeout=60)[1]
        self.assertEqual([r.returncode for r in runs], [0, 0], said)
        self.assertEqual([x.split()[0] for x in self.log.read_text().splitlines()], ["start", "end", "start", "end"])
        self.assertTrue("waiting for `perfctl capture` in" in said)
        notes = [json.loads((p.perf / "runs/x.json").read_text())["machine"] for p in (a, b)]
        self.assertTrue(all(n["exclusive"] for n in notes))
        self.assertTrue(notes[1]["waited_s"] > 0)

    def test_a_wait_that_is_too_long_is_said_and_records_nothing(self):
        import perfctl as engine
        a, b = self.project(), self.project()
        first = self.start(a)
        self.started()
        argv = ["--perf-dir", str(b.perf), "capture", "--recipe", str(b.perf / "recipes/main.json"), "--out", str(b.perf / "runs/x.json")]
        with mock.patch.dict(os.environ, AIPERF_LOCK_DIR=self.env["AIPERF_LOCK_DIR"]), mock.patch.object(window, "LONGEST_WAIT_S", 2), \
                mock.patch.object(engine, "COMMAND", None), mock.patch("sys.stderr"), self.assertRaises(SystemExit) as end:
            engine.main(argv)
        said = str(end.exception)  # a text, so the command ends with exit code 1
        for part in ("not measured", f"`perfctl capture` in {a.dir.resolve().name} (process {first.pid}, since ", "is measuring on the same machine", "Waited 2 s",
                     "run the same command again"):
            self.assertIn(part, said)
        self.assertFalse((b.perf / "runs/x.json").exists())
        self.assertEqual(self.log.read_text().split(), ["start"])  # the second job never ran
        Path(f"{self.log}.go").touch()
        self.assertEqual((first.communicate(timeout=60), first.returncode)[1], 0)
        self.assertEqual(self.start(b).wait(60), 0)

    def test_a_measurement_without_a_lock_says_so_everywhere(self):
        from test_light import app
        from test_walkthrough import Session
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        s = Session(self, d.name)
        s.env["AIPERF_LOCK_DIR"] = "/proc/no-such-folder"
        s.write("app.py", app(0.12, 0.01))
        s.run('start "faster" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        s.write("app.py", app(0.0, 0.01))
        told = s.run('check "load less" --part load=0.1 --less none')
        self.assertEqual(told["verdict"], "kept")
        self.assertIn("another measurement may have run at the same time (no lock was possible", " ".join(told["not_measured_alone"]))
        self.assertIn("- Not measured alone: after run: another measurement may have run", (s.dir / ".perf/reports/report.md").read_text())

    def test_a_killed_job_leaves_no_lock(self):
        p = self.project()
        r = self.start(p)
        self.started()
        subprocess.run(["pkill", "-9", "-f", str(self.log)], check=False)  # this test's own job, by its log file
        r.communicate(timeout=60)
        self.assertNotEqual(r.returncode, 0)
        with mock.patch.dict(os.environ, AIPERF_LOCK_DIR=self.env["AIPERF_LOCK_DIR"]), window.alone(window.needs("cpu", None, {}), "next", 0) as note:
            self.assertTrue(note["exclusive"])

    def test_a_killed_run_leaves_no_lock(self):
        p = self.project()
        r = self.start(p)
        self.started()
        r.send_signal(signal.SIGKILL)
        r.communicate()
        subprocess.run(["pkill", "-f", str(self.log)], check=False)  # this test's own job, by its log file
        with mock.patch.dict(os.environ, AIPERF_LOCK_DIR=self.env["AIPERF_LOCK_DIR"]), window.alone(window.needs("cpu", None, {}), "next", 0) as note:
            self.assertTrue(note["exclusive"])


if __name__ == "__main__":
    unittest.main()

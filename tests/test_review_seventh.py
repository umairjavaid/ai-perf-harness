"""Faults a seventh independent review found in 131b728..83a7375 (at 83a7375). D-036 says what was done.

Each test fails on 83a7375 for the reason in its comment. The comment also says what the right behaviour is and why.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import PERFCTL, ROOT, hook

sys.path.insert(0, str(ROOT / "scripts"))
import export_adapter  # noqa: E402
import perfctl as engine  # noqa: E402
from aiperf import checks, copies, guard, light, snapshot, specialist, window  # noqa: E402
from aiperf.state import Mission, write_json  # noqa: E402


APP = "open('out.json', 'w').write('{\"x\": 1}')\n"


class Mini(unittest.TestCase):
    """A real light mission on a tiny one-file program, measured once; fast enough for many tests."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve() / "proj"
        self.dir.mkdir()
        self.env = {"AIPERF_MEMORY_DIR": str(self.dir.parent / "memory"), "AIPERF_LOCK_DIR": str(self.dir.parent / "locks"),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def p(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(PERFCTL), *args], cwd=self.dir, env=dict(os.environ, **self.env), capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, f"{args}: {r.stdout}{r.stderr}")
        else:
            self.assertNotEqual(r.returncode, 0, f"{args}: {r.stdout}")
        return r.stdout + r.stderr

    def begin(self, before=None, app=APP):
        (self.dir / "app.py").write_text(app)
        (self.dir / "lib.py").write_text("X = 1\n")
        if before:
            before()
        self.p("start", "faster", "--run", f"{sys.executable} app.py", "--output", "out.json", "--keep", "writes the answer",
               "--device", "cpu", "--memory-gb", "0.5")
        self.p("confirm-slo", "--by", "tester")
        self.p("measure")
        self.m = Mission(self.dir / ".perf")


class CopiesTest(Mini):
    def test_replacing_a_symlink_in_a_copy_does_not_write_through_the_project_link(self):
        # A project link to a file outside must never be written through: the copy's replacement of the link is the version,
        # and the user's outside file has to stay as it was. bring uses shutil.copy2 on the destination, which follows a symlink.
        outside = self.dir.parent / "outside.py"
        outside.write_text("ORIGINAL\n")
        self.begin(before=lambda: os.symlink(outside, self.dir / "link.py"))
        self.p("copies", "new", "whole program: replace the link with a file")
        top = copies.folder(self.m, "a")
        (top / "link.py").unlink()
        (top / "link.py").write_text("NEW FROM COPY\n")
        copies.bring(self.m, "a")
        self.assertEqual(outside.read_text(), "ORIGINAL\n")
        self.assertFalse((self.dir / "link.py").is_symlink())
        self.assertEqual((self.dir / "link.py").read_text(), "NEW FROM COPY\n")

    def test_a_mode_only_change_is_reported_as_a_change_of_the_copy(self):
        # A version is its files' contents and modes (snapshot.changed compares runnable mode). `copies changed` looks at hashes only,
        # so making a script executable in a copy is invisible: compare says nothing changed and check --from cannot bring it.
        self.begin()
        self.p("copies", "new", "whole program: make lib executable")
        os.chmod(copies.folder(self.m, "a") / "lib.py", 0o755)
        self.assertEqual(copies.changed(self.m, "a"), {"lib.py": "modified"})

    def test_a_symlink_whose_target_changed_is_reported_as_a_change_of_the_copy(self):
        # A copy's symlink target is part of the version: `_here` leaves every symlink out, so changing `use.py` to point at
        # another file is invisible. copies compare then times a program the project will not have after check --from.
        other = self.dir / "other.py"
        self.begin(before=lambda: (other.write_text("X = 1\n"), os.symlink("lib.py", self.dir / "use.py")))
        self.p("copies", "new", "whole program: use other")
        link = copies.folder(self.m, "a") / "use.py"
        link.unlink()
        link.symlink_to("other.py")
        self.assertEqual(copies.changed(self.m, "a"), {"use.py": "modified"})

    def test_a_rejected_check_from_a_copy_leaves_no_new_folder(self):
        # A rejected `check --from` says "nothing was changed", and puts the project back. A new folder the copy added must go too;
        # otherwise the project is not put back as it was.
        self.begin()
        self.p("copies", "new", "whole program: add a helper and make it slower")
        top = copies.folder(self.m, "a")
        (top / "fast").mkdir()
        (top / "fast" / "helper.py").write_text("Y = 2\n")
        (top / "app.py").write_text("import time\ntime.sleep(0.2)\n" + APP)
        out = self.p("check", "slower", "--from", "a", "--part", "whole program", "--less", "none",
                     "--does", "app.py: main writes out.json", "--untimed", "test")
        self.assertIn("not kept", out)
        self.assertFalse((self.dir / "fast").exists(), "the empty folder the copy added was left behind")

    def test_an_edit_is_refused_while_perfctl_time_times_the_project(self):
        # D-036: while a timing runs, the project's files may not change, because that changes what is timed.
        # `perfctl time` is not in ONE_AT_A_TIME and takes no .mission.lock, so the edit gate sees nothing running.
        self.begin()
        marker = self.dir.parent / "marker"
        script = self.dir.parent / "timer.py"
        script.write_text("import time\nfrom pathlib import Path\n"
                          f"Path({str(marker)!r}).write_text('x')\ntime.sleep(0.5)\n"
                          "Path('out.json').write_text('{\"x\": 1}')\nprint('lib=0.5')\n")
        proc = subprocess.Popen([sys.executable, str(PERFCTL), "time", "--", sys.executable, str(script)], cwd=self.dir,
                                env=dict(os.environ, **self.env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            end = time.time() + 3
            while not marker.exists() and proc.poll() is None and time.time() < end:
                time.sleep(0.02)
            self.assertTrue(marker.exists(), "perfctl time did not start its command")
            r = hook("pre_edit.py", {"cwd": str(self.dir), "tool_input": {"file_path": str(self.dir / "lib.py"), "content": "X = 2\n"}}, self.env)
            self.assertEqual(r.returncode, 2, f"editing the project while time runs must be refused: {r.stderr}")
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def test_a_build_waits_for_a_running_timing(self):
        # D-036: timing takes turns; a build running beside a timed run slows it on the same machine.
        # _build_copies calls plat.run directly, taking no window lock, so it builds while another command holds the machine for timing.
        self.begin()
        self.p("copies", "new", "whole program: change lib")
        (copies.folder(self.m, "a") / "lib.py").write_text("X = 3\n")
        marker, script = self.dir.parent / "built", self.dir.parent / "build.py"
        script.write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_text('x')\n")
        build = f"{sys.executable} {script}"
        proc = None
        try:
            with mock.patch.dict(os.environ, self.env), window.alone([("machine", True)], "a test timing", 0.1):
                proc = subprocess.Popen([sys.executable, str(PERFCTL), "copies", "compare", "--build", build], cwd=self.dir,
                                        env=dict(os.environ, **self.env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                end = time.time() + 1.0
                while not marker.exists() and proc.poll() is None and time.time() < end:
                    time.sleep(0.02)
                built_while_timing = marker.exists()
            self.assertFalse(built_while_timing, "a build ran while the machine was held for a timing")
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


class LocksTest(unittest.TestCase):
    def test_a_job_still_runs_when_prctl_is_not_available(self):
        # _libc returns a C library handle on Linux. Where prctl cannot be found, the parent-death signal is simply unavailable:
        # the job should still run (like the rest of the guard's optional Linux features), not fail in preexec_fn.
        class NoPrctl:
            def __getattr__(self, name):
                raise AttributeError(name)

        real = guard._libc

        def without_prctl():
            with mock.patch.object(guard.ctypes, "CDLL", return_value=NoPrctl()):
                return real()

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"AIPERF_GUARD_CGROUP": "off", "AIPERF_LOCK_DIR": str(Path(d) / "locks")}), \
                mock.patch.object(guard, "_CGROUP_OK", False), mock.patch.object(guard, "_libc", without_prctl):
            b = dict(guard.budget(None, 0.2), max_processes=10)
            try:
                r = guard.run([sys.executable, "-c", "print('ok')"], b, timeout=5)
            except Exception as e:  # noqa: BLE001
                self.fail(f"a job should run without prctl: {type(e).__name__}: {e}")
            finally:
                guard.Job.active.clear()
            self.assertEqual((r["returncode"], r["stdout"].strip()), (0, "ok"))


class TriersTest(Mini):
    def fixture(self, share=0.5):
        perf = self.dir / ".perf"
        perf.mkdir(parents=True, exist_ok=True)
        (perf / "baseline.json").write_text(json.dumps({"iteration": 0, "metric": "s", "direction": "lower", "unit": "s", "median": 1.0}))
        (perf / "timings.jsonl").write_text(json.dumps({"best": True, "version": 0, "shares": {"score": share}}) + "\n")
        return Mission(perf)

    def test_recomparing_a_copy_does_not_count_its_try_twice(self):
        # One copy that did not gain is one try at its part. Running copies compare again on the same copy must not add a second
        # attempt row: two attempts make next name a specialist after one failed idea.
        m = self.fixture()
        doc, res, gains = {"a": {"part": "score", "idea": "slower"}}, {"a": {"verdict": "not faster"}}, {"a": [0.8]}
        engine._note_copies(m, doc, res, gains, False)
        engine._note_copies(m, doc, res, gains, False)
        self.assertEqual(len(light.attempts(m)), 1)

    def test_a_slower_copy_does_not_raise_the_parts_share(self):
        # Compare timed the whole program, not the part. A copy that was 20% slower did not make the part a larger share of the
        # run; recording 50% before and 75% after is a number that was never measured (and can even pass 100%).
        m = self.fixture(0.5)
        engine._note_copies(m, {"a": {"part": "score", "idea": "slower"}}, {"a": {"verdict": "not faster"}}, {"a": [0.8]}, False)
        row = light.attempts(m)[0]["parts"][0]
        self.assertEqual((row["before"], row["after"], row["faster"]), (0.5, 0.5, False))


class AdapterTest(unittest.TestCase):
    def test_adapter_remove_leaves_the_users_file_exactly_as_it_was(self):
        # write() and remove() must round-trip the user's own text byte for byte; write strips trailing newlines and removes all
        # newlines differently (and on a file that was empty removes it altogether).
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            for i, own in enumerate((b"# Mine\nno newline", b"line one\r\nline two\r\n", b"")):
                with self.subTest(own=own):
                    p = base / f"c{i}"
                    p.mkdir()
                    (p / "AGENTS.md").write_bytes(own)
                    export_adapter.write("codex", p)
                    export_adapter.remove("codex", p)
                    self.assertTrue((p / "AGENTS.md").exists(), "an existing user file was deleted")
                    self.assertEqual((p / "AGENTS.md").read_bytes(), own)


class ChecksTest(unittest.TestCase):
    def test_a_new_package_json_without_test_settings_changes_nothing_about_the_checks(self):
        # _part("package.json", "") returns "" (not JSON), while a new package.json with only a name returns a JSON object
        # holding null for jest/mocha/vitest and {} for scripts; so adding a package.json with no tests is called a check change.
        self.assertEqual(checks.weakened({"package.json": "added"}, lambda f: ("", '{"name": "web"}')), [])


class ReviewTest(unittest.TestCase):
    def test_review_sees_a_precision_change_made_by_removing_a_line(self):
        # The numerics review is for a kept version that changed how numbers are worked out. Removing the line that disables
        # TF32 (or sets matmul precision) does that; review looks only at added lines and misses a removed one.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "proj"
            perf = root / ".perf"
            (perf / "snapshots" / "objects").mkdir(parents=True)
            (perf / "recipes").mkdir()
            (perf / "approvals").mkdir()
            write_json(perf / "mission.json", {"title": "faster", "mode": "light", "status": "active",
                                               "slo": {"outcome_metric": "wall_seconds", "direction": "lower", "unit": "s", "target": None},
                                               "guards": [], "thresholds": {}, "budget": {}, "constraints": {}})
            write_json(perf / "baseline.json", {"iteration": 0, "metric": "wall_seconds", "direction": "lower", "unit": "s", "median": 1.0,
                                                "set_at": "2026-01-01T00:00:00+00:00"})
            write_json(perf / "recipes" / "main.json", {"command": ["python3", "app.py"], "device": "cpu"})
            rows = {}
            for phase, text in (("before", "x = 1\nallow_tf32 = False\n"), ("after", "x = 1\n")):
                data = text.encode()
                sha = hashlib.sha256(data).hexdigest()
                (perf / "snapshots" / "objects" / sha).write_bytes(data)
                rows[phase] = {f: {"size": len(data), "mode": 0o644, "stamp": [0, 0, 0], "sha": sha} for f in ("app.py",)}
                write_json(perf / "snapshots" / f"001-{phase}.json", {"iteration": 1, "phase": phase, "at": "2026-01-01T00:00:01+00:00",
                                                                     "project": str(root.resolve()), "files": rows[phase]})
            (perf / "ledger.jsonl").write_text(json.dumps({"iteration": 1, "bottleneck": "matmul", "share": 0.5, "change": "make the matrix step faster",
                                                           "before": 1000.0, "after": 500.0, "gain_pct": 50.0, "verdict": "accept",
                                                           "at": "2026-01-01T00:01:00+00:00"}) + "\n")
            active = dict(Mission(perf).mission(), status="active")  # an unconfirmed mission counts as a draft, and then no review is named at all
            with mock.patch.dict(os.environ, {"AIPERF_FLAG_SECOND_REVIEW": "on"}), mock.patch.object(Mission, "mission", return_value=active):
                self.assertIsNotNone(specialist.review(Mission(perf)), "removing the TF32 guard changes precision and needs the numerics review")


if __name__ == "__main__":
    unittest.main()

"""What belongs to a version: the user's own edits, data files that nothing names, projects that grow too large, and stored results."""
import sys
import unittest

from helpers import ROOT
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))

APP = """import glob, json, time
time.sleep(json.load(open(glob.glob("conf/*.json")[0]))["wait"])
time.sleep({t})
open("out.txt", "w").write("answer 42 " * {size})
"""


class OwnershipTest(unittest.TestCase):
    def begin(self, t=0.3, size=1):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = s = Session(self, tmp.name)
        (s.dir / "conf").mkdir()
        (s.dir / "conf/prod.json").write_text('{"wait": 0.3}')
        (s.dir / "app.py").write_text(APP.format(t=t, size=size))
        for f in ("other.py", "README.md"):
            (s.dir / f).write_text("before\n")
        s.run('start "faster" --keep "waits" --run "python3 app.py" --output out.txt --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        return s

    def user_works(self):
        for f in ("other.py", "README.md", "mine.py"):
            (self.s.dir / f).write_text("the user's own work\n")  # no hook sees it: another editor

    def looks(self, *files):
        return {f: (self.s.dir / f).read_text() if (self.s.dir / f).exists() else None for f in files}

    def test_dropping_a_version_leaves_the_users_edits(self):
        s = self.begin()
        s.write("app.py", APP.format(t=0.6, size=1))
        self.user_works()
        res = s.run('check "slower" --part wait=0.3 --less none')
        self.assertEqual(res["verdict"], "not kept")
        self.assertEqual(set(self.looks("other.py", "README.md", "mine.py").values()), {"the user's own work\n"})
        self.assertIn("sleep(0.3)", (s.dir / "app.py").read_text())
        self.assertEqual(set(res["changed_by_someone_else"]["files"]) - {"README.md"}, {"other.py", "mine.py"})
        self.assertNotIn("other.py", s.run("next")["why"])
        s.run("use best")
        self.assertEqual(self.looks("other.py")["other.py"], "the user's own work\n")
        s.run("use best --all")
        self.assertEqual(self.looks("other.py", "mine.py"), {"other.py": "before\n", "mine.py": None})

    def test_what_a_script_of_claudes_changed_goes_with_the_version(self):
        s = self.begin()
        self.user_works()
        s.script(lambda: (s.dir / "conf/prod.json").write_text('{"wait": 0.6}'))
        s.write("app.py", APP.format(t=0.6, size=1))
        res = s.run('check "slower" --part wait=0.3 --less none')
        self.assertEqual(self.looks("other.py", "conf/prod.json"), {"other.py": "the user's own work\n", "conf/prod.json": '{"wait": 0.3}'})
        self.assertNotIn("conf/prod.json", res["changed_by_someone_else"]["files"])

    def test_without_a_record_of_writes_the_whole_version_goes(self):
        s = self.begin()
        (s.dir / "app.py").write_text(APP.format(t=0.6, size=1))
        (s.dir / "other.py").write_text("changed by a script\n")
        res = s.run('check "slower" --part wait=0.3 --less none')
        self.assertNotIn("changed_by_someone_else", res)
        self.assertEqual(self.looks("other.py")["other.py"], "before\n")

    def test_a_scratch_folder_is_no_part_of_a_version_and_blocks_nothing(self):
        s = self.begin()
        s.write("tries/app_timed.py", "import time\nt = time.perf_counter()\n" + (s.dir / "app.py").read_text())
        self.assertIn("no program file differs", s.run('check "nothing yet" --part wait=90% --less none', ok=False))
        s.write("app.py", (s.dir / "app.py").read_text().replace("time.sleep(", "time.sleep(0.1 * "))
        res = s.run('check "wait less" --part wait=90% --less none')  # and no doubt about the clock calls in the scratch copy
        self.assertEqual(res["verdict"], "kept", res)
        self.assertNotIn("tries/app_timed.py", s.read(".perf/snapshots/002-before.json")["files"])
        (s.dir / "tries/app_timed.py").unlink()  # it may go, and another may come
        s.write("tries/second.py", "print(1)\n")
        self.assertNotIn("not measured", s.run("close", ok=False).split("claimed")[0])
        s.run("use original")
        self.assertTrue((s.dir / "tries/second.py").exists())

    def test_a_new_folder_that_the_program_uses_is_part_of_the_version(self):
        s = self.begin()
        s.write("fast/__init__.py", "SLOWER = 0.1\n")
        s.write("app.py", "from fast import SLOWER\n" + (s.dir / "app.py").read_text().replace("time.sleep(", "time.sleep(SLOWER * "))
        self.assertEqual(s.run('check "wait less" --part wait=90% --less none')["verdict"], "kept")
        self.assertIn("fast/__init__.py", s.read(".perf/snapshots/002-before.json")["files"])
        s.run("use original")
        self.assertFalse((s.dir / "fast/__init__.py").exists())
        s.run("use best")
        self.assertTrue((s.dir / "fast/__init__.py").exists())
        (s.dir / "other.py").write_text("changed\n")
        self.assertIn("other.py", s.run("close", ok=False))  # the refusal names the file

    def test_a_data_file_that_nothing_names_can_be_the_change(self):
        s = self.begin()
        s.write("conf/prod.json", '{"wait": 0.02}')
        err = s.run('check "shorter wait" --part wait=0.3 --less none', ok=False)
        self.assertIn("conf/prod.json", err)
        self.assertIn("--data", err)
        res = s.run('check "shorter wait" --part wait=0.3 --less none --data conf/prod.json')
        self.assertEqual(res["verdict"], "kept")
        self.assertIn("conf/prod.json", s.read(".perf/verdicts/001.json")["files"])

    def test_a_project_that_grew_too_large_says_what_to_exclude(self):
        s = self.begin()
        (s.dir / "cache").mkdir()
        for i in range(20100):
            (s.dir / f"cache/{i}").touch()
        s.write("app.py", APP.format(t=0.02, size=1))
        err = s.run('check "x" --part wait=0.3 --less none', ok=False)
        self.assertNotIn("Traceback", err)
        self.assertIn("cache/", err)
        r = s._hook("stop_gate")
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("cache/", r.stderr)

    def test_identical_results_are_stored_once(self):
        s = self.begin(size=10_000)
        s.write("app.py", APP.format(t=0.25, size=10_000))
        s.run('check "a little" --part wait=0.3 --less none')
        kept = [p for p in (s.dir / ".perf/outputs").iterdir() if p.suffix == ".txt" and p.stat().st_size > 1000]
        self.assertEqual(len(kept), 1, kept)


if __name__ == "__main__":
    unittest.main()

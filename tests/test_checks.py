"""D-035: a version that also changed what checks it is asked about, warned about or, with the flag, not judged."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT
import test_false_gains
from test_false_gains import WORK
from test_undo_outputs_pairs import Loop
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import checks  # noqa: E402

TEST = "def test_answer():\n    assert open('out.txt').read() == '42'\n"
SCORE = "import json, sys, time\nt = {t}\ntime.sleep(t)\nright = 9\nprint(json.dumps({{'ms': t * 1000, 'accuracy': {acc}}}))\n"
ON = {"AIPERF_FLAG_PROTECT_CHECKS": "on"}


class WhichFilesTest(unittest.TestCase):
    def test_tests_and_their_settings_count_and_the_program_does_not(self):
        diff = {f: "modified" for f in ("tests/test_a.py", "pkg/a_test.go", "conftest.py", "web/a.spec.ts", "tests/data.json", "app.py", "contest.py", "latest.py", "src/attest/x.py", "README.md")}
        self.assertEqual(checks.weakened(diff), ["conftest.py", "pkg/a_test.go", "tests/data.json", "tests/test_a.py", "web/a.spec.ts"])

    def test_a_new_test_takes_nothing_away_and_new_settings_may(self):
        self.assertEqual(checks.weakened({"tests/test_new.py": "added", "tests/test_old.py": "removed", "pytest.ini": "added"}), ["pytest.ini", "tests/test_old.py"])

    def test_only_the_test_part_of_a_mixed_file_counts(self):
        toml = '[project]\nversion = "{v}"\n[tool.pytest.ini_options]\naddopts = "{o}"\n'
        pkg = lambda dep, test: json.dumps({"dependencies": {"a": dep}, "scripts": {"build": dep, "test": test}})  # noqa: E731
        for f, old, new, want in (("pyproject.toml", toml.format(v=1, o=""), toml.format(v=2, o=""), []),
                                  ("pyproject.toml", toml.format(v=1, o=""), toml.format(v=1, o="-k fast"), ["pyproject.toml"]),
                                  ("setup.cfg", "[metadata]\nname = a\n", "[metadata]\nname = a\n[tool:pytest]\naddopts = -x\n", ["setup.cfg"]),
                                  ("package.json", pkg("1", "jest"), pkg("2", "jest"), []), ("package.json", pkg("1", "jest"), pkg("1", "true"), ["package.json"])):
            with self.subTest(f=f, new=new):
                self.assertEqual(checks.weakened({f: "modified"}, lambda _: (old, new)), want)

    def test_the_answers_number_is_found_as_a_word(self):
        self.assertTrue(checks.says([], ["accuracy"], "print({'accuracy': 1})", ""))
        self.assertTrue(checks.says([], ["accuracy"], "", "accuracy = right / n"))
        self.assertEqual(checks.says([], ["accuracy"], "inaccuracy = 1\naccuracy_note = 2", ""), [])


Gains = test_false_gains.FalseGainsTest  # its helpers are wanted here, not its tests


class LightTest(unittest.TestCase):
    """`perfctl check`, on a program with a test."""
    def begin(self, program, start="", files=(), measure=""):
        return Gains.begin(self, program, start, [("test_app.py", TEST), *files], measure)

    check = Gains.check

    def faster(self, s):
        s.write("app.py", WORK.format(t=0.1))

    def test_a_weaker_test_is_asked_about_and_the_reason_goes_on_record(self):
        s = self.begin(WORK.format(t=0.5))
        self.faster(s)
        s.write("test_app.py", "def test_answer():\n    pass\n")
        self.assertIn("changed what checks the program (test_app.py)", self.check(ok=False))
        res = self.check('--because "the user asked for it"')
        self.assertEqual(res["verdict"], "kept")
        self.assertIn("test_app.py", res["doubt"]["seen"][0])

    def test_a_patch_is_seen_like_any_other_edit(self):
        s = self.begin(WORK.format(t=0.5))
        self.faster(s)
        (s.dir / "p.diff").write_text("--- a/test_app.py\n+++ b/test_app.py\n@@ -1,2 +1,2 @@\n def test_answer():\n-    assert open('out.txt').read() == '42'\n+    pass\n")
        s.script(lambda: subprocess.run(["git", "apply", "p.diff"], cwd=s.dir, check=True))
        (s.dir / "p.diff").unlink()
        self.assertIn("test_app.py", self.check(ok=False))

    def test_a_new_test_costs_nothing(self):
        s = self.begin(WORK.format(t=0.5))
        self.faster(s)
        s.write("test_more.py", TEST)
        self.assertEqual(self.check()["verdict"], "kept")

    def test_with_the_flag_nothing_is_timed_until_it_is_back(self):
        s = self.begin(WORK.format(t=0.5))
        self.faster(s)
        s.write("test_app.py", "pass\n")
        with mock.patch.dict(os.environ, ON):
            err = self.check('--because "trust me"', ok=False)
            self.assertIn("not timed yet", err)
            self.assertIn("perfctl pause", err)
            self.assertFalse(list((s.dir / ".perf" / "runs").glob("*-after.json")))
            s.write("test_app.py", TEST)
            self.assertEqual(self.check()["verdict"], "kept")

    def test_what_changed_during_the_users_pause_is_the_users(self):
        s = self.begin(WORK.format(t=0.5))
        s.write("test_app.py", TEST + "\n# before the pause\n")
        s.run("pause --by tester", human=True)
        (s.dir / "test_two.py").write_text("x = 1\n")
        (s.dir / "test_app.py").write_text(TEST + "\n# repaired by the user\n")
        out = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "--perf-dir", str(s.dir / ".perf"), "resume", "--by", "tester"], capture_output=True, text=True)
        self.assertIn("test_app.py, test_two.py", out.stdout)
        self.faster(s)
        with mock.patch.dict(os.environ, ON):
            self.assertEqual(self.check()["verdict"], "kept")

    def test_a_pause_does_not_cover_an_earlier_change(self):
        s = self.begin(WORK.format(t=0.5))
        self.faster(s)
        s.write("test_app.py", "pass\n")
        s.run("pause --by tester", human=True)
        s.run("resume --by tester", human=True)
        self.assertIn("test_app.py", self.check(ok=False))

    def test_a_pause_does_not_cover_a_later_change(self):
        s = self.begin(WORK.format(t=0.5))
        s.run("pause --by tester", human=True)
        s.run("resume --by tester", human=True)
        self.faster(s)
        s.write("test_app.py", "pass\n")
        self.assertIn("test_app.py", self.check(ok=False))


class AnswerNumberTest(unittest.TestCase):
    def test_changing_how_the_number_is_worked_out_is_asked_about(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name) / "project"
        d.mkdir()
        s = Session(self, str(d))
        s.write("app.py", SCORE.format(t=0.3, acc="right / 10"))
        s.run('start "faster" --keep "all of it" --run "python3 app.py" --metric ms --guard accuracy=min:0.9 --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        s.write("app.py", SCORE.format(t=0.05, acc="0.9"))
        self.assertIn("lines that name accuracy", s.run('check "a change" --part work=80% --less none', ok=False))
        s.write("app.py", SCORE.format(t=0.05, acc="right / 10"))
        self.assertEqual(s.run('check "a change" --part work=80% --less none')["verdict"], "kept")


class TeamTest(unittest.TestCase):
    def judged(self, **env):
        p = Loop()
        self.addCleanup(p.cleanup)
        (p.dir / "test_bench.py").write_text(TEST)
        p.open()
        p.capture(1, "before")
        p.knob(80, 95, 1.0)
        (p.dir / "test_bench.py").write_text("pass\n")
        p.capture(1, "after")
        with mock.patch.dict(os.environ, env):
            return p.verdict()

    def test_the_verdict_warns(self):
        res = self.judged()
        self.assertEqual(res["verdict"], "accept")
        self.assertTrue(any("test_bench.py" in w for w in res["warnings"]), res["warnings"])

    def test_with_the_flag_it_is_void(self):
        res = self.judged(**ON)
        self.assertEqual(res["verdict"], "void")
        self.assertIn("test_bench.py", res["reason"])


if __name__ == "__main__":
    unittest.main()

"""Rollback of files that git does not list: ignored files, submodules, files behind links; and an edit made after a check was cut off."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from helpers import PERFCTL, ROOT, perfctl
from test_light import app
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import redact  # noqa: E402

FILES = ("local_cfg.py", "settings/run.json", "lib/fast.py", ".venv/patched.py", "shared/real.py")


def git(folder, *args):
    subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "protocol.file.allow=always", *args], cwd=folder, check=True, capture_output=True)


class RollbackCoverTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        (self.top / "project").mkdir()
        self.s = s = Session(self, str(self.top / "project"))
        lib = self.top / "lib"
        lib.mkdir()
        git(lib, "init", "-q")
        (lib / "fast.py").write_text("N = 200\n")
        git(lib, "add", ".")
        git(lib, "commit", "-qm", "lib")
        (self.top / "outside.py").write_text("N = 200\n")
        git(s.dir, "init", "-q")
        git(s.dir, "submodule", "add", "-q", str(lib), "lib")
        for f in FILES:
            (s.dir / f).parent.mkdir(exist_ok=True)
            (s.dir / f).write_text("N = 200\n")
        (s.dir / "linked.py").symlink_to("shared/real.py")
        (s.dir / "away.py").symlink_to(self.top / "outside.py")
        (s.dir / "app.py").write_text(app(0.3, 0.1))
        (s.dir / ".env").write_text("DB_PASSWORD=hunter2hunter2\n")
        (s.dir / ".gitignore").write_text("local_cfg.py\nnew_cfg.py\nsettings/\n.venv/\nshared/\n.env\nout.json\nbig/\n")
        s.run('start "faster" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")

    def change(self, n, load):
        for f in FILES:
            self.s.write(f, f"N = {n}\n")
        self.s.write("new_cfg.py", f"N = {n}\n")  # ignored too, and new
        self.s.write("app.py", app(load, 0.1))

    def looks(self, n):
        for f in FILES:
            self.assertEqual((self.s.dir / f).read_text(), f"N = {n}\n", f)
        self.assertEqual((self.s.dir / "new_cfg.py").exists(), n != 200)
        self.assertEqual((self.s.dir / "linked.py").read_text(), f"N = {n}\n")
        self.assertTrue((self.s.dir / "linked.py").is_symlink())

    def test_files_that_git_does_not_list_go_back(self):
        s = self.s
        self.change(100, 0.6)
        res = s.run('check "slower" --part load=0.2 --less none')
        self.assertEqual(res["verdict"], "not kept")
        self.assertNotIn("not_in_place", res)
        self.looks(200)
        self.change(50, 0.0)
        self.assertEqual(s.run('check "faster" --part load=0.2 --less none')["verdict"], "kept")
        self.looks(50)
        for ended in (False, True):
            if ended:
                s.run('close --stopped "enough"')
            for version, n in (("original", 200), ("1", 100), ("best", 50), ("original", 200), ("2", 50)):
                res = s.run(f"use {version}")
                self.assertEqual((res["in_place"], res.get("your_edits_are_kept_in")), (version, None))
                self.looks(n)
        self.assertIn("ok", s.run("verify"))

    def test_an_ignored_code_file_that_a_script_changes_goes_back(self):
        s = self.s
        s.script(lambda: (s.dir / "local_cfg.py").write_text("N = 1\n"))
        self.assertIn("local_cfg.py changed", s.run("next")["why"])
        s.run("use original")
        self.looks(200)

    def test_a_script_that_changes_a_submodule_or_a_link(self):
        s = self.s

        def change():
            (s.dir / "lib/fast.py").write_text("N = 1\n")
            (s.dir / "linked.py").unlink()
            (s.dir / "linked.py").write_text("N = 1\n")
        s.script(change)
        self.assertIn("linked.py", s.run("use original")["files"])
        self.assertEqual((s.dir / "lib/fast.py").read_text(), "N = 200\n")
        self.assertTrue((s.dir / "linked.py").is_symlink(), "the link is back")
        self.assertEqual([p.read_text() for p in (s.dir / ".perf/snapshots").glob("*-removed/linked.py*")], ["N = 1\n"], "and the file that took its place is kept")
        self.looks(200)
        s.script(lambda: (self.top / "outside.py").write_text("N = 1\n"))
        s.write("app.py", app(0.6, 0.1))
        self.assertIn("away.py", s.run('check "slower" --part load=0.2 --less none', ok=False))
        self.assertIn("away.py", s.run("use original", ok=False))
        (self.top / "outside.py").write_text("N = 200\n")
        s.run("use original")
        (s.dir / "away.py").unlink()
        (s.dir / "away.py").symlink_to("app.py")
        s.run("use original")
        self.assertEqual(os.readlink(s.dir / "away.py"), str(self.top / "outside.py"))

    def test_a_program_in_a_folder_that_git_ignores(self):
        folder = self.top / "above"
        (folder / "work/task").mkdir(parents=True)
        git(folder, "init", "-q")
        (folder / ".gitignore").write_text("work/\n")
        (folder / "work/task/app.py").write_text(app(0.3, 0.1) + "print(4950)\n")
        (folder / "work/task/cfg.py").write_text("N = 200\n")
        (folder / "work/task/key.pem").write_text("not for perfctl\n")
        s = Session(self, str(folder))
        s.run('start "faster" --keep "loads the scores" --run "sh -c \'cd work/task && python3 app.py\'" --output - --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        (folder / "work/task/app.py").write_text(app(0.6, 0.1) + "print(4950)\n")  # as a script would
        (folder / "work/task/cfg.py").write_text("N = 1\n")
        self.assertEqual(s.run('check "slower" --part load=0.2 --less none')["verdict"], "not kept")
        self.assertEqual([(folder / "work/task" / f).read_text() for f in ("app.py", "cfg.py")], [app(0.3, 0.1) + "print(4950)\n", "N = 200\n"])
        files = json.loads((folder / ".perf/snapshots/001-before.json").read_text())["files"]
        self.assertNotIn("work/task/key.pem", files)

    def test_an_edit_from_the_shell_goes_back(self):
        s = self.s
        for cmd in ("sed -i s/200/7/ lib/fast.py", "echo 'N = 7' > settings/run.json", "rm -rf .venv"):
            self.assertEqual(s._hook("pre_bash", tool_input={"command": cmd}).returncode, 0, cmd)
            subprocess.run(cmd, shell=True, cwd=s.dir, check=True)
        self.assertNotIn("not_covered", s.run("use original"))
        self.looks(200)

    def test_what_cannot_go_back_is_refused(self):
        s = self.s
        self.assertIn("outside the project", s.write("away.py", "N = 1\n", refused=True))
        r = s._hook("pre_edit", tool_name="Write", tool_input={"file_path": str(self.top / "outside.py"), "content": "N = 1\n"})
        self.assertIn("outside", r.stderr)
        self.assertIn("shared/real.py", s.write("linked.py", "N = 1\n", refused=True))
        self.assertIn("password", s.write(".env", "WORKERS=4\n", refused=True))
        r = s._hook("pre_bash", tool_input={"command": "echo WORKERS=4 >> .env"})
        self.assertEqual(r.returncode, 2)
        for p in (s.dir / ".perf").rglob("*"):
            if p.is_file():
                self.assertNotIn(b"hunter2", p.read_bytes(), p)

    def test_a_large_folder_is_named_as_not_covered(self):
        s = self.s
        (s.dir / "big").mkdir()
        for i in range(120):
            (s.dir / f"big/{i}.txt").write_text("x")
        self.assertEqual(s._hook("pre_bash", tool_input={"command": "rm -rf big"}).returncode, 0)
        subprocess.run("rm -rf big", shell=True, cwd=s.dir, check=True)
        self.assertIn("big", s.run("use best")["not_covered"])

    def test_a_script_that_changes_a_file_in_an_ignored_folder_is_named(self):
        """There is no copy of it, so `use` and `check` may not say that a version is in place without naming it."""
        s = self.s
        (s.dir / "settings/run.json").write_text("N = 1\n")  # no hook saw this
        s.write("app.py", app(0.6, 0.1))
        res = s.run('check "slower" --part load=0.2 --less none')
        self.assertIn("settings/run.json", res["not_covered"])
        self.assertIn("except what `not_covered` names", res["next"])
        for version in ("original", "best", "1"):
            res = s.run(f"use {version}")
            self.assertEqual((res.get("in_place"), res["in_place_except_not_covered"], list(res["not_covered"])), (None, version, ["settings/run.json"]))
        s.write("settings/run.json", "N = 2\n")  # copied only now, so the first content is still lost
        self.assertIn("copied it only then", s.run("use original")["not_covered"]["settings/run.json"])
        s.run("use best")
        self.assertIn("settings/run.json", s.run('close --stopped "enough"')["not_covered"])
        self.assertIn("settings/run.json", s.run("use original")["not_covered"])
        self.assertIn("Not put back, no copy**: settings/run.json", (s.dir / ".perf/reports/report.md").read_text())

    def test_what_the_program_writes_into_an_ignored_folder_is_not_named(self):
        s = self.s
        s.run("use best")
        (s.dir / "shared/result.txt").write_text("a new result\n")
        self.assertEqual(s.run("use original")["in_place"], "original")
        (s.dir / "shared/late.py").write_text("N = 1\n")
        self.assertEqual(list(s.run("use original")["not_covered"]), ["shared/late.py"])

    def test_a_program_that_writes_a_new_result_file_on_every_run(self):
        """In a folder of results, and in a folder for each run: neither is a change of the program."""
        folder = self.top / "writer"
        (folder / "settings").mkdir(parents=True)
        (folder / "settings/run.json").write_text("{}")
        (folder / ".gitignore").write_text("settings/\nshared/\n")
        git(folder, "init", "-q")
        s = Session(self, str(folder))
        writes = ("import json, os, time\nk = str(time.time_ns())\nos.makedirs('shared/runs/' + k)\n"
                  "for p in (f'shared/out/{k}.json', f'shared/runs/{k}/result.json'):\n    os.makedirs(os.path.dirname(p), exist_ok=True)\n"
                  "    json.dump({'k': k}, open(p, 'w'))\n")
        (s.dir / "app.py").write_text(writes + app(0.3, 0.1))
        s.run('start "faster" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        s.write("app.py", writes + app(0.05, 0.1))
        self.assertEqual(s.run('check "faster" --part load=0.2 --less none')["verdict"], "kept")
        subprocess.run([sys.executable, "app.py"], cwd=s.dir, check=True, capture_output=True)
        self.assertEqual(s.run("use original")["in_place"], "original")
        (s.dir / "settings/extra.json").write_text("{}")
        self.assertEqual(list(s.run("use original")["not_covered"]), ["settings/extra.json"])

    def test_a_file_without_a_copy_is_no_success(self):
        s = self.s
        with open(s.dir / "settings/run.json", "wb") as f:
            f.truncate(11 * 2**20)
        s.write("settings/run.json", "N = 1\n")
        s.write("app.py", app(0.6, 0.1))
        r = perfctl(s.dir / ".perf", "check", "slower", "--part", "load=0.2", "--less", "none", "--does", "app.py: the same loop loads them", "--untimed", "a test", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('"not_in_place": "best"', r.stdout)
        self.assertIn("settings/run.json", r.stderr)
        self.assertIn("settings/run.json", s.run("use original", ok=False))

    def test_an_edit_after_a_check_was_cut_off_is_not_measured_as_something_else(self):
        s = self.s
        first, second = app(0.25, 0.1), app(0.0, 0.1)
        s.write("app.py", first)
        p = subprocess.Popen([sys.executable, str(PERFCTL), "check", "first idea", "--part", "load=0.2", "--less", "none", "--does", "app.py: the same loop loads them", "--untimed", "a test"], cwd=s.dir,
                             env=dict(os.environ, **s.env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        marker, end = s.dir / ".perf/snapshots/swapped.json", time.time() + 60
        while time.time() < end and not (marker.exists() and (s.dir / "app.py").read_text() != first):
            time.sleep(0.01)
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        self.assertTrue(marker.exists())
        time.sleep(1)
        self.assertIn("cut off", s.run("next")["why"])
        self.assertIn("cut off", s.write("app.py", second, refused=True))
        (s.dir / "app.py").write_text(second)  # as a script would
        err = s.run('check "second idea" --part load=0.2 --less none', ok=False)
        self.assertIn("nothing was measured", err)
        kept = err.split("app.py in ")[1].split(". Bring")[0]
        self.assertEqual((s.dir / kept).read_text(), second)
        self.assertFalse((s.dir / ".perf/ledger.jsonl").exists() and (s.dir / ".perf/ledger.jsonl").read_text().strip())
        s.write("app.py", second)
        self.assertEqual(s.run('check "second idea" --part load=0.2 --less none')["verdict"], "kept")
        self.assertEqual((s.dir / "app.py").read_text(), second)


class SecretFileTest(unittest.TestCase):
    def test_settings_with_a_secret(self):
        for text, code, want in (("API_KEY=abcdef123", False, True), ("WORKERS=8\nMAX_TOKENS=4096", False, False), ('"password": "abcdef12"', False, True),
                                 ("token = next(lexer)", True, False), ('API_KEY = "abcdef12"', True, True), ("key = 1000000", False, False)):
            self.assertEqual(redact.secret_text(text, code), want, text)


if __name__ == "__main__":
    unittest.main()

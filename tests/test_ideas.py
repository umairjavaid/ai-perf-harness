"""`perfctl copies`: several ideas at once, each in its own copy of the best version, timed in turn and checked one by one (D-036)."""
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
from aiperf import copies, light  # noqa: E402
from aiperf.state import Mission, read_json, read_jsonl  # noqa: E402

def perfctl(*args, cwd, env):
    return subprocess.run([sys.executable, str(PERFCTL), *args], cwd=cwd, env=dict(os.environ, **env), capture_output=True, text=True)


STAGE = "import time\n\n\ndef {name}(x):\n    time.sleep({wait})\n    return x + {add}\n"
APP = "import json\nfrom load import load\nfrom score import score\n\nwith open('out.json', 'w') as f:\n    json.dump({'total': score(load(1))}, f)\n"
TIMES = "import time\nfor k, v in (('load', .25), ('score', .35)):\n    time.sleep(v)\n    print(f'{k}={v}')\nopen('out.json', 'w').write('ANSWER')\n"


def stage(name, wait, add=1):
    return STAGE.format(name=name, wait=wait, add=add)


class Case(unittest.TestCase):
    command = f"{sys.executable} app.py"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve() / "proj"
        self.dir.mkdir()
        self.env = {"AIPERF_MEMORY_DIR": str(self.dir.parent / "memory"), "AIPERF_LOCK_DIR": str(self.dir.parent / "locks"), "PYTHONDONTWRITEBYTECODE": "1"}
        self.files()
        self.p("start", "make it faster", "--run", self.command, "--output", "out.json", "--keep", "add twice")
        self.p("confirm-slo", "--by", "umair")
        self.p("measure")
        (self.dir.parent / "times.py").write_text(TIMES.replace("ANSWER", (self.dir / "out.json").read_text()))
        self.p("time", "--", sys.executable, str(self.dir.parent / "times.py"))
        self.m = Mission(self.dir / ".perf")

    def files(self):
        (self.dir / "app.py").write_text(APP)
        (self.dir / "load.py").write_text(stage("load", .25))
        (self.dir / "score.py").write_text(stage("score", .35))

    def p(self, *args, ok=True):
        r = perfctl(*args, cwd=self.dir, env=self.env)
        if ok:
            self.assertEqual(r.returncode, 0, f"{args}: {r.stdout}{r.stderr}")
        else:
            self.assertNotEqual(r.returncode, 0, f"{args}: {r.stdout}")
        return r.stdout + r.stderr if not ok else r.stdout

    def new(self, *ideas):
        return json.loads(self.p("copies", "new", *ideas))

    def write(self, name, file, text):
        (copies.folder(self.m, name) / file).write_text(text)

    def check(self, name, ok=True):
        return self.p("check", f"idea {name}", "--from", name, "--less", "none", "--does", "score.py: score adds, load.py: load adds", ok=ok)


class IdeasTest(Case):
    def test_several_ideas_are_written_together_and_kept_one_by_one(self):
        said = self.new("score: a shorter wait", "load: no wait", "score: wrong", "score: slower")
        self.assertEqual(sorted(said["briefs"]), list("abcd"))
        self.assertIn(said["copies"]["a"], said["briefs"]["a"])
        self.assertIn("add twice", said["briefs"]["a"])
        self.write("a", "score.py", stage("score", .05))
        self.write("b", "load.py", stage("load", .02))
        self.write("c", "score.py", stage("score", 0, add=2))
        self.write("d", "score.py", stage("score", .6))
        self.assertEqual((self.dir / "score.py").read_text(), stage("score", .35))
        res = json.loads(self.p("copies", "compare"))
        self.assertEqual({k: r["verdict"] for k, r in res["copies"].items()}, {"a": "faster", "b": "faster", "c": "wrong answer", "d": "not faster"})
        self.assertEqual((res["copies"]["d"]["rounds"], res["copies"]["a"]["rounds"]), (1, copies.ROUNDS))
        self.assertIn("--from a", res["next"])
        self.assertIn("--from a", light.advise(self.m)["why"])
        self.assertEqual([r["attempt"] for r in light.attempts(self.m)], ["slower"], "one that did not gain counts as a try, a wrong answer does not")
        self.assertEqual(self.m.ledger(), [], "comparing decides nothing")
        self.assertEqual((self.dir / "score.py").read_text(), stage("score", .35), "the project was not touched")
        self.assertFalse(copies.folder(self.m, copies.CONTROL).exists())

        self.assertIn('"kept"', self.check("a"))
        self.assertEqual(sorted(copies.load(self.m)), list("bcd"))
        self.assertIn("--from b", light.advise(self.m)["why"])
        self.assertIn('"kept"', self.check("b"))
        led = self.m.ledger()
        self.assertEqual([(r["verdict"], r["bottleneck"]) for r in led], [("accept", "score"), ("accept", "load")])
        self.assertEqual((self.dir / "score.py").read_text(), stage("score", .05))
        self.assertEqual((self.dir / "load.py").read_text(), stage("load", .02))
        self.p("close", "--stopped", "enough")
        self.assertFalse((self.dir / ".perf" / "copies").exists())

    def test_two_changes_of_one_file_are_merged_and_a_clash_is_refused(self):
        self.new("score: one", "score: two", "score: three")
        top, end = stage("score", .1), stage("score", .35) + "\n\n# a note\n"
        self.write("a", "score.py", top)
        self.write("b", "score.py", end)
        self.write("c", "score.py", stage("score", .2))
        self.check("a")
        self.assertEqual(copies.update(self.m, "b"), [])
        self.assertEqual((copies.folder(self.m, "b") / "score.py").read_text(), top + "\n\n# a note\n")
        self.assertIn("nothing was changed", self.check("c", ok=False))
        self.assertEqual((self.dir / "score.py").read_text(), top)
        self.assertIn("same lines", json.loads(self.run_compare("c"))["copies"]["c"]["why"])

    def run_compare(self, *names):
        r = perfctl("copies", "compare", *names, cwd=self.dir, env=self.env)
        return r.stdout

    def test_other_edits_in_the_project_are_not_mixed_in(self):
        self.new("score: one")
        self.write("a", "score.py", stage("score", .05))
        (self.dir / "load.py").write_text(stage("load", .1))
        self.assertIn("not from this copy", self.check("a", ok=False))
        self.assertEqual((self.dir / "score.py").read_text(), stage("score", .35))

    def test_a_new_and_a_removed_file_come_along(self):
        self.new("score: one")
        self.write("a", "fast.py", stage("score", .05))
        self.write("a", "app.py", APP.replace("from score", "from fast"))
        (copies.folder(self.m, "a") / "score.py").unlink()
        self.assertEqual(copies.changed(self.m, "a"), {"app.py": "modified", "fast.py": "added", "score.py": "removed"})
        self.p("check", "one", "--from", "a", "--less", "none", "--does", "fast.py: score adds, load.py: load adds")
        self.assertTrue((self.dir / "fast.py").is_file())
        self.assertFalse((self.dir / "score.py").exists())
        self.p("use", "original")
        self.assertTrue((self.dir / "score.py").is_file())

    def test_an_error_before_the_judging_can_be_repeated(self):
        self.new("score: one")
        self.write("a", "score.py", stage("score", .05))
        self.assertIn("--does", self.p("check", "one", "--from", "a", "--less", "none", ok=False))
        self.assertIn('"kept"', self.check("a"))

    def test_the_program_that_runs_elsewhere_is_named(self):
        """Every copy as fast as the unchanged one: the command may run the project's own files."""
        self.assertTrue(copies.all_alike({"a": [1.0, 1.01], "b": [.99, 1.0]}))
        self.assertFalse(copies.all_alike({"a": [1.0], "b": [1.3]}))
        for path, why in ((f"{sys.executable} {self.dir}/app.py", "own place"),):
            recipe = self.dir / ".perf" / "recipes" / "main.json"
            doc = read_json(recipe)
            with mock.patch.object(copies, "read_json", return_value=dict(doc, command=path.split())):
                with self.assertRaisesRegex(ValueError, why):
                    copies.recipe_for(self.m, "best")

    def test_a_project_folder_in_a_variable_becomes_the_copys(self):
        self.new("score: one")
        env = {"PYTHONPATH": f"{self.dir}{os.pathsep}/usr/lib/x", "PATH": f"{self.dir}/.venv/bin", "HOME": "/root"}
        self.assertEqual(copies.surroundings(self.m, "a", env), {"PYTHONPATH": f"{copies.folder(self.m, 'a')}{os.pathsep}/usr/lib/x"})

    def test_names_and_limits(self):
        self.assertIn("write each idea as", self.p("copies", "new", "faster", ok=False))
        self.assertIn("nothing", self.p("copies", "new", "nothing: x", ok=False))
        self.new("score: 1", "score: 2", "score: 3")
        self.assertIn("are the most", self.p("copies", "new", "score: 4", "score: 5", ok=False))
        self.assertIn("nothing was changed", self.run_compare())
        self.p("copies", "drop", "a")
        self.assertEqual(sorted(json.loads(self.p("copies", "list"))), ["b", "c"])
        self.p("copies", "drop")
        self.assertIn("no copy stands", self.p("copies", "compare", ok=False))

    def test_the_hint_is_behind_a_flag(self):
        self.assertNotIn("copies new", light.advise(self.m)["why"])
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_SIDE_BY_SIDE": "on"}):
            self.assertIn("copies new", light.advise(self.m)["why"])


class LinksAndLargeFilesTest(Case):
    """What a copy does with links, permissions and large files, and that the project is whole again when the version is not kept."""

    def files(self):
        super().files()
        self.out = self.dir.parent / "outside.txt"
        self.out.write_text("the user's\n")
        (self.dir / "note.txt").symlink_to(self.out)
        (self.dir / "impl.py").write_text("A = 1\n")
        (self.dir / "impl2.py").write_text("A = 2\n")
        (self.dir / "use.py").symlink_to("impl.py")
        self.big = self.dir / "big.bin"
        self.big.write_bytes(b"a" * (11 * 2**20))
        with open(self.dir / "app.py", "a") as f:
            f.write("import use, os\nassert os.path.getsize('big.bin') and open('note.txt').read()\n")

    def state(self):
        return {p.relative_to(self.dir).as_posix(): copies._mark(p) for p in self.dir.rglob("*")
                if not {".perf", "__pycache__"} & set(p.relative_to(self.dir).parts) and (p.is_symlink() or p.is_file() or p.is_dir()) and p.name != "out.json"}

    def test_a_version_that_is_not_kept_leaves_everything_as_it_was(self):
        was = self.state()
        self.new("score: slower")
        top = copies.folder(self.m, "a")
        self.assertEqual(copies.changed(self.m, "a"), {})
        self.assertFalse((top / "big.bin").is_symlink())
        (top / "use.py").unlink()
        (top / "use.py").symlink_to(top / "impl2.py")  # a full path into the copy leads into the project there
        (top / "note.txt").unlink()
        (top / "note.txt").write_text("a file now\n")
        (top / "impl.py").chmod(0o755)
        (top / "deep" / "er").mkdir(parents=True)
        (top / "deep" / "er" / "table.json").write_text("{}")
        self.write("a", "score.py", stage("score", .6))
        self.assertEqual(copies.changed(self.m, "a"), {"deep/er/table.json": "added", "impl.py": "modified", "note.txt": "modified", "score.py": "modified", "use.py": "modified"})
        self.assertEqual(copies.bring(self.m, "a"), copies.bring(self.m, "a"), "twice is fine")
        self.assertEqual(os.readlink(self.dir / "use.py"), str(self.dir / "impl2.py"))
        self.assertEqual((self.dir / "note.txt").read_text(), "a file now\n")
        self.assertTrue(os.access(self.dir / "impl.py", os.X_OK))
        self.assertIn('"not kept"', self.check("a"))
        self.assertEqual([p.read_text() for p in (self.m.root / "snapshots").glob("*-removed/note.txt")], ["a file now\n"])
        self.assertEqual(self.out.read_text(), "the user's\n")
        self.assertEqual(self.state(), was)

    def test_a_kept_version_with_a_file_in_place_of_a_link_runs_in_turn_and_goes_back(self):
        was = self.state()
        self.new("score: one")
        top = copies.folder(self.m, "a")
        (top / "note.txt").unlink()
        (top / "note.txt").write_text("a file now\n")
        self.write("a", "score.py", stage("score", .05))
        self.assertIn('"kept"', self.check("a"))  # both versions ran once more in turn, so the link and the file changed places
        self.assertEqual((self.dir / "note.txt").read_text(), "a file now\n")
        self.assertEqual(self.out.read_text(), "the user's\n")
        self.p("use", "original")
        self.assertEqual(self.state(), was)

    def test_a_large_file_can_be_written_in_a_copy_and_not_brought_in(self):
        self.new("score: one")
        top = copies.folder(self.m, "a")
        self.write("a", "score.py", stage("score", .05))
        (top / "big.bin").write_bytes(b"b")
        self.assertIn("above 10 MB", self.check("a", ok=False))
        self.assertEqual((self.dir / "score.py").read_text(), stage("score", .35), "nothing was written before the refusal")
        self.assertEqual(self.big.stat().st_size, 11 * 2**20)

    def test_no_room_for_a_large_file_is_said(self):
        few = mock.Mock(free=copies.LEFT_FREE + 5 * 2**20)
        with mock.patch.object(copies.shutil, "disk_usage", return_value=few), mock.patch("fcntl.ioctl", side_effect=OSError):
            with self.assertRaisesRegex(ValueError, "big.bin has .* does not fit"):
                copies.new(self.m, [("score", "one")], [])
        self.assertEqual(copies.load(self.m), {})
        self.assertFalse(copies.folder(self.m, "a").exists())

    def test_a_link_out_of_the_copy_and_a_linked_folder_are_refused(self):
        self.new("score: one")
        top = copies.folder(self.m, "a")
        (top / "x.py").symlink_to("/etc/hosts")
        self.assertIn("link out of the copy", self.check("a", ok=False))
        self.assertFalse(os.path.lexists(self.dir / "x.py"))

    def test_a_copy_follows_a_kept_version_with_its_marks(self):
        self.new("score: one", "load: two")
        self.write("a", "score.py", stage("score", .05))
        (copies.folder(self.m, "a") / "load.py").chmod(0o755)
        self.write("b", "load.py", stage("load", .02))
        self.assertIn('"kept"', self.check("a"))
        self.assertEqual(copies.update(self.m, "b"), [])
        self.assertEqual(copies.changed(self.m, "b"), {"load.py": "modified"})
        self.assertTrue(os.access(copies.folder(self.m, "b") / "load.py", os.X_OK), "the permission that was kept meanwhile")
        self.assertEqual((copies.folder(self.m, "b") / "load.py").read_text(), stage("load", .02))


class BusyTest(Case):
    def test_the_next_change_is_prepared_while_this_one_is_timed(self):
        (self.dir / "score.py").write_text(stage("score", .3))
        cmd = [sys.executable, str(PERFCTL), "check", "x", "--part", "score", "--less", "none", "--does", "score.py: score adds, load.py: load adds"]
        run = subprocess.Popen(cmd, cwd=self.dir, env=dict(os.environ, **self.env), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        end = time.time() + 20
        while not copies.busy(self.m) and time.time() < end:
            time.sleep(.02)
        ask = lambda f: hook("pre_edit.py", {"cwd": str(self.dir), "tool_input": {"file_path": str(f), "content": "x = 1\n"}}, self.env)  # noqa: E731
        r = ask(self.dir / "load.py")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("copies new", r.stderr)
        self.new("load: no wait")
        self.assertEqual(ask(copies.folder(self.m, "a") / "load.py").returncode, 0)
        self.p("wait")
        self.assertIsNotNone(run.poll() if run.poll() is not None else run.wait(5))
        run.stdout.close()
        self.assertEqual(len(self.m.ledger()), 1)
        self.assertEqual(ask(self.dir / "load.py").returncode, 0)


class GitTest(Case):
    """In a git project a copy lacks what git ignores: said at once, and --link brings it."""

    def files(self):
        super().files()
        (self.dir / "data").mkdir()
        (self.dir / "data" / "add.txt").write_text("1")
        (self.dir / "score.py").write_text(stage("score", .35).replace("x + 1", "x + int(open('data/add.txt').read())"))
        (self.dir / ".gitignore").write_text("data/\nout.json\n")
        for c in (["init", "-q"], ["add", "."], ["-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "x"]):
            subprocess.run(["git", *c], cwd=self.dir, check=True)

    def test_ignored_data_is_named_and_linked(self):
        said = self.new("score: one")
        self.assertIn("data", said["not_in_the_copies"])
        self.assertNotIn("copies", subprocess.run(["git", "status", "--short", "-uall"], cwd=self.dir, capture_output=True, text=True).stdout)
        self.write("a", "score.py", (self.dir / "score.py").read_text().replace(".35", ".05"))
        self.write("a", "out.json", "{}")
        self.assertEqual(list(copies.changed(self.m, "a")), ["score.py"])
        self.assertIn("unchanged best version fails", self.p("copies", "compare", ok=False))
        self.p("copies", "link", "data")
        res = json.loads(self.p("copies", "compare"))
        self.assertEqual(res["copies"]["a"]["verdict"], "faster")
        self.assertIn('"kept"', self.check("a"))

    def test_a_link_leads_nowhere_outside(self):
        self.new("score: one")
        for x in ("../x", "/etc", ".perf", "nothing"):
            self.assertIn("inside the project", self.p("copies", "link", x, ok=False))


@unittest.skipUnless(subprocess.run("command -v cc", shell=True, capture_output=True).returncode == 0, "no C compiler")
class BuildTest(Case):
    command = "./app"

    def files(self):
        self.source(300)
        subprocess.run(["cc", "app.c", "-o", "app"], cwd=self.dir, check=True)
        (self.dir / ".gitignore").write_text("app\nout.json\n")
        subprocess.run("git init -q && git add . && git -c user.name=x -c user.email=x@x commit -qm x", shell=True, cwd=self.dir, check=True)

    def source(self, ms, answer=2, top=None):
        ((top or self.dir) / "app.c").write_text(f'#include <stdio.h>\n#include <unistd.h>\nint main(void) {{\n  usleep({ms * 1000});\n  FILE *f = fopen("out.json", "w");\n  fprintf(f, "{answer}");\n  return fclose(f);\n}}\n')

    def test_copies_are_built_side_by_side(self):
        self.new("score: one", "score: broken")
        self.source(50, top=copies.folder(self.m, "a"))
        self.write("b", "app.c", "int main(")
        self.assertIn("fails in a copy", self.p("copies", "compare", ok=False))
        res = json.loads(self.p("copies", "compare", "--build", "cc app.c -o app"))["copies"]
        self.assertEqual({k: r["verdict"] for k, r in res.items()}, {"a": "faster", "b": "does not build"})
        self.assertEqual(res["a"]["files"], ["app.c"], "what a build leaves is no part of the idea")
        self.assertIn('"kept"', self.p("check", "one", "--from", "a", "--less", "none", "--does", "app.c: main prints the answer to the file", "--build", "cc app.c -o app"))


if __name__ == "__main__":
    unittest.main()

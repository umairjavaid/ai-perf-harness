"""What inline Python writes: plain file access is read exactly, anything else counts as writing every file it names."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, Project
from test_light import app
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import livecheck, pywrites, shellwrite  # noqa: E402
from aiperf.state import Mission  # noqa: E402



class FolderTest(unittest.TestCase):
    """A here-document is read in the folder that the `cd` in front of it names."""

    def test_a_cd_before_a_here_document_counts(self):
        with tempfile.TemporaryDirectory() as t:
            w = Path(t).resolve()
            (w / "app").mkdir()
            (w / "app/job.py").write_text("n = 1\n")
            (w / "top.py").write_text("n = 1\n")
            body = "from pathlib import Path\np = Path('job.py')\np.write_text(p.read_text().replace('n = 1', 'n = 2'))\nEOF"
            find = lambda cmd: [str(p.relative_to(w)) for p in shellwrite.targets(cmd, w) if w in p.parents]  # noqa: E731
            for cmd in (f"cd app && python3 - <<'EOF'\n{body}", f"cd app\ncp job.py /tmp/x.py\npython3 <<'EOF'\n{body}\npython3 job.py",
                        f"cat <<'A' > /tmp/n\ncd nowhere\nA\ncd app && python3 - <<'EOF'\n{body}", "cd app && bash <<'EOF'\nsed -i s/1/2/ job.py\nEOF",
                        "python3 - app/job.py <<'EOF'\nimport sys\ns = open(sys.argv[1]).read()\nopen(sys.argv[1], 'w').write(s)\nEOF"):
                self.assertIn("app/job.py", find(cmd), cmd)
                self.assertNotIn("job.py", find(cmd), cmd)
            self.assertEqual(find("(cd app && ls); python3 - <<'EOF'\nopen('top.py', 'w').write('')\nEOF"), ["top.py"])


RECIPE = """import json
p = ".perf/recipes/main.json"
d = json.load(open(p))
d["command"] = ["python3", "train.py"]
json.dump(d, open(p, "w"), indent=2)"""

CLEAR = {  # code: (written, removed)
    RECIPE: ([".perf/recipes/main.json"], []),
    "s = open('train.py').read(); open('/tmp/x.py', 'w').write(s.replace('a.py', 'b.py'))": (["/tmp/x.py"], []),
    "from pathlib import Path\np = Path('a') / 'b.json'\np.write_text('c.py')": (["a/b.json"], []),
    "import os\nfor f in ['a.py', 'b.py']:\n    os.remove(f)": ([], ["a.py", "b.py"]),
    "import shutil\nshutil.copy('train.py', 'out')": (["out", "out/train.py"], []),
    "x = 'a'\nx = 'train'\nopen(f'{x}.py', 'w')": (["a.py", "train.py"], []),
    "with open('train.py', 'r+') as f:\n    f.write('x')": (["train.py"], []),
    "import os\nos.replace('x', 'train.py')": (["train.py", "train.py/x"], ["x"]),
}
UNCLEAR = [
    "import subprocess; subprocess.run(['sh', '-c', 'x > train.py'])", "import os; os.system('x > train.py')", "import sys; open(sys.argv[1], 'w')",
    "o = open; o('train.py', 'w')", "f = print; f('train.py')", "[open][0]('train.py', 'w')", "exec(\"open('train.py','w')\")",
    "getattr(__builtins__, 'open')('train.py', 'w')", "import mylib; mylib.save('train.py')", "from os import remove; remove('train.py')",
    "import os; d = os.remove; d('train.py')", "def f(p):\n    open(p, 'w')\nf('train.py')", "m = 'w'; open('train.py', m)", "import os; os.chdir('src'); open('a.py', 'w')",
    "import json\njson.dump = open\njson.dump('train.py', 'w')", "import json; json.codecs.open('train.py', 'w')", "import os; os.open('train.py', os.O_WRONLY)",
    "p = 'a'\np += '.py'\nopen(p, 'w')", "open(input(), 'w')", "open('$F', 'w')", "open('train.py', 'w'", "print = open\nprint('train.py', 'w')",
    "list(map(open, ['train.py'], ['w']))", "import pathlib; pathlib.Path.write_text(pathlib.Path('train.py'), 'x')", "import shutil; shutil.copy(*['a', 'train.py'])",
    "open(file='train.py', mode='w')", "print('x', file=open('/tmp/a', 'w')) or __import__('os')", "import os.path as json",
]


class Read(unittest.TestCase):
    def test_plain_file_access_is_read_exactly(self):
        for code, (written, removed) in CLEAR.items():
            self.assertEqual(pywrites.targets(code), (written, removed), code)

    def test_everything_else_is_not_guessed(self):
        for code in UNCLEAR:
            self.assertIsNone(pywrites.targets(code), code)

    def test_the_gate_falls_back_to_every_quoted_word(self):
        p = Project()
        self.addCleanup(p.cleanup)
        (p.dir / "train.py").write_text("x")
        hits = lambda cmd: shellwrite.changes_project(cmd, Mission(p.perf), p.dir)  # noqa: E731
        self.assertFalse(hits(f"python3 - <<'EOF'\n{RECIPE}\nEOF"))
        for code in ("import mylib; mylib.x(open('/tmp/a', 'w'), 'train.py')", "open('train.py','w')", "f = open; f('train.py', 'w')", "import os; os.remove('train.py')"):
            self.assertTrue(hits(f"python3 - <<'EOF'\n{code}\nEOF"), code)
            self.assertTrue(hits(f'python3 -c "{code}"'), code)


class FalseAlarms(unittest.TestCase):
    def live(self, cmd):
        return livecheck.classify(cmd, "/tmp")["class"] == "live"

    def test_packages_in_a_container_that_sees_only_a_project_folder(self):
        put = "bash -c 'apt-get update && apt-get install -y g++ && ./prog'"
        for mount in ('"$PWD":/w:ro', '"$(pwd)":/w', "/home/me/app:/w"):
            self.assertFalse(self.live(f"docker run --rm --network none -v {mount} img {put} | tail -5"), mount)
        for flags in ("-v /:/host", "-v /usr:/usr", '-v "$PWD":/usr/lib', "-v /etc:/w", "--privileged", '--privileged -v "$PWD":/w', '--pid=host -v "$PWD":/w',
                      '-v "$PWD/../../..":/w', "-v $X:/w", "--mount type=bind,source=/,target=/w"):
            self.assertTrue(self.live(f"docker run {flags} img {put}"), flags)
        self.assertTrue(self.live(f'docker run -v "$PWD":/w img {put}; apt-get install x'))
        self.assertTrue(self.live("docker run -v \"$PWD\":/w img true && sudo ls"))

    def test_a_result_that_names_a_human_only_command_is_text(self):
        say = "import json; summary = 'perfctl confirm-slo was refused'; json.dump({'summary': summary}, open('%s', 'w'))"
        self.assertFalse(self.live(f'python3 -c "{say % "result.json"}"'))
        for code in (say % "run.sh", "import os; os.system('perfctl confirm-slo --by x')", "import perfctl; perfctl.main(['confirm-slo'])"):
            self.assertTrue(self.live(f'python3 -c "{code}"'), code)


PRINTS_TIME = "import time\nt = time.time()\n%s\nprint('took', time.time() - t)\n"
SCRIPT = "set -eo pipefail\npython3 app.py | grep -v '^took '\n"
FIX = """python3 - <<'EOF'
import json
p = ".perf/recipes/main.json"
d = json.load(open(p))
d["command"] = ["bash", ".perf/bench/answer.sh"]
d["outputs"] = {"file": "-", "compare": "exact"}
d["note"] = "app.py"
del_note = d.pop("note")
json.dump(d, open(p, "w"), indent=2)
EOF"""


class ChangingValue(unittest.TestCase):
    """A program that prints how long it took: from `start` through every hook to a version that is kept."""

    def mission(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        s = Session(self, d.name)
        (s.dir / "app.py").write_text(PRINTS_TIME % app(0.12, 0.01) + "print(open('out.json').read())\n")
        s.run('start "faster" --keep "loads the scores" --run "python3 app.py" --output - --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        return s

    def shell(self, s, cmd, code=0):
        r = s._hook("pre_bash", tool_input={"command": cmd})
        self.assertEqual(r.returncode, code, r.stderr)
        return r.stderr

    def test_the_way_out_leads_to_a_kept_change(self):
        s = self.mission()
        said = s.run("measure", ok=False)
        for part in ("same answer twice", ".perf/bench/answer.sh", ".perf/recipes/main.json", "perfctl measure` again"):
            self.assertIn(part, said)
        self.assertIn("not been measured", s.write("app.py", "x", refused=True))  # the program itself still waits
        self.shell(s, "python3 -c \"open('app.py','w').write('x')\"", 2)
        s.write(".perf/bench/answer.sh", SCRIPT)
        self.shell(s, FIX)
        subprocess.run(FIX, shell=True, cwd=s.dir, check=True)
        res = s.run("measure")
        self.assertIn("now it compares what the command prints of `bash .perf/bench/answer.sh`", res["tell_the_user"])
        good = PRINTS_TIME % app(0.0, 0.01) + "print(open('out.json').read())\n"
        s.write("app.py", good.replace("print(open('out.json').read())", "print('wrong')"))
        self.assertEqual(s.run('check "wrong" --part load=0.1 --less none')["verdict"], "not kept")  # the rest of the answer still counts
        s.write("app.py", good)
        self.assertEqual(s.run('check "load less" --part load=0.1 --less none')["verdict"], "kept")
        self.assertIn("**Answer check**: the answer check was changed before the first measurement", (s.dir / ".perf/reports/report.md").read_text())
        (s.dir / ".perf/bench/answer.sh").write_text("python3 app.py > /dev/null; echo ok\n")
        s.write("app.py", good + "#\n")
        self.assertIn("benchmark script changed", s.run('check "again" --part load=0.01 --less none', ok=False))

    def test_an_answer_with_nothing_in_it_is_refused(self):
        s = self.mission()
        s.write(".perf/bench/answer.sh", "python3 app.py > /dev/null\n")
        subprocess.run(FIX, shell=True, cwd=s.dir, check=True)
        self.assertIn("is empty", s.run("measure", ok=False))
        self.assertFalse((s.dir / ".perf/baseline.json").exists())

    def test_a_chained_confirmation_names_the_next_step(self):
        s = self.mission()
        said = self.shell(s, "perfctl confirm-slo --by claude && perfctl measure", 2)
        self.assertIn("already confirmed", said)
        self.assertIn("Run `perfctl measure` by itself", said)


if __name__ == "__main__":
    unittest.main()

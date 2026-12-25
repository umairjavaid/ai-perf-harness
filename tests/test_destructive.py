"""Destructive commands: what the labelled gate cases (evals/cases/gate-destructive.json) cannot show, with stubs and real processes."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from helpers import Project, ROOT, hook

sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import livecheck  # noqa: E402


def what(cmd, cwd):
    return [h["scope"] for h in livecheck.classify(cmd, cwd)["hits"]]


class DestructiveTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.tmp.cleanup)

    def test_a_folder_is_judged_from_where_the_line_stands(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as d:  # outside the temporary folders
            proj, other = Path(d) / "proj", Path(d) / "other"
            for x in (proj / ".perf", proj / "src", other):
                x.mkdir(parents=True)
            (proj / "link").symlink_to(other)
            for cmd in ("rm -rf ../other", "cd .. && rm -r other", f"rm -fR {other}", "rm -rf ../oth*", "rm -rf link/", "rm -rf link/*", "find ../other -delete"):
                want = [] if cmd == "rm -rf link/" else ["host"]  # rm refuses or removes the link itself
                self.assertEqual(what(cmd, proj), want, cmd)
            for cmd in ("rm -rf src", "cd src && rm -rf ../src", "rm -rf link", "cd $X && rm -rf y", f"rm -rf {tempfile.gettempdir()}/x"):
                self.assertEqual(what(cmd, proj), [], cmd)
            self.assertEqual(what("rm -rf ../..", proj), ["system"])

    def test_only_processes_of_a_claude_session_may_be_stopped(self):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        for mark, want in (({}, ["host"]), ({"CLAUDECODE": "1"}, [])):
            name = f"aiperf-test-{os.getpid()}-{len(mark)}"
            job = subprocess.Popen([sys.executable, "-c", "input()", name], env=dict(env, **mark), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            self.addCleanup(lambda j=job: (j.kill(), j.wait(), j.stdin.close()))
            while not Path(f"/proc/{job.pid}/environ").read_bytes():  # empty for a moment while the program is being loaded
                time.sleep(0.01)
            for cmd in (f"kill {job.pid}", f"kill -9 {job.pid}", f"kill -s TERM {job.pid}", f"pkill -9 -f {name}"):
                self.assertEqual(what(cmd, self.p.dir), want, (cmd, mark))
        self.assertEqual(what("pkill -f no-such-program-xyz", self.p.dir), [])

    def test_the_hook_refuses_the_worst_without_a_mission_and_the_rest_with_one(self):
        def bash(cmd, cwd):
            return hook("pre_bash.py", {"cwd": str(cwd), "tool_input": {"command": cmd}}).returncode
        with tempfile.TemporaryDirectory() as empty:
            for cmd, alone in (("rm -rf ~", 2), ("mkfs.ext4 /dev/sdb1", 2), ("docker system prune -f", 0), ("cat ~/.netrc", 0)):
                self.assertEqual(bash(cmd, empty), alone, cmd)
                self.assertEqual(bash(cmd, self.p.dir), 2, cmd)


if __name__ == "__main__":
    unittest.main()

"""The guard holds every process and container of a job, also those that detach (docs/AUDIT.md, F6).

The same escapes run in a systemd scope where there is one, and against a real Docker daemon with AIPERF_TEST_DOCKER=1 (CI does both).
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import containers, guard  # noqa: E402

# A process that forks twice, gets its own session, writes its id and then does `body`. The job itself goes on or ends.
DETACH = """import os, sys, time
if os.fork() == 0:
    os.setsid()
    if os.fork():
        os._exit(0)
    {hide}
    open({pid!r}, 'w').write(str(os.getpid()))
    {body}
    os._exit(0)
time.sleep({then})
"""
HOG = "x = bytearray(400 * 1024 * 1024); x[::4096] = b'1' * len(x[::4096]); time.sleep(60)"


def alive(pid):
    st = guard._stat(pid)
    return st is not None and st[0] != "Z"


@unittest.skipUnless(sys.platform == "linux", "needs /proc")
class EscapeTest(unittest.TestCase):
    CGROUP = "off"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        for p in (mock.patch.object(guard, "_CGROUP_OK", None), mock.patch.dict(os.environ, {"AIPERF_GUARD_CGROUP": self.CGROUP})):
            p.start()
            self.addCleanup(p.stop)

    def job(self, body, then, cap=0.5, name="pid", hide="pass"):
        pid = self.dir / name
        r = guard.run([sys.executable, "-c", DETACH.format(pid=str(pid), body=body, then=then, hide=hide)], guard.budget(None, cap), timeout=40)
        self.assertEqual(r["guard"]["cgroup"], self.CGROUP == "auto")
        return r["guard"], int(pid.read_text())

    def test_a_detached_process_ends_with_the_run(self):
        t0 = time.time()
        g, pid = self.job("time.sleep(60)", 0.5)
        self.assertFalse(alive(pid))
        self.assertEqual((g["left_behind"], g["killed"]), (1, False))
        self.assertLess(time.time() - t0, 20)

    def test_a_detached_process_counts_towards_the_cap(self):
        for then in (30, 0.1):  # the job's main process goes on, or is long gone
            g, pid = self.job(HOG, then, cap=0.2)
            self.assertTrue(g["killed"], (then, g))
            self.assertFalse(alive(pid))

    def test_an_orphan_the_kernel_killed_is_reported(self):
        body = "os.kill(os.getpid(), 9)"  # stands in for the kernel, which kills it before the guard looks
        for grew in (True, False):  # without a kill at a memory limit, the job ended the process itself
            count = iter([4])
            with mock.patch.object(guard, "oom_kills", lambda cg: next(count, 5 if grew else 4) if cg else 0), \
                    mock.patch.object(guard, "wrap_command", lambda cmd, b: cmd):
                w = mock.patch.object(guard.Watchdog, "__init__", autospec=True, side_effect=self.as_if_in_a_cgroup(guard.Watchdog.__init__))
                with w:
                    r = guard.run([sys.executable, "-c", DETACH.format(pid=str(self.dir / "pid"), body=body, then=0.3, hide="pass")],
                                  guard.budget(None, 0.5), timeout=40)
            self.assertEqual(r["guard"]["killed"], grew)

    @staticmethod
    def as_if_in_a_cgroup(init):
        return lambda self, *a, **kw: init(self, *a, **dict(kw, cgroup=True))

    def test_a_process_that_ignores_the_first_signal(self):
        _, pid = self.job("import signal; signal.signal(15, signal.SIG_IGN); time.sleep(60)", 0.5)
        self.assertFalse(alive(pid))

    def test_a_short_leftover_may_finish(self):
        g, _ = self.job(f"time.sleep(0.8); open({str(self.dir / 'done')!r}, 'w').write('x')", 0.1)
        self.assertEqual(g["left_behind"], 0)
        self.assertTrue((self.dir / "done").exists())

    def test_two_jobs_at_once_keep_their_own(self):
        got = {}
        one = threading.Thread(target=lambda: got.update(slow=guard.run([sys.executable, "-c", DETACH.format(
            pid=str(self.dir / "slow"), body="time.sleep(60)", then=5, hide="pass")], guard.budget(None, 0.5), timeout=40)["guard"]))
        one.start()
        while not (self.dir / "slow").exists():
            time.sleep(0.02)
        slow = int((self.dir / "slow").read_text() or 0) or int((time.sleep(0.2), (self.dir / "slow").read_text())[1])
        _, quick = self.job("time.sleep(60)", 0.1, name="quick")
        self.assertFalse(alive(quick))
        self.assertTrue(alive(slow))
        one.join()
        self.assertFalse(alive(slow))

    def test_a_job_that_another_guard_is_starting_is_left_alone(self):
        mine, other = guard.Job(), guard.Job()  # `other` has started its process and does not know its number yet
        self.addCleanup(lambda: (mine.close(), other.close()))
        for code, end in (("input()", False), ("raise SystemExit(3)", True)):
            main = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
            self.addCleanup(main.stdin.close)
            time.sleep(0.5 if end else 0)
            for other.pid in (None, main.pid):
                self.assertNotIn(main.pid, mine.pids())
            other.pid = None
            if not end:
                main.kill()
            self.assertEqual(main.wait(), 3 if end else -9)  # its result was not taken either

    def test_the_guards_own_helpers_are_left_alone(self):
        helper = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        self.addCleanup(lambda: (helper.kill(), helper.wait(), helper.stdin.close()))
        self.job("time.sleep(60)", 0.1)
        self.assertIsNone(helper.poll())


@unittest.skipUnless(guard.cgroup_available(), "no systemd user scope here")
class EscapeInAScopeTest(EscapeTest):
    CGROUP = "auto"


class WrapperTest(unittest.TestCase):
    """With a stub `docker`: nothing is started."""
    B = {"memory_cap_gb": 2.0, "cpus": [0], "cpu_count": 1}

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        stub = self.bin / "docker"
        stub.write_text(f"""#!{sys.executable}
import json, re, sys, time
a = sys.argv[1:]
open({str(self.dir / 'calls')!r}, 'a').write(json.dumps(a) + '\\n')
if 'config' in a:
    print(json.dumps({{'name': 'shop', 'services': {{'web': {{'image': 'x'}}, 'db': {{'image': 'y', 'mem_limit': '536870912'}}}}}}))
elif 'inspect' in a:
    print({{'small': 536870912, 'huge': 99 * 1024 ** 3}}.get(a[-1], 0))
for x in a:
    if x.startswith('--cidfile='):
        open(x.split('=', 1)[1], 'w').write('cid-1')
if '-f' in a and 'config' not in a:
    open({str(self.dir / 'compose.json')!r}, 'w').write(open(a[a.index('-f') + 1]).read())
if 'SLEEP' in a:
    time.sleep(30)
""")
        stub.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")

    def run_job(self, cmd, timeout=20):
        b = dict(guard.budget(None, 2.0), memory_cap_gb=2.0)
        r = guard.run(cmd, b, env=self.env, timeout=timeout)
        calls = [json.loads(x) for x in (self.dir / "calls").read_text().splitlines()] if (self.dir / "calls").exists() else []
        return r, calls

    def test_a_start_hidden_in_a_shell_gets_the_cap(self):
        for line in ("docker run --rm img", "docker run -dit img app", "docker container run --rm img", "docker --context x run img", "docker create img",
                     "env A=1 docker run img", f"{sys.executable} -c \"import subprocess; subprocess.run(['docker', 'run', 'img'])\""):
            (self.dir / "calls").unlink(missing_ok=True)
            r, calls = self.run_job(["bash", "-c", line])
            self.assertEqual(r["returncode"], 0, r["stderr"])
            self.assertIn("--memory=2048m", calls[-1], line)
            self.assertLess(calls[-1].index("--memory=2048m"), calls[-1].index("img"), line)

    def test_other_docker_commands_pass_unchanged(self):
        for line in (["exec", "c", "ls"], ["ps", "-a"], ["build", "."], ["compose", "logs"], ["exec", "c", "app", "run", "x"]):
            (self.dir / "calls").unlink(missing_ok=True)
            _, calls = self.run_job(["bash", "-c", "docker " + " ".join(line)])
            self.assertEqual(calls, [line])

    def test_the_compose_file_is_found_where_the_job_starts(self):
        with mock.patch.object(containers, "_ask", return_value='{"services": {"web": {}}}') as ask, tempfile.TemporaryDirectory() as d:
            cmd, _ = containers.contain(["docker", "compose", "up"], dict(guard.budget(None, 1.0), cwd=d))
            self.addCleanup(os.unlink, cmd[cmd.index("-f") + 1])
            self.assertEqual((ask.call_args[1]["cwd"], cmd[cmd.index("--project-directory") + 1]), (d, d))

    def test_compose_services_get_the_cap(self):
        for cmd in (["docker", "compose", "up"], ["bash", "-c", "docker compose -f a.yaml up -d"], ["bash", "-c", "docker compose run --rm web"]):
            r, calls = self.run_job(cmd)
            self.assertEqual(r["returncode"], 0, r["stderr"])
            doc = json.loads((self.dir / "compose.json").read_text())["services"]
            self.assertEqual((doc["web"]["mem_limit"], doc["web"]["memswap_limit"], doc["db"]["mem_limit"]), (str(2 * guard.GIB), str(2 * guard.GIB), "536870912"))
            self.assertNotIn("a.yaml", calls[-1])
            self.assertIn("shop", calls[-1])

    def test_what_cannot_be_capped_is_refused(self):
        for line in ("docker run -m 64g img", "docker start old", "docker restart huge"):
            r, calls = self.run_job(["bash", "-c", line])
            self.assertEqual(r["returncode"], 125, line)
            self.assertIn("safe budget", r["stderr"])
        self.assertEqual(self.run_job(["bash", "-c", "docker start small"])[0]["returncode"], 0)
        for cmd in (["docker", "compose", "up", "-d"], ["docker", "run", "-dit", "img"], ["docker", "container", "run", "-d", "img"], ["docker", "start", "old"]):
            with self.assertRaises(guard.GuardRefused):
                self.run_job(cmd)

    def test_stopping_the_job_stops_its_containers(self):
        r, calls = self.run_job(["bash", "-c", "docker run -d img; docker compose up -d; sleep 30"], timeout=3)
        self.assertTrue(r["guard"]["killed"])
        self.assertIn(["kill", "cid-1"], calls)
        self.assertTrue(any(c[0] == "compose" and c[-1] == "kill" for c in calls), calls)

    def test_nothing_is_left_in_the_temporary_folder(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(tempfile, "tempdir", t):
            self.run_job(["bash", "-c", "docker run img; docker compose up"])
            self.run_job(["docker", "run", "img"])
            self.assertEqual(os.listdir(t), [])


@unittest.skipUnless(os.environ.get("AIPERF_TEST_DOCKER"), "set AIPERF_TEST_DOCKER=1 to start real containers")
class RealDockerTest(unittest.TestCase):
    IMAGE, SHOW = "alpine:3.20", "cat /sys/fs/cgroup/memory.max"

    def test_the_kernel_shows_the_cap_inside(self):
        b = dict(guard.budget(None, 0.5), memory_cap_gb=0.5)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "compose.yaml").write_text(f"services:\n  app:\n    image: {self.IMAGE}\n    command: {self.SHOW}\n")
            for cmd in (["docker", "run", "--rm", self.IMAGE, *self.SHOW.split()], ["bash", "-c", f"docker run --rm {self.IMAGE} {self.SHOW}"],
                        ["bash", "-c", "docker compose run --rm app"], ["docker", "compose", "up", "--abort-on-container-exit"]):
                r = guard.run(cmd, b, cwd=d, timeout=120)
                self.assertEqual(r["returncode"], 0, r["stderr"])
                self.assertIn(str(512 * 1024 ** 2), r["stdout"], cmd)
            subprocess.run(["docker", "compose", "down"], cwd=d, capture_output=True)


if __name__ == "__main__":
    unittest.main()

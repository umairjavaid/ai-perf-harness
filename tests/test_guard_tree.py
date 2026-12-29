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
                    mock.patch.object(guard, "wrap_command", lambda cmd, b, before=(): cmd):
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

    def test_a_job_that_keeps_starting_processes_is_stopped(self):
        many = "import subprocess, sys, time\nps = [subprocess.Popen(['sleep', '30'], start_new_session=True) for _ in range(60)]\ntime.sleep(30)"
        r = guard.run([sys.executable, "-c", many], dict(guard.budget(None, 1.0), max_processes=40), timeout=25)
        self.assertIn("processes", r["guard"]["reason"])
        self.assertLess(r["guard"]["seconds"], 15)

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

    def test_a_job_cannot_ask_systemd_for_a_service(self):
        with tempfile.TemporaryDirectory() as d:
            made, tool = Path(d) / "made", guard.shutil.which("systemd-run")
            line = [tool, "--user", "--quiet", "--wait", "touch", str(made)]
            self.assertEqual(subprocess.run(line).returncode, 0)  # it works outside the guard
            made.unlink()
            r = guard.run(line, guard.budget(None, 0.5), timeout=40)
            self.assertNotEqual(r["returncode"], 0, r)
            self.assertFalse(made.exists())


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
import json, os, re, sys, time
a = sys.argv[1:]
open({str(self.dir / 'calls')!r}, 'a').write(json.dumps(a) + '\\n')
if 'config' in a:
    print(json.dumps({{'name': 'shop', 'services': {{'web': {{'image': 'x'}}, 'db': {{'image': 'y', 'mem_limit': '536870912'}}}}}}))
elif a[:2] == ['ps', '--no-trunc']:
    print(open({str(self.dir / 'on')!r}).read() if os.path.exists({str(self.dir / 'on')!r}) else '')
elif 'inspect' in a:
    memory = {{'small': 536870912, 'huge': 99 * 1024 ** 3, 'cid-1': 1536 * 1024 ** 2}}.get(a[-1], 0)
    print(a[2].replace('{{{{.State.Running}}}}', 'true' if a[-1] == 'cid-1' else 'false').replace('{{{{.HostConfig.Memory}}}}', str(memory)))
open({str(self.dir / 'daemon')!r}, 'w').write(json.dumps([os.environ.get('DOCKER_HOST'), os.environ.get('XDG_RUNTIME_DIR')]))
for x in a:
    if x.startswith('--cidfile='):
        open(x.split('=', 1)[1], 'w').write('cid-1')
if '-f' in a and 'config' not in a:
    open({str(self.dir / 'compose.json')!r}, 'w').write(open(a[a.index('-f') + 1]).read())
if 'SLEEP' in a:
    time.sleep(30)
""")
        stub.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", DOCKER_HOST="unix:///real.sock")
        self.env.setdefault("XDG_RUNTIME_DIR", "/run/me")  # the real one, where there is one: the guard's own scope needs it

    def starts(self, on):
        """What six earlier containers of the job, of which `on` still run, cost a new start: (GB that they may take, containers asked about)."""
        from unittest import mock
        ids = self.dir / "job" / "ids"
        ids.mkdir(parents=True, exist_ok=True)
        for i in range(6):
            (ids / f"aiperf-cid-{i}").write_text("cid-1" if i == 5 else f"cid-old-{i}")
        (self.dir / "on").write_text(on)
        (self.dir / "calls").write_text("")
        with mock.patch.dict(os.environ, self.env):
            took = containers._running(str(ids))
        return took, sum("inspect" in json.loads(x) for x in (self.dir / "calls").read_text().splitlines())

    def test_a_start_asks_only_about_containers_that_still_run(self):
        self.assertEqual(self.starts(""), (0, 0))
        self.assertEqual(self.starts("cid-1 brave_name\n"), (1.5, 1))
        self.assertEqual(self.starts("0123 cid-1\n"), (1.5, 1))  # one that the job started by its name

    def run_job(self, cmd, timeout=20):
        b = dict(guard.budget(None, 2.0), memory_cap_gb=2.0)
        r = guard.run(cmd, b, env=self.env, timeout=timeout)
        calls = [json.loads(x) for x in (self.dir / "calls").read_text().splitlines()] if (self.dir / "calls").exists() else []
        return r, [c for c in calls if "inspect" not in c and c[0] != "stop" and c[-2:] != ["ps", "--quiet"]]

    def test_only_the_docker_command_finds_the_daemon(self):
        ask = f"{sys.executable} -c \"import os; print(os.environ.get('DOCKER_HOST'), os.environ.get('XDG_RUNTIME_DIR'), os.environ.get('DBUS_SESSION_BUS_ADDRESS'))\""
        r, _ = self.run_job(["bash", "-c", f"{ask}; docker run img"])
        self.assertEqual(r["stdout"].split(), [containers.NOBODY, "None", "None"])  # what a program with Docker's API sees
        self.assertEqual(json.loads((self.dir / "daemon").read_text()), ["unix:///real.sock", self.env["XDG_RUNTIME_DIR"]])
        self.run_job(["bash", "-c", f"{self.bin}/docker run img"])  # the full path goes past the wrapper, to nobody
        self.assertEqual(json.loads((self.dir / "daemon").read_text()), [containers.NOBODY, None])
        self.run_job(["docker", "run", "img"])  # the recipe's own command is rewritten and keeps its daemon
        self.assertEqual(json.loads((self.dir / "daemon").read_text())[0], "unix:///real.sock")

    def test_the_containers_of_a_job_share_its_budget(self):
        r, calls = self.run_job(["bash", "-c", "docker run -d -m 1536m img; docker run img; echo $?; docker run -m 512m img; echo $?"])
        self.assertEqual(r["stdout"].split(), ["125", "0"], r["stderr"])
        self.assertIn("fit together", r["stderr"])
        r, _ = self.run_job(["bash", "-c", "docker compose --scale web=9 up; docker compose up --scale web=9"])
        self.assertIn("--scale", r["stderr"])

    def test_what_a_job_leaves_running_is_stopped(self):
        (self.dir / "calls").unlink(missing_ok=True)
        r, _ = self.run_job(["bash", "-c", "docker run -d -m 512m img"])
        self.assertEqual(r["returncode"], 0, r["stderr"])
        self.assertIn(["stop", "--time", "10", "cid-1"], [json.loads(x) for x in (self.dir / "calls").read_text().splitlines()])

    def test_options_that_lift_the_limits_are_refused(self):
        for opts in ("--privileged", "--cap-add ALL", "--cap-add=CAP_SYS_ADMIN", "--cgroup-parent /", "--oom-kill-disable", "-v /:/host", "-v /var/run/docker.sock:/d",
                     "--mount type=bind,src=/,dst=/h", "--volume=/etc:/e", "--cpuset-cpus 0-999"):
            r, _ = self.run_job(["bash", "-c", f"docker run {opts} img"])
            self.assertEqual(r["returncode"], 125, opts)
        r, calls = self.run_job(["bash", "-c", f"docker run --cap-add SYS_PTRACE -v {self.dir}:/w -v data:/d --privileged=false img"])
        self.assertEqual(r["returncode"], 0, r["stderr"])
        self.assertIn(f"--pids-limit={containers.MOST_PROCESSES}", calls[-1])

    def test_a_container_with_its_own_cpu_limit_sees_every_core(self):
        """A program that starts one thread per core it sees must run as it does by hand. The container's own limit keeps the desktop free."""
        b = {"memory_cap_gb": 2.0, "cpus": [0, 1, 2]}
        for opts, pinned in (("--cpus 1", False), ("--cpus=3", False), ("--cpus 4", True), ("--cpus 0", True), ("", True), ("--cpus x", True)):
            cmd, _ = containers.contain(["docker", "run", *opts.split(), "img"], b)
            self.assertEqual("--cpuset-cpus=0,1,2" in cmd, pinned, opts)
            self.assertEqual("--cpu-shares=128" in cmd, not pinned, opts)
            self.assertTrue(any(x.startswith("--memory=") for x in cmd))
        r, _ = self.run_job(["bash", "-c", "docker run --cpus 1 img"])
        self.assertEqual(r["guard"]["cores"][0], r["guard"]["cores"][1])
        r, _ = self.run_job(["bash", "-c", "docker run img"])
        self.assertEqual(r["guard"]["cores"][0], r["guard"]["cpus"])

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
            self.assertEqual((doc["web"]["mem_limit"], doc["web"]["memswap_limit"], doc["db"]["mem_limit"]), (str(3 * guard.GIB // 2), str(3 * guard.GIB // 2), "536870912"))  # together 2 GB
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

    def test_nothing_starts_past_the_guard_or_stays(self):
        b, docker = dict(guard.budget(None, 0.5), memory_cap_gb=0.5), guard.shutil.which("docker")
        r = guard.run(["bash", "-c", f"{docker} run --rm {self.IMAGE} true"], b, timeout=60)
        self.assertNotEqual(r["returncode"], 0)
        self.assertIn("aiperf-guard-allows-containers-only", r["stderr"])
        api = "import socket, os; h = os.environ['DOCKER_HOST']; s = socket.socket(socket.AF_UNIX); s.connect(h[7:])"  # what docker.from_env() does
        self.assertNotEqual(guard.run([sys.executable, "-c", api], b, timeout=60)["returncode"], 0)
        name = f"aiperf-test-{os.getpid()}"
        r = guard.run(["bash", "-c", f"docker run -d --name {name} -m 300m {self.IMAGE} sleep 300 && docker run --rm -m 300m {self.IMAGE} true; echo $?; "
                                     f"docker run --rm -m 100m {self.IMAGE} true; echo $?"], b, timeout=120)
        self.addCleanup(lambda: subprocess.run([docker, "rm", "-f", name], capture_output=True))
        self.assertEqual(r["stdout"].split()[1:], ["125", "0"], r["stderr"])
        state = subprocess.run([docker, "inspect", "-f", "{{.State.Running}}", name], capture_output=True, text=True).stdout.strip()
        self.assertEqual(state, "false")

    def test_compose_services_left_running_are_stopped(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "compose.yaml").write_text(f"services:\n  a:\n    image: {self.IMAGE}\n    command: sleep 300\n  b:\n    image: {self.IMAGE}\n    command: sleep 300\n")
            b = dict(guard.budget(None, 0.5), memory_cap_gb=0.5)
            r = guard.run(["bash", "-c", "docker compose up -d && docker compose exec -T a cat /sys/fs/cgroup/memory.max"], b, cwd=d, timeout=120)
            left = subprocess.run(["docker", "compose", "ps", "-q"], cwd=d, capture_output=True, text=True).stdout
            subprocess.run(["docker", "compose", "down", "-t", "0"], cwd=d, capture_output=True)
            self.assertEqual((r["returncode"], r["stdout"].strip(), left), (0, str(256 * 1024 ** 2), ""), r["stderr"])


if __name__ == "__main__":
    unittest.main()

"""An unattended session is contained, or it does not start (docs/DESIGN_PROPOSALS.md, DP-1).

The escapes themselves need systemd, bubblewrap and the sandbox runtime: AIPERF_TEST_ISOLATION=1 (CI sets it).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import isolation  # noqa: E402

PERFCTL = [sys.executable, str(ROOT / "scripts" / "perfctl.py")]


class SettingsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name).resolve()
        self.project = self.home / "work" / "app"
        for x in (self.project / ".perf" / "approvals", self.home / "conda" / "bin", self.home / ".local" / "bin", self.home / ".local" / "share", self.home / ".claude"):
            x.mkdir(parents=True)
        path = os.pathsep.join(map(str, (self.home / "conda" / "bin", self.home / ".local" / "bin", "/usr/bin")))
        self.doc = isolation.settings(self.project, self.home / "tmp", self.home, ["true"], path, hosts=["pypi.org"], reads=["/data/model"])

    def test_the_home_folder_is_hidden_except_for_programs_and_the_project(self):
        fs = self.doc["filesystem"]
        self.assertIn(str(self.home), fs["denyRead"])
        self.assertIn("/run", fs["denyRead"])  # the sockets of Docker and systemd
        for p in (self.project, self.home / "conda", self.home / ".local" / "bin", "/data/model"):
            self.assertIn(str(p), fs["allowRead"])
        for p in (self.home, self.home / ".local", self.home / ".local" / "share"):
            self.assertNotIn(str(p), fs["allowRead"])

    def test_what_loosens_the_rules_is_read_only(self):
        denied = self.doc["filesystem"]["denyWrite"]
        for p in (self.project / ".perf" / "approvals", self.project / ".perf" / "isolation.json", self.project / ".claude", self.home / ".claude" / "settings.json",
                  self.home / ".claude" / "plugins", ROOT):
            self.assertIn(str(p), denied)
        self.assertEqual(self.doc["network"]["allowedDomains"], [*isolation.MODEL_HOSTS, "pypi.org"])

    def test_refusals(self):
        with mock.patch.object(isolation, "missing", return_value=[]), mock.patch.object(os, "geteuid", return_value=1000), \
                mock.patch.object(Path, "home", return_value=self.home):
            with self.assertRaisesRegex(isolation.Refused, "home folder"):
                isolation.Sandbox(self.home, ["claude"])
            with self.assertRaisesRegex(isolation.Refused, "no such GPU"):
                isolation.Sandbox(self.project, ["claude"], gpu="97")
            with mock.patch.object(os, "geteuid", return_value=0), self.assertRaisesRegex(isolation.Refused, "not as root"):
                isolation.Sandbox(self.project, ["claude"])
        with mock.patch("shutil.which", return_value=None), self.assertRaisesRegex(isolation.Refused, "bubblewrap"):
            isolation.Sandbox(self.project, ["claude"])

    def test_the_gpu_wrapper_adds_the_devices_behind_dev(self):
        fake = self.home / "bwrap"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        fake.chmod(0o755)
        with mock.patch("shutil.which", return_value=str(fake)):
            w = isolation._bwrap_with(["/dev/nvidia0"], self.home / "wrapper")
        got = subprocess.run([w, "--ro-bind", "/", "/", "--dev", "/dev", "--", "echo", "a b"], capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(got, ["--ro-bind", "/", "/", "--dev", "/dev", "--dev-bind", "/dev/nvidia0", "/dev/nvidia0", "--", "echo", "a b"])


class StartTest(unittest.TestCase):
    def test_a_missing_limit_keeps_the_session_from_starting(self):
        import perfctl
        for ok in (True, False):
            with tempfile.TemporaryDirectory() as d:
                m = mock.Mock(root=Path(d) / ".perf")
                box = mock.Mock(project=Path(d), env={}, nodes=[], doc={"network": {"allowedDomains": []}})
                box.argv = lambda cmd: ["env", *cmd]
                a = mock.Mock(allow_host=None, allow_read=None, pass_env=None, gpu=None)
                with mock.patch.object(isolation, "Sandbox", return_value=box), self.assertRaises(SystemExit) as stop, \
                        mock.patch.object(isolation, "check", return_value=[{"limit": "x", "ok": True, "detail": ""}, {"limit": "y", "ok": ok, "detail": ""}]):
                    perfctl.start_isolated(a, m, ["touch", "started"], {"memory_cap_gb": 1}, ["env"])
                self.assertEqual((Path(d) / "started").exists(), ok)
                self.assertEqual(stop.exception.code == 0, ok)
                self.assertEqual(json.loads((m.root / "isolation.json").read_text())["ok"], ok)
                box.close.assert_called_once()


@unittest.skipUnless(os.environ.get("AIPERF_TEST_ISOLATION"), "set AIPERF_TEST_ISOLATION=1 to start real sandboxes")
class RealSandboxTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(d.cleanup)
        self.project, self.other = Path(d.name) / "app", Path(d.name) / "other"
        self.project.mkdir()
        self.other.write_text("mine")

    def perfctl(self, *args):
        return subprocess.run([*PERFCTL, *args], cwd=self.project, capture_output=True, text=True, timeout=180, env=dict(os.environ, FAKE_SECRET="not-for-jobs"),
                              stdin=subprocess.DEVNULL)

    def test_every_limit_holds(self):
        r = self.perfctl("isolation", "check", "--memory-gb", "2.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(len(json.loads((self.project / ".perf" / "isolation.json").read_text())["limits"]), 10)

    def session(self, line):
        return self.perfctl("session", "--isolated", "--memory-gb", "2.5", "--", "bash", "-c", line)

    def test_a_session_works_in_the_project_and_nowhere_else(self):
        r = self.session(f"echo hi > made; echo $FAKE_SECRET; rm -rf {self.other} {self.project}/.perf/approvals; echo x > {self.other}; exit 7")
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertEqual((self.project / "made").read_text(), "hi\n")
        self.assertEqual(self.other.read_text(), "mine")
        self.assertTrue((self.project / ".perf" / "approvals").is_dir())
        self.assertNotIn("not-for-jobs", r.stdout)

    def test_a_guarded_job_runs_inside_and_the_session_cannot_pass_its_cap(self):
        guard = " ".join(PERFCTL) + " guard --device cpu --memory-gb 1 -- "
        r = self.session(f"{' '.join(PERFCTL)} inventory >/dev/null; {guard} {sys.executable} -c 'import multiprocessing as m; print(sum(m.Pool(2).map(abs, range(4))))'")
        self.assertIn("6", r.stdout, r.stderr)
        r = self.session(f"{sys.executable} -c 'x = bytearray(4 * 2**30); print(\"HELD IT ALL\")'")
        self.assertNotIn("HELD IT ALL", r.stdout)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()

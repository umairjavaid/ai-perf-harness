"""perfctl tools: which profilers the method needs, and what only the user may set up."""
import sys
import unittest
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import tools  # noqa: E402

GPU = {"accelerator": {"kind": "nvidia", "status": "usable"}}


class ToolsTest(unittest.TestCase):
    def test_gpu_machine_needs_the_nvidia_profilers(self):
        self.assertEqual(tools.required(GPU), ["nsys", "ncu", "py-spy", "perf"])
        self.assertEqual(tools.required({"accelerator": {"status": "none"}}), ["py-spy", "perf"])

    def test_root_only_settings_are_handed_over_never_run(self):
        files = {"/proc/driver/nvidia/params": "RmProfilingAdminOnly: 1\n", "/proc/sys/kernel/perf_event_paranoid": "4\n"}
        with mock.patch.object(tools, "_read", side_effect=lambda p: files.get(p, "")), \
                mock.patch.object(tools, "which", return_value=None), \
                mock.patch.object(tools.subprocess, "run", side_effect=AssertionError("must not run anything")):
            steps = tools.system_steps(GPU)
        fors = [s["for"] for s in steps]
        self.assertIn("ncu", fors)
        self.assertTrue(all(s["undo"] and all(c.startswith(("sudo", "echo")) for c in s["commands"]) for s in steps))
        self.assertTrue(any("perf_event_paranoid=2" in c for s in steps for c in s["commands"]))

    def test_user_space_tools_are_offered_for_install(self):
        with mock.patch.object(tools, "which", return_value=None), mock.patch.object(tools, "_read", return_value=""):
            res = tools.check(GPU)
        self.assertEqual(res["missing_user_space"], ["nsys", "ncu", "py-spy"])

    def test_installed_tools_are_found_in_the_tools_dir(self):
        import os
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        (d / "bin").mkdir()
        exe = d / "bin" / "nsys"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        with mock.patch.dict(os.environ, {"AIPERF_TOOLS_DIR": str(d)}), mock.patch.object(tools.shutil, "which", return_value=None):
            self.assertEqual(tools.which("nsys"), str(exe))


    def test_doctor_reports_profiler_permissions_before_a_run(self):
        from aiperf import doctor, hwprobe
        files = {"/proc/driver/nvidia/params": "RmProfilingAdminOnly: 1\n", "/proc/sys/kernel/perf_event_paranoid": "4\n"}
        with mock.patch.object(tools, "_read", side_effect=lambda p: files.get(p, "")):
            res = doctor.run(dict(hwprobe.probe(), **GPU))
        names = [c["check"] for c in res["checks"]]
        self.assertIn("profiler access: ncu", names)
        row = next(c for c in res["checks"] if c["check"] == "profiler access: ncu")
        self.assertEqual(row["status"], "warn")
        self.assertIn("never runs it", row["fix"])


if __name__ == "__main__":
    unittest.main()

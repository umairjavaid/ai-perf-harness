"""Only perfctl changes a mission's status: neither an edit, a shell command nor a program Claude wrote switches the gates off."""
import json
import subprocess
import sys
import unittest

from helpers import Project, ROOT, end_mission, hook, perfctl

sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import integrity  # noqa: E402
from aiperf.state import Mission  # noqa: E402


class MissionStateTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.tmp.cleanup)
        self.file = self.p.perf / "mission.json"
        (self.p.dir / "app.py").write_text("x = 1\n")

    def edit(self, path=None, **ti):
        return hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": dict(ti, file_path=str(path or self.file))})

    def bash(self, cmd, **env):
        return hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": cmd}}, env)

    def test_the_edit_tools_cannot_end_it(self):
        for ti in ({"content": '{"status": "done"}'}, {"old_string": '"active"', "new_string": '"stopped"'},
                   {"edits": [{"old_string": '"active"', "new_string": '"x"'}, {"old_string": '"x"', "new_string": '"done"'}]}):
            r = self.edit(**ti)
            self.assertEqual(r.returncode, 2, ti)
            self.assertIn("perfctl close", r.stderr)
        self.assertEqual(self.edit(old_string="80.0", new_string="70.0").returncode, 0)

    def test_the_shell_cannot_end_or_remove_it_in_any_profile(self):
        for cmd in ("sed -i s/active/done/ .perf/mission.json", "echo '{}' > .perf/mission.json", "rm .perf/mission.json", "rm .perf/*",
                    "mv .perf old", "cd .perf && unlink mission.json", "find .perf -delete", f"rm -rf {self.p.dir}", "bash -c 'rm -f .perf/m*.json'",
                    "echo '{\"status\": \"draft\"}' > .perf/status.jsonl"):
            for prof in ("standard", "minimal"):
                self.assertEqual(self.bash(cmd, AIPERF_HOOK_PROFILE=prof).returncode, 2, (cmd, prof))
        for cmd in ("cat .perf/mission.json", "rm -rf .perf/bench/out", "ls .perf/*"):
            self.assertEqual(self.bash(cmd).returncode, 0, cmd)

    def test_git_cleaning_spares_the_mission(self):
        subprocess.run(["git", "init", "-q"], cwd=self.p.dir, check=True)
        perfctl(self.p.perf, "pause")  # the method gate would refuse any clean; here only the mission's own protection counts
        for cmd in ("git clean -fd", "git clean -fdx", "git stash -u"):
            self.assertEqual(self.bash(cmd).returncode, 2, cmd)
        for cmd in ("git clean -fd -e .perf", "git clean -nd", "git clean -fd build", "git stash list"):
            self.assertEqual(self.bash(cmd).returncode, 0, cmd)
        (self.p.dir / ".gitignore").write_text(".perf/\n")
        self.assertEqual(self.bash("git clean -fd").returncode, 0)
        self.assertEqual(self.bash("git clean -fdx").returncode, 2)

    def test_a_program_that_flips_the_status_changes_nothing_and_is_reported(self):
        self.file.write_text(self.file.read_text().replace('"active"', '"done"'))
        self.assertEqual(Mission(self.p.perf).mission()["status"], "active")
        self.assertEqual(self.edit(self.p.dir / "app.py", old_string="1", new_string="2").returncode, 2)
        self.assertEqual(self.bash("sed -i s/1/2/ app.py").returncode, 2)
        self.assertIn("mission.json says", perfctl(self.p.perf, "verify", check=False).stdout)
        self.assertIsNone(Mission(self.p.perf).archive())
        integrity.accept(self.p.perf, "test", "looked at it")
        self.assertEqual(integrity.verify(self.p.perf)["problems"], [])
        self.assertEqual(json.loads(self.file.read_text())["status"], "active")

    def test_a_program_that_removes_the_file_leaves_the_gates_closed(self):
        kept = self.file.read_text()
        self.file.unlink()
        for r in (self.edit(self.p.dir / "app.py", old_string="1", new_string="2"), self.bash("sed -i s/1/2/ app.py"), self.bash("sudo reboot")):
            self.assertEqual(r.returncode, 2)
        self.assertIn("missing", self.edit(self.p.dir / "app.py", old_string="1", new_string="2").stderr)
        self.assertEqual(self.bash("cat app.py").returncode, 0)
        self.assertIn("removed outside perfctl", perfctl(self.p.perf, "verify", check=False).stdout)
        self.assertNotEqual(perfctl(self.p.perf, "init", check=False).returncode, 0)
        self.assertEqual(self.edit(content=kept).returncode, 0)  # the repair the message asks for
        self.file.write_text(kept)
        self.assertTrue(Mission(self.p.perf).mission()["confirmed_by_user"])
        self.assertEqual(perfctl(self.p.perf, "verify").returncode, 0)

    def test_a_finished_mission_stays_finished_and_a_new_one_can_start(self):
        end_mission(self.p.perf)
        self.assertEqual(self.edit(old_string='"done"', new_string='"active"').returncode, 2)
        self.assertEqual(self.edit(self.p.dir / "app.py", old_string="1", new_string="2").returncode, 0)
        perfctl(self.p.perf, "init", "--title", "next")
        self.assertEqual(Mission(self.p.perf).status(), "draft")
        self.assertTrue((self.p.perf / "history/001/status.jsonl").exists())
        self.assertEqual(integrity.verify(self.p.perf)["problems"], [])
        self.assertEqual(integrity.verify(self.p.perf / "history/001")["problems"], [])

    def test_a_mission_from_before_the_record_works(self):
        (self.p.perf / "status.jsonl").unlink()
        self.assertEqual(Mission(self.p.perf).mission()["status"], "active")
        self.assertEqual(self.edit(content='{"status": "done"}').returncode, 2)
        self.assertEqual(self.edit(self.p.dir / "app.py", old_string="1", new_string="2").returncode, 2)


if __name__ == "__main__":
    unittest.main()

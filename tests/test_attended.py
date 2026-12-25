"""AIPERF does not run missions unattended yet (D-026). The commands themselves are labelled in evals/cases/gate-attended.json."""
import json
import os
import tempfile
import unittest

from helpers import PERFCTL, Project, hook, perfctl

MEASURE = f"python3 {PERFCTL} measure"


class AttendedTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.tmp.cleanup)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = {"CLAUDE_CONFIG_DIR": home.name, "CLAUDE_PROJECT_DIR": str(self.p.dir)}

    def ask(self, cmd=MEASURE, mode="default", **env):
        return hook("pre_bash.py", {"cwd": str(self.p.dir), "session_id": "s1", "permission_mode": mode, "tool_input": {"command": cmd}}, {**self.env, **env})

    def test_the_refusal_says_how_to_go_on(self):
        r = self.ask(mode="auto", CLAUDE_CODE_SESSION_ATTENDED="1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Shift+Tab", r.stderr)
        r = self.ask(CLAUDE_CODE_SESSION_ATTENDED="0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("claude -p", r.stderr)
        self.assertNotIn("Shift+Tab", r.stderr)

    def test_a_client_that_tells_neither_passes(self):
        r = hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": MEASURE}}, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_switch_counts_from_the_shell_only_and_the_report_tells(self):
        alone = {"CLAUDE_CODE_SESSION_ATTENDED": "0", "AIPERF_UNATTENDED": "1"}
        self.assertEqual(self.ask("ls", **alone).returncode, 0)
        self.assertEqual(self.ask(**alone).returncode, 0)
        log = self.p.perf / "unattended.jsonl"
        self.assertEqual([json.loads(x)["mode"] for x in log.read_text().splitlines()], ["default"])
        perfctl(self.p.perf, "report")
        self.assertIn("without a person approving", "".join(f.read_text() for f in (self.p.perf / "reports").glob("*.md")))
        self.assertEqual(self.ask(f"rm {log}", **alone).returncode, 2)
        for name in ("settings.json", "settings.local.json"):  # Claude can write these
            f = self.p.dir / ".claude" / name
            f.parent.mkdir(exist_ok=True)
            f.write_text(json.dumps({"env": {"AIPERF_UNATTENDED": "1"}}))
            self.assertEqual(self.ask(**alone).returncode, 2, name)
            os.unlink(f)

    def test_an_attended_mission_has_no_such_note(self):
        self.assertEqual(self.ask(CLAUDE_CODE_SESSION_ATTENDED="1").returncode, 0)
        self.assertEqual(self.ask(f"python3 {PERFCTL} status", mode="auto", CLAUDE_CODE_SESSION_ATTENDED="1").returncode, 0)  # looking is not running
        self.assertFalse((self.p.perf / "unattended.jsonl").exists())

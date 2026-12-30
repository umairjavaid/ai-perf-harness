"""Project-local Codex and Cursor installation behavior."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_client", ROOT / "scripts/install_client.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ClientInstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)

    def test_both_clients_and_shared_runtime(self):
        (self.project / "AGENTS.md").write_text("# Project\n\nKeep this.\n")
        installer.update(self.project, "both")
        state = json.loads((self.project / installer.STATE).read_text())
        self.assertEqual(state["clients"], ["codex", "cursor"])
        self.assertTrue((self.project / ".agents/skills/aiperf-perf/SKILL.md").is_file())
        self.assertTrue((self.project / ".cursor/agents/aiperf-diagnosis.md").is_file())
        agent = (self.project / ".codex/agents/aiperf_diagnosis.toml").read_text()
        self.assertIn('name = "aiperf_diagnosis"', agent)
        try:
            import tomllib
        except ImportError:
            pass
        else:
            self.assertIn("developer_instructions", tomllib.loads(agent))
        subprocess.run([sys.executable, ".aiperf/runtime/scripts/perfctl.py", "--version"],
                       cwd=self.project, check=True, capture_output=True)
        installer.update(self.project, "both")  # idempotent
        installer.update(self.project, "codex", uninstall=True)
        self.assertFalse((self.project / ".codex/agents/aiperf_diagnosis.toml").exists())
        self.assertTrue((self.project / ".cursor/agents/aiperf-diagnosis.md").exists())
        installer.update(self.project, "cursor", uninstall=True)
        self.assertEqual((self.project / "AGENTS.md").read_text(), "# Project\n\nKeep this.\n")
        self.assertFalse((self.project / installer.STATE).exists())

    def test_conflicts_are_preserved(self):
        skill = self.project / ".agents/skills/aiperf-perf/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("existing")
        with self.assertRaises(ValueError):
            installer.update(self.project, "codex")
        self.assertEqual(skill.read_text(), "existing")
        self.assertFalse((self.project / installer.STATE).exists())

    def test_modified_files_are_kept_on_uninstall(self):
        installer.update(self.project, "codex")
        agent = self.project / ".codex/agents/aiperf_diagnosis.toml"
        agent.write_text("my edits")
        with self.assertRaises(ValueError):
            installer.update(self.project, "codex")
        warnings = installer.update(self.project, "codex", uninstall=True)
        self.assertEqual(agent.read_text(), "my edits")
        self.assertTrue(warnings)


if __name__ == "__main__":
    unittest.main()

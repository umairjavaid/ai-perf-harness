"""Structural checks: roster, generated agents, skills, commands, manifest."""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def frontmatter(path):
    txt = path.read_text()
    m = re.match(r"^---\n(.*?)\n---\n", txt, re.S)
    assert m, f"{path} has no frontmatter"
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


class TestRepo(unittest.TestCase):
    def setUp(self):
        self.roster = json.loads((ROOT / "spec/roster.json").read_text())

    def test_66_agents_and_levels(self):
        agents = self.roster["agents"]
        self.assertEqual(len(agents), 66)
        counts = {}
        for a in agents:
            counts[a["level"]] = counts.get(a["level"], 0) + 1
        self.assertEqual(counts, {"L0": 3, "L1": 1, "L2": 7, "L3": 42, "L4": 7, "L5": 6})
        div = {}
        for a in agents:
            if a["division"]:
                div[a["division"]] = div.get(a["division"], 0) + 1
        self.assertEqual(div, {"3.1": 3, "3.2": 4, "3.3": 4, "3.4": 3, "3.5": 8, "3.6": 6, "3.7": 14})

    def test_every_tool_is_tagged(self):
        for a in self.roster["agents"]:
            self.assertTrue(a["tools"], a["id"])
            for t in a["tools"]:
                self.assertTrue(set(t["class"].split(",")) <= {"O", "S", "L"}, (a["id"], t))
            self.assertTrue(a["success_metric"] and a["failure_signal"], a["id"])

    def test_only_orchestrator_is_live_permission(self):
        live = [a["id"] for a in self.roster["agents"] if a["permission"] == "live"]
        self.assertEqual(live, ["chief-performance-engineer"])

    def test_generated_agents_in_sync(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/build_agents.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_agent_frontmatter(self):
        for p in (ROOT / "agents").glob("*.md"):
            fm = frontmatter(p)
            self.assertEqual(fm.get("name"), p.stem)
            self.assertTrue(fm.get("description"))
            self.assertIn(fm.get("model"), {"opus", "sonnet", "haiku"})
            self.assertNotIn("[", fm.get("tools", "["))

    def test_skills_exist_and_have_frontmatter(self):
        needed = {s for a in self.roster["agents"] for s in a["harness_skills"]}
        for d in (ROOT / "skills").iterdir():
            fm = frontmatter(d / "SKILL.md")
            self.assertEqual(fm.get("name"), d.name)
            self.assertTrue(fm.get("description"))
        have = {d.name for d in (ROOT / "skills").iterdir()}
        self.assertFalse(needed - have, f"agents reference missing skills: {needed - have}")

    def test_commands_reference_real_agents(self):
        ids = {a["id"] for a in self.roster["agents"]}
        for p in (ROOT / "commands").glob("*.md"):
            self.assertTrue(frontmatter(p).get("description"), p)
            for name in re.findall(r"`([a-z0-9-]+)` agent", p.read_text()):
                self.assertIn(name, ids, f"{p.name} names unknown agent {name}")

    def test_plugin_manifest_shape(self):
        m = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        self.assertIn("version", m)
        self.assertNotIn("agents", m)   # auto-discovered; the validator rejects the field
        self.assertNotIn("hooks", m)    # hooks/hooks.json loads by convention; declaring it duplicates
        self.assertIsInstance(m["skills"], list)
        self.assertIsInstance(m["commands"], list)
        hooks = json.loads((ROOT / "hooks/hooks.json").read_text())
        for ev, entries in hooks["hooks"].items():
            for e in entries:
                for h in e["hooks"]:
                    script = re.search(r"scripts/hooks/(\w+\.py)", h["command"]).group(1)
                    self.assertTrue((ROOT / "scripts/hooks" / script).exists(), script)

    def test_schemas_are_json(self):
        for p in (ROOT / "schemas").glob("*.json"):
            json.loads(p.read_text())


if __name__ == "__main__":
    unittest.main()

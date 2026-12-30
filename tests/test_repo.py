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

    def test_team_size_and_levels(self):
        agents = self.roster["agents"]
        self.assertEqual(len(agents), 39)
        counts = {}
        for a in agents:
            counts[a["level"]] = counts.get(a["level"], 0) + 1
        self.assertEqual(counts, {"L0": 2, "L1": 1, "L2": 7, "L3": 22, "L4": 3, "L5": 4})
        div = {}
        for a in agents:
            if a["division"]:
                div[a["division"]] = div.get(a["division"], 0) + 1
        self.assertEqual(div, {"3.1": 2, "3.2": 3, "3.3": 1, "3.4": 1, "3.5": 3, "3.6": 4, "3.7": 8})
        leads = [d["id"] for d in self.roster["divisions"].values() if d.get("lead")]
        self.assertEqual(len(leads), 4)
        for k, d in self.roster["divisions"].items():
            self.assertEqual(sorted(d["members"]), sorted(a["id"] for a in agents if a["division"] == k))
            self.assertEqual(bool(d.get("lead")), len(d["members"]) >= 3, k)  # a lead only where there is something to route

    def test_every_agent_can_be_reached(self):
        """No agent may exist that nothing calls: a command, a skill, a hand-written rule or a division must name it."""
        text = "".join(p.read_text() for pat in ("commands/*.md", "skills/*/SKILL.md", "rules/aiperf/*.md")
                       for p in ROOT.glob(pat) if p.name != "agents.md")
        text += (ROOT / "scripts/aiperf/nextstep.py").read_text()
        members = {m for d in self.roster["divisions"].values() for m in d["members"]}
        for a in self.roster["agents"]:
            named = re.search(r"[`:\"/]" + re.escape(a["id"]) + r"[`\".]", text)
            self.assertTrue(named or a["id"] in members, f"{a['id']} is not named by any command, skill, rule or division")

    def test_every_tool_is_a_real_command_or_file(self):
        banned = ("simulator", "ROI model", "template library", "renderer", "chart generator", "indexed book", "forecasts",
                  "control interface", "Knowledge Base", "Measurement Lab", "Experiment Sandbox", " agent")
        for a in self.roster["agents"]:
            for t in a["tools"]:
                self.assertTrue(t.get("cmd") or t.get("file"), (a["id"], t["name"]))
                self.assertFalse(any(b in t["name"] for b in banned), (a["id"], t["name"]))

    def test_docs_state_the_real_counts(self):
        n_agents = len(self.roster["agents"])
        n_leads = sum(1 for d in self.roster["divisions"].values() if d.get("lead"))
        n_skills = len(list((ROOT / "skills").iterdir()))
        n_commands = len(list((ROOT / "commands").glob("*.md")))
        n_rules = len(list((ROOT / "rules/aiperf").glob("*.md")))
        n_hooks = len([p for p in (ROOT / "scripts/hooks").glob("*.py") if not p.name.startswith("_")])
        readme = (ROOT / "docs/REFERENCE.md").read_text()
        for needle in (f"{n_agents} agents", f"{n_leads} division leads", f"{n_skills} skills", f"{n_commands} commands",
                       f"{n_rules} rule files", f"{n_hooks} hook scripts"):
            self.assertIn(needle, readme, f"docs/REFERENCE.md should say '{needle}'")
        desc = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())["description"]
        for needle in (f"{n_agents} agents", f"{n_skills} skills", f"{n_commands} commands"):
            self.assertIn(needle, desc)

    def test_every_roadmap_task_is_complete(self):
        """A task needs a priority, one of the six statuses, dependencies, acceptance criteria, tests and open issues."""
        text = (ROOT / "docs/ROADMAP.md").read_text()
        statuses = "Not started|In progress|Implemented|Tested|Validated on real hardware|Blocked"
        tasks = re.findall(r"^### ([A-Z]+-\d+) .*\n((?:- .*\n)+)", text, re.M)
        ids = [t for t, _ in tasks]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), len(re.findall(r"^### ", text, re.M)))
        for tid, body in tasks:
            self.assertRegex(body, rf"\*\*Priority:\*\* P[0-2]\. \*\*Status:\*\* (?:{statuses})(?: \([^)]+\))?\. \*\*Depends on:\*\* ", tid)
            for field in ("Accept", "Tests", "Open"):
                self.assertIn(f"- **{field}:** ", body, tid)
        audit = (ROOT / "docs/AUDIT.md").read_text()
        for ref in set(re.findall(r"\b(?:VAL|SAFE|COR|REL|OBS|REAL|PROD)-\d+", text + audit)):
            self.assertIn(ref, ids, f"{ref} is named but is not a task")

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
        self.assertEqual([p.name for p in (ROOT / "agents").glob("*.md")], ["specialist.md"])  # the only one that every session pays for
        for p in [*(ROOT / "roles").glob("*.md"), ROOT / "agents/specialist.md"]:
            fm = frontmatter(p)
            self.assertEqual(fm.get("name"), p.stem)
            self.assertTrue(fm.get("description"))
            self.assertIn(fm.get("model"), {"opus", "sonnet", "haiku", "inherit"})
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

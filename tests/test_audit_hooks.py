"""Audit invariant HOOKS: every hook is registered the same way by the plugin and the manual installer, on an event and tool
name the client really sends, runs from a file that exists, and a gate that fails refuses. The client's event and tool names
come from payloads recorded with Claude Code 2.1.358 (tests/fixtures/hooks/ and tests/client/)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, Project, hook

FIX = Path(__file__).resolve().parent / "fixtures" / "hooks" / "claude-2.1.358"
# Seen from the client in the recorded session (all hook events it sent), plus the edit tools of its tool list and PostToolUseFailure, read in that client's own hook list.
CLIENT_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure", "SubagentStart", "SubagentStop", "Stop", "UserPromptSubmit", "SessionStart"}
CLIENT_TOOLS = {"Agent", "Task", "Bash", "Skill", "PowerShell", "Write", "Edit", "MultiEdit", "NotebookEdit"}  # Task: the Agent tool's older name
GATES = {"pre_bash.py", "pre_edit.py", "pre_agent.py", "pre_other.py"}
# Tool names as public MCP servers give them, and whether the gate for other writers must see them.
MCP_TOOLS = {"mcp__filesystem__write_file": True, "mcp__filesystem__edit_file": True, "mcp__filesystem__move_file": True, "mcp__serena__replace_symbol_body": True,
             "mcp__plugin_x_y__executeCommand": True, "mcp__shell__run": True, "mcp__filesystem__read_text_file": False, "mcp__docs__search": False}
# What must stay wired, by the invariant it serves: removing one of these is a regression even if every other test passes.
REQUIRED = {("PreToolUse", "Bash", "pre_bash.py"), ("PreToolUse", "Write", "pre_edit.py"), ("PreToolUse", "Edit", "pre_edit.py"),
            ("PreToolUse", "MultiEdit", "pre_edit.py"), ("PreToolUse", "PowerShell", "pre_other.py"), ("PreToolUse", "mcp", "pre_other.py"), ("PreToolUse", "Agent", "pre_agent.py"), ("PreToolUse", "Task", "pre_agent.py"),
            ("PostToolUse", "Write", "post_write.py"), ("PostToolUse", "Agent", "post_agent.py"), ("PostToolUse", "Bash", "post_bash.py"), ("SubagentStart", "*", "subagent.py"),
            ("SubagentStop", "*", "subagent.py"), ("Stop", "*", "stop_gate.py"), ("SessionStart", "*", "session_start.py"),
            ("UserPromptSubmit", "*", "prompt_submit.py")}


def triples(hooks: dict) -> set:
    out = set()
    for event, entries in hooks.items():
        for e in entries:
            matcher = e.get("matcher") or "*"
            tools = ["mcp"] if matcher.startswith("^mcp__") else matcher.split("|")
            for h in e["hooks"]:
                script = re.search(r"scripts/hooks/(\w+\.py)", h["command"]).group(1)
                out |= {(event, t, script) for t in tools}
    return out


def plugin() -> dict:
    return json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]


def installed() -> dict:
    with tempfile.TemporaryDirectory() as t:
        subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--target", "project"], cwd=t, check=True, capture_output=True)
        return json.loads((Path(t) / ".claude/settings.json").read_text())["hooks"]


class RegistrationTest(unittest.TestCase):
    def test_required_hooks_are_registered_by_the_plugin_and_the_installer(self):
        for name, hooks in (("plugin", plugin()), ("installer", installed())):
            missing = REQUIRED - triples(hooks)
            self.assertFalse(missing, f"{name}: these hooks are no longer registered: {sorted(missing)}")

    def test_plugin_and_installer_register_the_same_hooks(self):
        self.assertEqual(triples(plugin()), triples(installed()))

    def test_every_event_and_tool_is_one_the_client_sends(self):
        for event, tool, script in triples(plugin()):
            self.assertIn(event, CLIENT_EVENTS, f"{script}: the client sends no event {event}")
            if tool not in ("*", "mcp"):
                self.assertIn(tool, CLIENT_TOOLS, f"{script}: no client tool is named {tool}")

    def test_tools_of_mcp_servers_that_write_reach_the_gate(self):
        both = [e["matcher"] for h in (plugin(), installed()) for e in h["PreToolUse"] if e["matcher"].startswith("^mcp__")]
        self.assertEqual((len(both), len(set(both))), (2, 1))
        self.assertEqual({t: bool(re.search(both[0], t)) for t in MCP_TOOLS}, MCP_TOOLS)

    def test_every_registered_script_exists_and_every_script_is_registered(self):
        scripts = {s for _, _, s in triples(plugin())}
        on_disk = {p.name for p in (ROOT / "scripts/hooks").glob("*.py") if not p.name.startswith("_")}
        self.assertEqual(scripts, on_disk, "a hook file that nothing runs, or a registration that runs no file")

    def test_only_gates_refuse_on_failure_and_every_gate_does(self):
        for name, hooks in (("plugin", plugin()), ("installer", installed())):
            for event, entries in hooks.items():
                for h in (h for e in entries for h in e["hooks"]):
                    script = re.search(r"scripts/hooks/(\w+\.py)", h["command"]).group(1)
                    self.assertEqual(h.get("onFailure") == "block", script in GATES, f"{name} {event} {script}")
                    self.assertEqual(event == "PreToolUse", script in GATES, f"{name}: {script} on {event}")

    def test_the_recorded_payloads_still_match_the_events(self):
        names = set()
        for f in FIX.glob("*.jsonl"):
            for line in f.read_text().splitlines():
                d = json.loads(line)
                names.add(d["hook_event_name"])
                if d["hook_event_name"] == "SubagentStop" and f.stem == "agent_answers":
                    self.assertIn("last_assistant_message", d, "the finish hook reads the answer from this field")
                if d["hook_event_name"] == "SubagentStop" and f.stem == "agent_empty":
                    self.assertFalse(d.get("last_assistant_message"), "recorded: an agent with nothing to say sends no message")
                self.assertFalse(f.stem == "agent_model_error" and d["hook_event_name"] == "SubagentStop",
                                 "recorded: an agent whose model call failed sends no SubagentStop")
                if d["hook_event_name"] == "PostToolUse":
                    self.assertEqual(d["tool_response"]["status"], "async_launched",
                                     "recorded: the Agent tool returns at launch, so its PostToolUse proves no finish")
        self.assertTrue({"PreToolUse", "PostToolUse", "SubagentStart", "SubagentStop"} <= names)


class FailureTest(unittest.TestCase):
    """Failure injection on each hook: a gate that cannot decide refuses, a recorder that cannot record never blocks work."""

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def raw(self, script, text):
        return subprocess.run([sys.executable, str(ROOT / "scripts/hooks" / script)], input=text, capture_output=True, text=True)

    def test_every_gate_refuses_input_it_cannot_read(self):
        for g in sorted(GATES):
            self.assertEqual(self.raw(g, "{not json").returncode, 2, g)

    def test_every_gate_refuses_when_the_mission_file_is_damaged(self):
        (self.p.perf / "mission.json").write_text('{"status": "act')
        payloads = {"pre_bash.py": {"tool_input": {"command": "kubectl apply -f x.yaml"}},
                    "pre_edit.py": {"tool_input": {"file_path": str(self.p.dir / "train.py")}},
                    "pre_agent.py": {"tool_input": {"subagent_type": "aiperf:diagnosis"}},
                    "pre_other.py": {"tool_name": "mcp__filesystem__write_file", "tool_input": {"path": str(self.p.dir / "train.py"), "content": "x"}}}
        for g, d in payloads.items():
            self.assertEqual(hook(g, dict(d, cwd=str(self.p.dir))).returncode, 2, g)

    def test_recorders_never_block_on_bad_input(self):
        for s in ("post_agent.py", "subagent.py", "session_start.py", "prompt_submit.py"):
            r = self.raw(s, "{not json")
            self.assertEqual(r.returncode, 0, f"{s}: {r.stderr}")

    def test_a_recorder_that_cannot_record_leaves_no_evidence(self):
        """If subagent.py fails, no finish is recorded, so the verdict refuses: the failure is closed at the gate that counts."""
        (self.p.perf / "delegations.jsonl").write_text("")
        self.raw("subagent.py", "{not json")
        self.assertEqual((self.p.perf / "delegations.jsonl").read_text(), "")

    def test_hooks_off_is_the_users_switch_and_says_so(self):
        text = (ROOT / "scripts/hooks/_common.py").read_text()
        self.assertIn("AIPERF_HOOKS=off", text)
        self.assertIn("Only they can switch the hooks off", text, "a gate's failure message tells Claude the switch is the user's")


if __name__ == "__main__":
    unittest.main()

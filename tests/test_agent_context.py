"""What an agent actually receives. Agents once named skill files they could not open: no Skill tool, no skill text, no path.

The static checks run everywhere. The live check starts Claude Code with the plugin against a local stand-in for the model
API and reads the request the subagent makes; it needs a supported Claude Code client. No model is called.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from helpers import ROOT

VAR = "${CLAUDE_PLUGIN_ROOT}"


def head(path):
    return path.read_text().split("\n---\n", 1)[0]


class TestAgentFiles(unittest.TestCase):
    def test_every_agent_reads_its_skills_with_one_command_and_no_session_pays_for_the_list(self):
        roster = json.loads((ROOT / "spec/roster.json").read_text())
        want = {a["id"]: a["harness_skills"] for a in roster["agents"]}
        for p in (ROOT / "roles").glob("*.md"):
            listed = re.search(r'scripts/perfctl\.py" skill ([\w -]+)`', p.read_text()).group(1).split()
            self.assertEqual(listed, want.get(p.stem, listed), p.stem)
            self.assertTrue(all((ROOT / "skills" / s / "SKILL.md").exists() for s in listed), p.stem)
            self.assertIn("Bash", re.search(r"^tools: (.*)$", head(p), re.M).group(1).split(", "), p.stem)
        for p in [*(ROOT / "skills").glob("*/SKILL.md"), *(ROOT / "commands").glob("*.md")]:
            self.assertEqual("disable-model-invocation: true" in head(p), p.name != "perf.md", p)

    def test_harness_files_are_named_by_a_path_that_exists_for_the_user(self):
        """`rules/x` or `schemas/x` alone points into the user's project."""
        files = [p for d in ("agents", "roles", "commands", "rules", "skills") for p in (ROOT / d).rglob("*.md")]
        for p in files:
            text = p.read_text()
            self.assertNotIn("<harness>", text, p)
            for path in re.findall(re.escape(VAR) + r"/([\w./-]+)", text):
                self.assertTrue((ROOT / path.rstrip(".")).exists(), f"{p}: {path}")
            for bare in re.findall(r"`((?:rules/aiperf|schemas|skills)/[\w./-]+)`", text):
                self.fail(f"{p}: `{bare}` needs {VAR}/ in front")

    def test_manual_install_fills_in_the_path(self):
        with tempfile.TemporaryDirectory() as t:
            env = dict(os.environ, HOME=t)
            proj = Path(t) / "proj"
            proj.mkdir()
            subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--project-dir", str(proj)], env=env, check=True, capture_output=True)
            cdir = proj.resolve() / ".claude"
            self.assertEqual([p.name for p in (cdir / "rules").rglob("*.md")], ["always.md"])  # rules/ is loaded into every request
            settings = json.loads((cdir / "settings.json").read_text())
            self.assertEqual(settings["skillOverrides"]["symptom-tables"], "name-only")
            self.assertTrue((cdir / "aiperf/rules/aiperf/agents.md").exists())
            self.assertIn("`intake`", (cdir / "commands/perf-mission.md").read_text())  # no plugin prefix here
            self.assertNotIn("aiperf:", (cdir / "commands/perf-mission.md").read_text())
            named = set()
            for p in cdir.rglob("*.md"):
                text = p.read_text()
                self.assertNotIn(VAR, text, p)
                named |= set(re.findall(re.escape(str(cdir / "aiperf")) + r"/[\w./-]+", text))
            self.assertTrue(named)
            for path in named:
                self.assertTrue(Path(path.rstrip(".")).exists(), path)


class Api(BaseHTTPRequestHandler):
    """Answers the main session with one Agent call and everything else with a word."""
    seen: list = []
    agent = "aiperf:specialist"
    call: tuple | None = None  # another tool to call once instead, and its input

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        self.send_response(200)
        if "count_tokens" in self.path:
            self.end_headers()
            self.wfile.write(b'{"input_tokens": 1}')
            return
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.seen.append(body)
        text = json.dumps(body.get("system")) + json.dumps(body.get("messages"))
        tools = [t.get("name") for t in body.get("tools") or []]
        agent = next((t for t in ("Agent", "Task") if t in tools), None)
        if self.call:
            agent = self.call[0] if self.call[0] in tools else None
        call = agent and "Level 2, method engine" not in text and '"tool_result"' not in text

        def event(kind, **d):
            self.wfile.write(f"event: {kind}\ndata: {json.dumps(dict(d, type=kind))}\n\n".encode())
        event("message_start", message={"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None,
                                        "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
        if call:
            event("content_block_start", index=0, content_block={"type": "tool_use", "id": "toolu_1", "name": agent, "input": {}})
            event("content_block_delta", index=0, delta={"type": "input_json_delta", "partial_json": json.dumps(
                self.call[1] if self.call else {"subagent_type": self.agent, "description": "d", "prompt": "diagnosis: why is it slow?", "run_in_background": False})})
        else:
            event("content_block_start", index=0, content_block={"type": "text", "text": ""})
            event("content_block_delta", index=0, delta={"type": "text_delta", "text": "ok"})
        event("content_block_stop", index=0)
        event("message_delta", delta={"stop_reason": "tool_use" if call else "end_turn", "stop_sequence": None}, usage={"output_tokens": 1})
        event("message_stop")


def client_env(home, port):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "AIPERF"))}
    env.update(HOME=home, ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}", ANTHROPIC_API_KEY="none", NO_PROXY="127.0.0.1",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    r = subprocess.run(["claude", "--version"], cwd=home, env=env, capture_output=True, text=True, timeout=15)
    if r.returncode:
        raise unittest.SkipTest(f"Claude Code cannot start: {r.stderr.strip()[:160]}")
    version = re.match(r"(\d+)\.(\d+)\.(\d+)", r.stdout)
    if version and tuple(map(int, version.groups())) < (2, 1, 295):
        raise unittest.SkipTest(f"Claude Code 2.1.295+ required, found {version[0]}")
    return env


@unittest.skipUnless(shutil.which("claude"), "Claude Code is not installed")
class TestLiveContext(unittest.TestCase):
    def test_a_subagent_receives_its_playbook_and_paths(self):
        Api.seen = []
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as t:
                env = client_env(t, srv.server_port)
                go = lambda cwd, *more: subprocess.run(["claude", "-p", "make this faster", *more], cwd=cwd, env=env, stdin=subprocess.DEVNULL,  # noqa: E731
                                                       capture_output=True, timeout=90, check=True)
                go(t, "--plugin-dir", str(ROOT))
                plugin, Api.seen = Api.seen, []
                proj = Path(t) / "proj"
                proj.mkdir()
                subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--project-dir", str(proj)], env=env, check=True, capture_output=True)
                Api.agent = "specialist"
                go(proj)
                manual, Api.seen = Api.seen, plugin
        finally:
            Api.agent = "aiperf:specialist"
            srv.shutdown()
            srv.server_close()
        added = next(json.dumps(b["messages"]) for b in manual if "This reads as a performance request" in json.dumps(b.get("messages")))
        self.assertNotIn("one change per contract", added.lower())  # the team's procedure is not in a session that does not use it
        self.assertNotIn("Regime table", added)
        self.assertNotIn("amdahl-prioritization: ", added)  # no session pays for the list of skills
        main = next(b for b in Api.seen if "This reads as a performance request" in json.dumps(b.get("messages")))
        self.assertIn("aiperf:perf: ", json.dumps(main["messages"]))  # the skill the note names is one Claude can call
        sub = [b for b in Api.seen if "of the AIPERF team" in json.dumps(b.get("system"))]
        self.assertTrue(sub, "the agent was never started")
        text = json.dumps(sub[0]["system"]) + json.dumps(sub[0]["messages"])
        self.assertRegex(text, r"perfctl\.py\\+\" agent <that name>")
        self.assertIn("diagnosis: why is it slow?", text)
        role = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), "agent", "diagnosis"], capture_output=True, text=True).stdout
        self.assertRegex(role, r"perfctl\.py\" skill [\w -]*regime-diagnosis")
        self.assertNotIn(VAR, role)
        self.assertIn(str(ROOT / "scripts/perfctl.py"), text)
        self.assertNotIn(VAR, text)
        self.assertIn("Bash", [t["name"] for t in sub[0]["tools"]])


if __name__ == "__main__":
    unittest.main()

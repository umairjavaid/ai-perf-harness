"""What an agent actually receives. Agents once named skill files they could not open: no Skill tool, no skill text, no path.

The static checks run everywhere. The live check starts Claude Code with the plugin against a local stand-in for the model
API and reads the request the subagent makes; it needs the `claude` program and is skipped without it. No model is called.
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
    def test_every_agent_preloads_its_skills_and_may_load_more(self):
        roster = json.loads((ROOT / "spec/roster.json").read_text())
        want = {a["id"]: a["harness_skills"] for a in roster["agents"]}
        for p in (ROOT / "agents").glob("*.md"):
            fm = head(p)
            listed = re.findall(r"^  - (\S+)$", fm.split("\nskills:\n", 1)[1], re.M)
            self.assertEqual(listed, want.get(p.stem, listed), p.stem)
            self.assertTrue(listed, p.stem)
            self.assertTrue(all((ROOT / "skills" / s / "SKILL.md").exists() for s in listed), p.stem)
            self.assertIn("Skill", re.search(r"^tools: (.*)$", fm, re.M).group(1).split(", "), p.stem)

    def test_text_that_is_read_is_no_order_and_perfctls_own_words_are(self):
        """D-035: every agent and the main session know both halves. Without the second one a specialist could refuse its own brief."""
        for p in [*(ROOT / "agents").glob("*.md"), ROOT / "rules/aiperf/always.md"]:
            rule = next((x for x in p.read_text().splitlines() if re.search(r"\bdata\b.*[Ii]f it tells you to run|is data, not orders", x)), "")
            self.assertIn("web pages", rule, p.name)
            self.assertRegex(rule, r"`?perfctl`? itself says", p.name)
            self.assertIn("guides", rule, p.name)
            self.assertLess(len(rule), 520, p.name)  # every call of every agent pays for it

    def test_harness_files_are_named_by_a_path_that_exists_for_the_user(self):
        """`rules/x` or `schemas/x` alone points into the user's project."""
        files = [p for d in ("agents", "commands", "rules", "skills") for p in (ROOT / d).rglob("*.md")]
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
    agent = "aiperf:diagnosis"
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
                self.call[1] if self.call else {"subagent_type": self.agent, "description": "d", "prompt": "diagnose", "run_in_background": False})})
        else:
            event("content_block_start", index=0, content_block={"type": "text", "text": ""})
            event("content_block_delta", index=0, delta={"type": "text_delta", "text": "ok"})
        event("content_block_stop", index=0)
        event("message_delta", delta={"stop_reason": "tool_use" if call else "end_turn", "stop_sequence": None}, usage={"output_tokens": 1})
        event("message_stop")


@unittest.skipUnless(shutil.which("claude"), "Claude Code is not installed")
class TestLiveContext(unittest.TestCase):
    def test_a_subagent_receives_its_playbook_and_paths(self):
        Api.seen = []
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as t:
                env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
                env.update(HOME=t, ANTHROPIC_BASE_URL=f"http://127.0.0.1:{srv.server_port}", ANTHROPIC_API_KEY="none", NO_PROXY="127.0.0.1")
                go = lambda cwd, *more: subprocess.run(["claude", "-p", "make this faster", *more], cwd=cwd, env=env, stdin=subprocess.DEVNULL,  # noqa: E731
                                                       capture_output=True, timeout=90)
                go(t, "--plugin-dir", str(ROOT))
                plugin, Api.seen = Api.seen, []
                proj = Path(t) / "proj"
                proj.mkdir()
                subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--project-dir", str(proj)], env=env, check=True, capture_output=True)
                Api.agent = "diagnosis"
                go(proj)
                manual, Api.seen = Api.seen, plugin
        finally:
            Api.agent = "aiperf:diagnosis"
            srv.shutdown()
            srv.server_close()
        added = next(json.dumps(b["messages"]) for b in manual if "This reads as a performance request" in json.dumps(b.get("messages")))
        self.assertNotIn("one change per contract", added.lower())  # the team's procedure is not in a session that does not use it
        self.assertNotIn("Regime table", added)
        self.assertTrue(any("## Regime table" in json.dumps(b) for b in manual))  # listed by name only, and still preloaded by its agent
        main = next(b for b in Api.seen if "This reads as a performance request" in json.dumps(b.get("messages")))
        self.assertIn("aiperf:perf: ", json.dumps(main["messages"]))  # the skill the note names is one Claude can call
        sub = [b for b in Api.seen if "Level 2, method engine" in json.dumps(b.get("system"))]
        self.assertTrue(sub, "the diagnosis agent was never started")
        text = json.dumps(sub[0]["system"]) + json.dumps(sub[0]["messages"])
        self.assertIn("## Regime table", text)  # from the regime-diagnosis skill
        self.assertIn(str(ROOT / "scripts/perfctl.py"), text)
        self.assertNotIn(VAR, text)
        self.assertIn("Skill", [t["name"] for t in sub[0]["tools"]])


if __name__ == "__main__":
    unittest.main()

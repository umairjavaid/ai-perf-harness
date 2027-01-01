"""Project-local Codex and Cursor installation, and the safety check that it registers in both clients."""
import contextlib
import errno
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

spec = importlib.util.spec_from_file_location("install_client", ROOT / "scripts/install_client.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
CONFIRM = "python3 .aiperf/runtime/scripts/perfctl.py confirm-slo --by umair"


class Installed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()

    def read(self, rel):
        return (self.project / rel).read_text()

    def files(self):
        return sorted(str(p.relative_to(self.project)) for p in self.project.rglob("*") if p.is_file())

    def perfctl(self, *args):
        return subprocess.run([sys.executable, ".aiperf/runtime/scripts/perfctl.py", *args], cwd=self.project, capture_output=True, text=True)


class ClientInstallTest(Installed):
    def test_both_clients_and_shared_runtime(self):
        (self.project / "AGENTS.md").write_text("# Project\n\nKeep this.\n")
        installer.update(self.project, "both")
        state = json.loads(self.read(installer.STATE))
        self.assertEqual(state["clients"], ["codex", "cursor"])
        self.assertNotIn("writing", state)
        self.assertTrue((self.project / ".agents/skills/aiperf-perf/SKILL.md").is_file())
        self.assertTrue((self.project / ".cursor/agents/aiperf-specialist.md").is_file())
        agent = self.read(".codex/agents/aiperf_specialist.toml")
        self.assertIn('name = "aiperf_specialist"', agent)
        try:
            import tomllib
        except ImportError:
            pass
        else:
            self.assertIn("developer_instructions", tomllib.loads(agent))
        self.assertEqual(self.perfctl("--version").returncode, 0)
        before = self.files()
        installer.update(self.project, "both")  # idempotent
        self.assertEqual([f for f in self.files() if "__pycache__" not in f], [f for f in before if "__pycache__" not in f])
        installer.update(self.project, "codex", uninstall=True)
        self.assertFalse((self.project / ".codex/agents/aiperf_specialist.toml").exists())
        self.assertFalse((self.project / ".codex/hooks.json").exists())
        self.assertTrue((self.project / ".cursor/agents/aiperf-specialist.md").exists())
        self.assertTrue((self.project / ".cursor/hooks.json").exists())
        installer.update(self.project, "cursor", uninstall=True)
        self.assertEqual(self.read("AGENTS.md"), "# Project\n\nKeep this.\n")
        self.assertEqual([f for f in self.files() if "__pycache__" not in f], ["AGENTS.md"])

    def test_every_role_of_the_roster_answers(self):
        """PR 66 copied agents/ from before the roles moved to roles/, so no specialist could load its role."""
        installer.update(self.project, "both")
        roles = [a["id"] for a in json.loads((ROOT / "spec/roster.json").read_text())["agents"]]
        self.assertGreater(len(roles), 30)
        for role in roles:
            self.assertTrue((self.project / f".aiperf/runtime/roles/{role}.md").is_file(), role)
        r = self.perfctl("agent", "diagnosis")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(len(r.stdout), 2000)
        self.assertNotIn("CLAUDE_PLUGIN_ROOT", r.stdout)

    def test_perfctl_finds_all_that_it_reads_by_path(self):
        installer.update(self.project, "codex")
        for args in (["how"], ["skill", "top-down-profiling"], ["scenario", "slow-kernel"], ["agent", "verification"]):
            here = self.perfctl(*args)
            there = subprocess.run([sys.executable, str(ROOT / "scripts/perfctl.py"), *args], cwd=self.project, capture_output=True, text=True)
            self.assertEqual((here.returncode, len(here.stdout.splitlines())), (0, len(there.stdout.splitlines())), args)

    def test_the_entry_leads_to_the_light_route_only(self):
        """PR 66 promised the light route and sent the agent to the full-team loop."""
        installer.update(self.project, "both")
        entry = self.read(".agents/skills/aiperf-perf/SKILL.md")
        self.assertIn("perfctl how", entry)
        for text in (entry, self.read("AGENTS.md"), self.read(".cursor/rules/aiperf.mdc"), self.read(".cursor/commands/perf.md")):
            for name in installer.TEAM_ONLY:
                self.assertNotIn(name, text)
        offered = {p.name for p in (self.project / ".agents/skills").iterdir()}
        self.assertFalse(offered & {"aiperf-" + n for n in installer.TEAM_ONLY})
        self.assertTrue(installer.TEAM_ONLY <= {p.name for p in (ROOT / "skills").iterdir()})
        for command in re.findall(r"`perfctl ([a-z-]+)", entry):
            self.assertEqual(self.perfctl(command, "--help").returncode, 0, command)

    def test_conflicts_are_preserved(self):
        skill = self.project / ".agents/skills/aiperf-perf/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("existing")
        with self.assertRaises(ValueError):
            installer.update(self.project, "codex")
        self.assertEqual(skill.read_text(), "existing")
        self.assertEqual(self.files(), [".agents/skills/aiperf-perf/SKILL.md"])

    def test_modified_files_are_kept_on_uninstall(self):
        installer.update(self.project, "codex")
        agent = self.project / ".codex/agents/aiperf_specialist.toml"
        agent.write_text("my edits")
        with self.assertRaises(ValueError):
            installer.update(self.project, "codex")
        warnings = installer.update(self.project, "codex", uninstall=True)
        self.assertEqual(agent.read_text(), "my edits")
        self.assertTrue(warnings)


class CutShortTest(Installed):
    """A full disk or a stop halfway: the same command goes on from there, and an uninstall takes everything away."""

    def stop_at(self, n, *args, **kw):
        real, seen = os.replace, [0]

        def replace(a, b):
            seen[0] += 1
            if seen[0] == n:
                raise OSError(28, "No space left on device")
            return real(a, b)
        with mock.patch.object(installer.os, "replace", replace), self.assertRaises(OSError):
            installer.update(self.project, *args, **kw)

    def steps(self):
        """How many files a whole install writes."""
        with tempfile.TemporaryDirectory() as t, mock.patch.object(installer.os, "replace", side_effect=os.replace) as r:
            installer.update(Path(t), "both")
            return r.call_count

    def test_an_install_can_be_repeated_or_removed(self):
        last = self.steps()
        for n in (1, 2, 50, last - 3, last - 2, last - 1, last):
            for again in ("install", "uninstall"):
                with self.subTest(stopped_at=n, then=again):
                    (self.project / "AGENTS.md").write_text("mine\n")
                    self.stop_at(n, "both")
                    self.assertFalse([f for f in self.files() if f.endswith(".aiperf-new")])
                    if again == "install":
                        installer.update(self.project, "both")
                        self.assertNotIn("writing", json.loads(self.read(installer.STATE)))
                        self.assertEqual(self.perfctl("--version").returncode, 0)
                    installer.update(self.project, "both", uninstall=True)
                    self.assertEqual([f for f in self.files() if "__pycache__" not in f], ["AGENTS.md"])
                    self.assertEqual(self.read("AGENTS.md"), "mine\n")

    def test_an_update_can_be_repeated(self):
        installer.update(self.project, "cursor")
        real = installer.plan
        newer = lambda clients: {k: v + b"\n# newer\n" if k.endswith((".md", ".py")) else v for k, v in real(clients).items()}
        with mock.patch.object(installer, "plan", newer):
            self.stop_at(40, "cursor")
            installer.update(self.project, "cursor")
        self.assertTrue(self.read(".agents/skills/aiperf-perf/SKILL.md").endswith("# newer\n"))
        installer.update(self.project, "cursor", uninstall=True)
        self.assertEqual([f for f in self.files() if "__pycache__" not in f], [])

    def test_a_file_changed_after_the_stop_is_still_the_users(self):
        self.stop_at(50, "codex")
        mine = next(p for p in self.project.rglob("*.py") if ".aiperf/runtime" in str(p))
        mine.write_text("my edits")
        with self.assertRaises(ValueError):
            installer.update(self.project, "codex")
        installer.update(self.project, "codex", uninstall=True)
        self.assertEqual(mine.read_text(), "my edits")


class SandboxTest(Installed):
    """Codex lets a command write in the project and /tmp only. `start` and `close` stopped there on the shared folder ~/.aiperf (seen in Codex 0.180.0)."""

    def test_the_mission_goes_on_without_the_shared_folder(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from aiperf import memory, nudge
        from aiperf.state import Mission
        m = Mission(self.project / ".perf")
        full = OSError(errno.EROFS, "Read-only file system")
        with mock.patch.dict(os.environ, {"AIPERF_MEMORY_DIR": str(self.project / "store")}):
            nudge.guide_opened(m, "slow-kernel")
            with mock.patch.object(Path, "unlink", side_effect=full):
                self.assertEqual(nudge.guide_before(m), "slow-kernel")
            with mock.patch.object(memory, "_alone", side_effect=full), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(memory.promote(m)["added"], 0)
            self.assertIn("cannot be written", said.getvalue())
            with mock.patch.object(memory, "_alone", side_effect=OSError(errno.ENOSPC, "No space left")), self.assertRaises(OSError):
                memory.promote(m)


class HooksFileTest(Installed):
    def test_the_users_own_hooks_stay(self):
        mine = {"codex": {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}], "Stop": []}},
                "cursor": {"version": 1, "hooks": {"beforeShellExecution": [{"command": "mine"}], "stop": [{"command": "other"}]}}}
        for client, doc in mine.items():
            path = self.project / installer.HOOKS[client]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc))
        installer.update(self.project, "both")
        installer.update(self.project, "both")
        for client in mine:
            text = self.read(installer.HOOKS[client])
            self.assertIn('"mine"', text)
            self.assertEqual(text.count(f"{installer.GATE}\\\" {client}"), len(installer.hook_entries(client)))
        installer.update(self.project, "both", uninstall=True)
        for client, doc in mine.items():
            self.assertEqual(json.loads(self.read(installer.HOOKS[client])), doc)

    def test_a_broken_hooks_file_stops_the_install_before_it_writes(self):
        path = self.project / ".cursor/hooks.json"
        path.parent.mkdir()
        for text in ("{ // comment\n}", "[]", '{"hooks": []}'):
            path.write_text(text)
            with self.assertRaises(ValueError) as e:
                installer.update(self.project, "cursor")
            self.assertIn(".cursor/hooks.json", str(e.exception))
            self.assertEqual(self.files(), [".cursor/hooks.json"])


class GateTest(Installed):
    """The registered commands, run as the clients run them. The payloads of Codex are those that Codex 0.180.0 sent; those of Cursor follow its documentation."""

    def setUp(self):
        super().setUp()
        installer.update(self.project, "both")
        (self.project / "run.py").write_text("print(42)\n")
        self.outside = tempfile.TemporaryDirectory()
        self.addCleanup(self.outside.cleanup)

    def mission(self, measured=False):
        for args in (["start", "faster", "--run", "python3 run.py", "--output", "-", "--keep", "prints 42", "--device", "cpu"], ["measure"])[:1 + measured]:
            r = self.perfctl(*args)
            self.assertEqual(r.returncode, 0, r.stderr)

    def fire(self, client, event, data, cwd=None, env=None):
        entry = json.loads(self.read(installer.HOOKS[client]))["hooks"][event][0]
        command = entry["hooks"][0]["command"] if client == "codex" else entry["command"]
        e = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ATTENDED", "AIPERF_UNATTENDED", "PERF_DIR")}
        return subprocess.run(["sh", "-c", command], input=json.dumps(dict(data, hook_event_name=event)), cwd=cwd or self.project, env={**e, **(env or {})},
                              capture_output=True, text=True)

    def codex(self, command, tool="Bash", cwd=None, mode="default", **kw):
        return self.fire("codex", "PreToolUse", {"session_id": "s", "cwd": str(cwd or self.project), "permission_mode": mode, "tool_name": tool,
                                                 "tool_input": {"command": command} if isinstance(command, str) else command}, **kw)

    def cursor(self, command, cwd=None):
        return self.fire("cursor", "beforeShellExecution", {"conversation_id": "s", "command": command, "cwd": str(cwd or self.project)})

    def edit(self, tool, ti):
        return self.fire("cursor", "preToolUse", {"conversation_id": "s", "tool_name": tool, "tool_input": ti, "cwd": str(self.project)})

    def both(self, command, code):
        for name, run in (("codex", self.codex), ("cursor", self.cursor)):
            r = run(command)
            self.assertEqual(r.returncode, code, f"{name}: {command}: {r.stdout}{r.stderr}")
            if code and name == "cursor":
                self.assertEqual(json.loads(r.stdout)["permission"], "deny")
            if not code:
                self.assertEqual(r.stdout, "", "a silent pass leaves the client's own question to the user in place")

    def test_the_same_commands_are_refused_as_in_claude_code(self):
        self.mission()
        for command in (CONFIRM, "sudo nvidia-smi -r", "kubectl delete deployment api", "vllm serve some/model", "echo '{}' > .perf/baseline.json"):
            self.both(command, 2)
        for command in ("ls -la", "git status", "python3 .aiperf/runtime/scripts/perfctl.py next", "python3 .aiperf/runtime/scripts/perfctl.py measure"):
            self.both(command, 0)

    def test_a_command_in_another_folder_still_belongs_to_the_mission(self):
        self.both("kubectl delete deployment api", 0)  # as in Claude Code: the live gate holds while a mission is open
        self.mission()
        self.assertEqual(self.codex("kubectl delete deployment api", cwd=self.outside.name).returncode, 2)
        self.assertEqual(self.cursor("kubectl delete deployment api", cwd=self.outside.name).returncode, 2)

    def test_it_works_from_a_folder_below(self):
        sub = self.project / "a" / "b"
        sub.mkdir(parents=True)
        self.assertEqual(self.fire("codex", "PreToolUse", {"cwd": str(sub), "tool_name": "Bash", "tool_input": {"command": "sudo reboot"}}, cwd=sub).returncode, 2)

    def test_nothing_runs_unattended_in_codex(self):
        r = self.codex("python3 .aiperf/runtime/scripts/perfctl.py measure", mode="bypassPermissions")
        self.assertEqual(r.returncode, 2)
        self.assertIn("/permissions", r.stderr)
        self.assertNotIn("Shift+Tab", r.stderr)

    def test_patches(self):
        self.mission(measured=True)
        patch = lambda body: self.codex(f"*** Begin Patch\n{body}\n*** End Patch", tool="apply_patch")
        r = patch("*** Update File: run.py\n@@\n-print(42)\n+print(41 + 1)")
        self.assertEqual(r.returncode, 0, r.stderr)
        for body in ("*** Add File: .perf/baseline.json\n+{}", "*** Update File: .perf/ledger.jsonl\n@@\n-a\n+b", "*** Delete File: .perf/baseline.json",
                     "*** Update File: run.py\n*** Move to: .perf/verdicts/001.json\n@@\n-print(42)\n+{}",
                     "*** Update File: run.py\n@@\n-print(42)\n+print(1)\n*** Add File: .perf/approvals/x.json\n+{}"):
            self.assertEqual(patch(body).returncode, 2, body)
        mission = json.loads(self.read(".perf/mission.json"))
        done = json.dumps(dict(mission, status="done"), indent=2).replace("\n", "\n+")
        self.assertEqual(patch("*** Add File: .perf/mission.json\n+" + done).returncode, 2)
        self.assertEqual(patch("*** Update File: .perf/mission.json\n@@\n-  not a line of it\n+  x").returncode, 2)

    def test_no_edit_before_the_original_is_timed(self):
        self.mission()
        self.assertEqual(self.codex("*** Begin Patch\n*** Update File: run.py\n@@\n-print(42)\n+print(1)\n*** End Patch", tool="apply_patch").returncode, 2)
        self.assertEqual(self.edit("Write", {"file_path": str(self.project / "run.py"), "content": "print(1)"}).returncode, 2)

    def test_cursor_edits(self):
        self.mission(measured=True)
        path = str(self.project / "run.py")
        self.assertEqual(self.edit("Write", {"file_path": path, "content": "print(41 + 1)\n"}).returncode, 0)
        self.assertEqual(self.edit("Write", {"file_path": str(self.project / ".perf/baseline.json"), "content": "{}"}).returncode, 2)
        self.assertEqual(self.edit("Delete", {"file_path": str(self.project / ".perf/baseline.json")}).returncode, 2)
        self.assertEqual(self.edit("Write", {"content": "no path"}).returncode, 2)

    def test_mcp_tools(self):
        self.mission()
        self.assertEqual(self.codex({"command": "sudo reboot"}, tool="mcp__shell__run_command").returncode, 2)
        self.assertEqual(self.codex({"query": "sudo"}, tool="mcp__docs__search").returncode, 0)
        event = {"conversation_id": "s", "mcp_server_name": "shell", "tool_name": "run_command", "cwd": str(self.project)}
        self.assertEqual(self.fire("cursor", "beforeMCPExecution", dict(event, tool_input=json.dumps({"command": "sudo reboot"}))).returncode, 2)
        self.assertEqual(self.fire("cursor", "beforeMCPExecution", dict(event, tool_input="{}")).returncode, 0)

    def test_an_agent_cannot_switch_the_check_off(self):
        for command in ("rm -rf .codex", "rm .cursor/hooks.json", "echo '{}' > .codex/hooks.json", "rm -r .aiperf", "echo > .aiperf/runtime/scripts/clients/pre_client.py"):
            self.both(command, 2)
        self.assertEqual(self.codex("*** Begin Patch\n*** Add File: .codex/hooks.json\n+{}\n*** End Patch", tool="apply_patch").returncode, 2)
        self.assertEqual(self.edit("Write", {"file_path": str(self.project / ".cursor/hooks.json"), "content": "{}"}).returncode, 2)
        self.both("rm -rf build", 0)
        self.both("cat .codex/hooks.json", 0)

    def test_every_failure_refuses(self):
        """Both clients let the call through when a hook ends with anything but 2 (seen in Codex 0.180.0)."""
        gate = self.project / ".aiperf/runtime" / installer.GATE
        for client, event in (("codex", "PreToolUse"), ("cursor", "beforeShellExecution")):
            entry = json.loads(self.read(installer.HOOKS[client]))["hooks"][event][0]
            command = entry["hooks"][0]["command"] if client == "codex" else entry["command"]
            bad = subprocess.run(["sh", "-c", command], input="not json", cwd=self.project, capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2, client)
        whole = gate.read_text()
        for text in ("raise SystemExit(1)", "this is no Python", None):
            gate.unlink() if text is None else gate.write_text(text)
            self.both_raw("ls", 2)
        gate.write_text(whole)
        (self.project / ".aiperf/runtime/scripts/hooks/pre_bash.py").write_text("raise SystemExit(3)")
        self.both_raw("ls", 2)

    def both_raw(self, command, code):
        for run in (self.codex, self.cursor):
            self.assertEqual(run(command).returncode, code)

    def test_a_gate_that_hangs_refuses_before_the_client_gives_up(self):
        gate, hooks = self.project / ".aiperf/runtime" / installer.GATE, self.project / ".aiperf/runtime/scripts/hooks"
        text = gate.read_text()
        longest = int(re.search(r"^LONGEST = (\d+)", text, re.M).group(1))
        self.assertGreater(installer.LIMIT, 2 * longest)
        gate.write_text(text.replace(f"LONGEST = {longest}", "LONGEST = 1"))
        (hooks / "pre_bash.py").write_text("import time; time.sleep(30)")
        self.both_raw("ls", 2)

    def test_one_list_of_mcp_tools(self):
        matchers = [e.get("matcher", "") for e in json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["PreToolUse"]]
        self.assertTrue(any(m.startswith("^mcp__") for m in matchers))
        text = (ROOT / installer.GATE).read_text()
        got = "".join(re.findall(r'"([^"]*)"', text[text.index("MCP = re.compile("):text.index("ASKS =")]))
        self.assertIn(got, matchers)


if __name__ == "__main__":
    unittest.main()

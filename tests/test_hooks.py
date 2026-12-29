import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, Project, end_mission, hook, perfctl, write


class TestHooks(unittest.TestCase):
    def setUp(self):
        self.p = Project()

    def tearDown(self):
        self.p.cleanup()

    def bash(self, cmd, **env):
        return hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": cmd}}, env)

    def test_live_kubectl_blocked(self):
        r = self.bash("kubectl apply -f deploy.yaml")
        self.assertEqual(r.returncode, 2)
        self.assertIn("live-change gate", r.stderr)

    def test_dry_run_allowed(self):
        self.assertEqual(self.bash("kubectl apply -f deploy.yaml --dry-run=server").returncode, 0)

    def test_observe_allowed(self):
        self.assertEqual(self.bash("nvidia-smi topo -m").returncode, 0)
        self.assertEqual(self.bash("nsys stats --report cuda_gpu_kern_sum out.nsys-rep").returncode, 0)
        self.assertEqual(self.bash("perfctl guard --memory-gb 8 --device cpu -- nsys profile -o out python train.py").returncode, 0)

    def test_profiler_launching_the_workload_needs_the_guard(self):
        self.assertEqual(self.bash("nsys profile -o out python train.py").returncode, 2)

    def test_power_limit_blocked_then_sandbox_host(self):
        self.assertEqual(self.bash("nvidia-smi -pl 500").returncode, 2)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["environment"] = {"sandbox_host": True}  # an agent can write this; it must not count
        self.p.put_mission(m, confirm=False)
        self.assertEqual(self.bash("nvidia-smi -pl 500").returncode, 2)
        self.assertEqual(self.bash("python3 scripts/perfctl.py sandbox --host on --by me").returncode, 2)  # nor may it run the switch
        perfctl(self.p.perf, "sandbox", "--host", "on", "--by", "human")
        self.assertEqual(self.bash("nvidia-smi -pl 500").returncode, 0)
        self.assertEqual(self.bash("sudo nvidia-smi -pl 500").returncode, 2)  # sudo stays with the human, even on a sandbox

    def test_human_approval_unblocks(self):
        ask = ("approve", "--iteration", "1", "--command", "kubectl apply -f deploy.yaml", "--by", "human", "--rollback", "kubectl rollout undo")
        r = perfctl(self.p.perf, *ask, check=False)  # production is out of scope, so a person has to say that this is not it
        self.assertIn("--not-production", r.stderr)
        self.assertEqual(self.bash("kubectl apply -f deploy.yaml").returncode, 2)
        perfctl(self.p.perf, *ask, "--not-production")
        self.assertEqual(self.bash("kubectl apply -f deploy.yaml").returncode, 0)
        self.assertEqual(self.bash("kubectl apply -f other.yaml").returncode, 2)

    def test_agent_cannot_approve(self):
        r = self.bash("python3 scripts/perfctl.py approve --iteration 1 --command x --by me --rollback y")
        self.assertEqual(r.returncode, 2)

    def test_ledger_tamper_blocked(self):
        self.assertEqual(self.bash("echo '{}' >> .perf/ledger.jsonl").returncode, 2)

    def other(self, tool, **ti):
        return hook("pre_other.py", {"cwd": str(self.p.dir), "tool_name": tool, "tool_input": ti})

    def test_a_tool_of_an_mcp_server_meets_the_same_rules(self):
        code, state = str(self.p.dir / "train.py"), str(self.p.perf / "ledger.jsonl")
        for tool, ti, why in (("mcp__filesystem__write_file", {"path": state, "content": "{}"}, "only by perfctl"),
                              ("mcp__filesystem__write_file", {"path": ".perf/approvals/x.json", "content": "{}"}, "only by perfctl"),
                              ("mcp__filesystem__move_file", {"source": "/tmp/a.txt", "destination": state}, "only by perfctl"),
                              ("mcp__filesystem__write_file", {"path": code, "content": "x"}, "method gate"),
                              ("mcp__serena__replace_symbol_body", {"relative_path": "train.py", "body": "x"}, "method gate"),
                              ("mcp__x__write_files", {"files": [{"path": "notes.log"}, {"path": "train.py"}]}, "method gate"),
                              ("mcp__filesystem__edit_file", {"path": str(self.p.perf / "mission.json"), "edits": [{"oldText": "active", "newText": "done"}]}, "Write or Edit"),
                              ("mcp__shell__run_command", {"command": "kubectl apply -f deploy.yaml"}, "live-change gate"),
                              ("mcp__shell__execute", {"command": "kubectl", "args": ["apply", "-f", "deploy.yaml"]}, "live-change gate")):
            r = self.other(tool, **ti)
            self.assertEqual((r.returncode, why in r.stderr), (2, True), f"{tool} {ti}: {r.stderr}")
        for tool, ti in (("mcp__github__create_or_update_file", {"owner": "o", "repo": "r", "path": "train.py", "content": "x"}),  # a file of a remote service
                         ("mcp__filesystem__write_file", {"path": "/tmp/scratch-copy/app.py", "content": "x"}),
                         ("mcp__tracker__create_issue", {"title": "slow", "url": "https://example.com/x.py"}),
                         ("mcp__shell__run_command", {"command": "ls -la"})):
            r = self.other(tool, **ti)
            self.assertEqual(r.returncode, 0, f"{tool} {ti}: {r.stderr}")

    def test_powershell_only_reads_while_a_mission_is_open(self):
        for cmd in ("Set-Content train.py 'x'", "Get-Content a.txt | Out-File train.py", "Get-ChildItem > train.py", "Get-ChildItem | ForEach-Object { Remove-Item $_ }",
                    "kubectl apply -f deploy.yaml"):
            self.assertEqual(self.other("PowerShell", command=cmd).returncode, 2, cmd)
        for cmd in ("Get-Content train.py | Select-String def", "git status; ls"):
            r = self.other("PowerShell", command=cmd)
            self.assertEqual(r.returncode, 0, f"{cmd}: {r.stderr}")
        end_mission(self.p.perf)
        self.assertEqual(self.other("PowerShell", command="Set-Content train.py 'x'").returncode, 0)

    def test_ledger_tamper_not_excused_by_mentioning_perfctl(self):
        self.assertEqual(self.bash("echo '{}' >> .perf/ledger.jsonl # perfctl").returncode, 2)
        self.assertEqual(self.bash("perfctl status > .perf/ledger.jsonl").returncode, 2)
        self.assertEqual(self.bash("perfctl status && rm .perf/ledger.jsonl").returncode, 2)

    def test_reading_state_and_running_perfctl_allowed(self):
        self.assertEqual(self.bash("cat .perf/ledger.jsonl | head -3").returncode, 0)
        self.assertEqual(self.bash("python3 scripts/perfctl.py baseline show > /tmp/b.json").returncode, 0)
        self.assertEqual(self.bash("python3 bench.py 2>&1 | tail -5").returncode, 0)

    def test_reading_state_is_not_tampering(self):
        # Found on the laptop vLLM run: four read-only commands were blocked because they named a ledger file.
        for cmd in ("cat .perf/baseline.json 2>/dev/null", "cat .perf/mission.json .perf/baseline.json | head",
                    "python3 -c \"import json;print(json.load(open('.perf/baseline.json'))['median'])\"",
                    "grep -c accept .perf/ledger.jsonl", "jq . .perf/verdicts/001.json > /tmp/v.json"):
            self.assertEqual(self.bash(cmd).returncode, 0, cmd)
        for cmd in ("python3 -c \"open('.perf/baseline.json','w').write('{}')\"", "cp /tmp/x.json .perf/baseline.json",
                    "sed -i s/accept/reject/ .perf/ledger.jsonl", "cat /tmp/x 2>/dev/null > .perf/verdicts/001.json",
                    "tee -a .perf/tried.jsonl < /tmp/x", "bash -c 'echo {} > .perf/baseline.json'"):
            self.assertEqual(self.bash(cmd).returncode, 2, cmd)

    def test_every_command_in_a_line_is_judged(self):
        for cmd in ("ls\nkubectl delete ns prod", "kubectl \\\n delete ns prod", "for i in a b; do kubectl scale deploy/$i --replicas=0; done",
                    "cat a.yaml | kubectl apply -f -", "echo 1 | sudo tee /proc/sys/vm/swappiness", "kubectl apply -f 'unbalanced"):
            self.assertEqual(self.bash(cmd).returncode, 2, cmd)

    def test_approving_the_exact_chained_line_covers_it(self):
        line = "kubectl apply -f a.yaml && kubectl rollout restart deploy/web"
        perfctl(self.p.perf, "approve", "--iteration", "1", "--command", line, "--by", "human", "--rollback", "undo", "--not-production")
        self.assertEqual(self.bash(line).returncode, 0)
        self.assertEqual(self.bash(line + " && kubectl delete ns prod").returncode, 2)

    def test_harness_cannot_be_edited_during_a_mission(self):
        self.p.contract(1)  # a contract is open, so ordinary project edits are allowed
        def edit(path):
            return hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(path)}}).returncode
        self.assertEqual(edit(self.p.dir / "scripts/train.py"), 0)
        for path in (ROOT / "scripts/aiperf/verdict.py", ROOT / "evals/cases/verdict.json", self.p.dir / ".claude/settings.json",
                     self.p.dir / ".claude/rules/aiperf/permissions.md"):
            self.assertEqual(edit(path), 2, path)
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["status"] = "paused"  # an agent pausing the mission to slip past the gate does nothing
        self.p.put_mission(m, confirm=False)
        self.assertEqual(edit(ROOT / "scripts/aiperf/verdict.py"), 2)
        perfctl(self.p.perf, "pause", "--by", "human")
        self.assertEqual(edit(ROOT / "scripts/aiperf/verdict.py"), 0)
        perfctl(self.p.perf, "resume", "--by", "human")
        self.assertEqual(edit(ROOT / "scripts/aiperf/verdict.py"), 2)

    def test_state_file_write_blocked(self):
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.perf / "baseline.json")}})
        self.assertEqual(r.returncode, 2)

    def test_edit_without_contract_blocked_in_active_mission(self):
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("method gate", r.stderr)
        self.p.contract(1)
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_minimal_profile_skips_contract_gate(self):
        r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}}, {"AIPERF_HOOK_PROFILE": "minimal"})
        self.assertEqual(r.returncode, 0)

    def test_bad_contract_fed_back(self):
        p = write(self.p.perf / "contracts/001.json", {"iteration": 1, "hypothesis": "x"})
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("contract rejected", r.stderr)

    def test_good_contract_passes(self):
        p = self.p.contract(1)
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_unconfirmed_mission_cannot_be_active(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        perfctl(self.p.perf, "confirm-slo", "--by", "human", "--revoke")
        m["confirmed_by_user"] = True  # the old agent-writable flag is ignored
        p = self.p.put_mission(m, confirm=False)
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 2)

    def test_changing_the_slo_after_confirmation_unconfirms_it(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["slo"]["target"] = 99.5  # easier target, written by an agent
        p = self.p.put_mission(m, confirm=False)
        r = hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        self.assertEqual(r.returncode, 2)
        self.assertIn("confirm-slo", r.stderr)
        self.assertIn("CHANGED SINCE CONFIRMATION", perfctl(self.p.perf, "status").stdout)
        m["thresholds"]["min_gain_pct"] = 0.0
        m["slo"]["target"] = 80.0
        self.p.put_mission(m, confirm=False)
        self.assertIn("CHANGED SINCE CONFIRMATION", perfctl(self.p.perf, "status").stdout)
        perfctl(self.p.perf, "confirm-slo", "--by", "human")
        self.assertNotIn("CONFIRM", perfctl(self.p.perf, "status").stdout)

    def test_breakdown_needs_a_measurement_behind_every_share(self):
        item = {"name": "allreduce", "regime": "communication_bound", "share": 0.38}
        post = lambda p: hook("post_write.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(p)}})
        p = write(self.p.perf / "breakdowns/001.json", {"attributed_share": 0.95, "items": [item]})
        r = post(p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("source_tool", r.stderr)
        item.update(source_tool="nsys", evidence_file="profiles/001.txt")
        write(self.p.perf / "breakdowns/001.json", {"attributed_share": 0.95, "items": [item]})
        self.assertEqual(post(p).returncode, 2)  # the cited report does not exist
        (self.p.perf / "profiles/001.txt").write_text("nsys stats: NCCL 38 ms")
        hw = self.p.perf / "inventory/hardware.json"
        d = json.loads(hw.read_text())
        d["tools"] = dict(d.get("tools") or {}, nsys=True)
        write(hw, d)
        self.assertEqual(post(p).returncode, 0)
        d["tools"]["nsys"] = False
        write(hw, d)
        r = post(p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not installed", r.stderr)

    def test_agent_cannot_run_human_switches(self):
        bash = lambda c: hook("pre_bash.py", {"cwd": str(self.p.dir), "tool_input": {"command": c}}).returncode
        for c in ("python3 scripts/perfctl.py confirm-slo --by me", "perfctl pause", "perfctl resume --by x",
                  "perfctl sandbox --kube-context prod --by me"):
            self.assertEqual(bash(c), 2, c)
        self.assertEqual(bash("perfctl status"), 0)

    def test_session_start_prints_status(self):
        r = hook("session_start.py", {"cwd": str(self.p.dir)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("AI-perf mission", r.stdout)

    def test_stop_gate_on_by_default(self):
        self.p.contract(1)
        for profile in (None, "standard", "strict"):
            env = {"AIPERF_HOOK_PROFILE": profile} if profile else {"AIPERF_HOOK_PROFILE": ""}
            r = hook("stop_gate.py", {"cwd": str(self.p.dir)}, env)
            self.assertEqual(r.returncode, 2, profile)
        self.assertEqual(hook("stop_gate.py", {"cwd": str(self.p.dir)}, {"AIPERF_HOOK_PROFILE": "minimal"}).returncode, 0)
        r = hook("stop_gate.py", {"cwd": str(self.p.dir), "stop_hook_active": True})
        self.assertEqual(r.returncode, 0)

    def test_every_refusal_is_logged(self):
        self.assertEqual(self.bash("kubectl apply -f deploy.yaml").returncode, 2)
        rows = [json.loads(x) for x in (self.p.perf / "audit.jsonl").read_text().splitlines()]
        self.assertEqual((rows[-1]["hook"], rows[-1]["input"]), ("pre_bash", "kubectl apply -f deploy.yaml"))
        self.assertIn("live-change gate", rows[-1]["reason"])
        self.assertEqual(self.bash("nvidia-smi topo -m").returncode, 0)  # allowed calls are not logged
        self.assertEqual(len((self.p.perf / "audit.jsonl").read_text().splitlines()), len(rows))
        self.assertEqual(perfctl(self.p.perf, "verify").returncode, 0)  # the log itself is integrity-tracked
        self.assertIn("Blocked actions logged: 1", perfctl(self.p.perf, "status").stdout)

    def test_no_audit_log_without_a_mission(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            r = hook("pre_bash.py", {"cwd": t, "tool_input": {"command": "sudo reboot"}})
            self.assertEqual(r.returncode, 2)
            self.assertFalse((Path(t) / ".perf").exists())

    def test_audit_and_integrity_logs_are_protected(self):
        for f in ("audit.jsonl", "integrity.jsonl", "profiles.jsonl"):
            self.assertEqual(self.bash(f"echo '{{}}' >> .perf/{f}").returncode, 2, f)
            r = hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.perf / f)}})
            self.assertEqual(r.returncode, 2, f)
        self.assertEqual(self.bash("python3 scripts/perfctl.py verify --accept --by me --reason x").returncode, 2)
        self.assertEqual(self.bash("python3 scripts/perfctl.py verify").returncode, 0)

    def test_verdict_requires_delegated_roles(self):
        m = json.loads((self.p.perf / "mission.json").read_text())
        m["thresholds"]["required_delegations"] = ["diagnosis", "verification"]
        self.p.put_mission(m)
        self.p.run("base", [100, 101, 99, 100, 100.5])
        perfctl(self.p.perf, "baseline", "set", "--run", str(self.p.perf / "runs/base.json"))
        self.p.contract(1)
        b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})
        args = ["verdict", "--contract", str(self.p.perf / "contracts/001.json"), "--before", str(b), "--after", str(a)]
        r = perfctl(self.p.perf, *args, check=False)
        self.assertIn("diagnosis was not asked for; verification was not asked for", r.stderr)
        for st in ("aiperf:diagnosis", "aiperf:verification"):
            self.assertEqual(hook("pre_agent.py", {"cwd": str(self.p.dir), "tool_input": {"subagent_type": st, "prompt": f"do {st}"}}).returncode, 0)
        r = perfctl(self.p.perf, *args, check=False)  # asked for is not done (F10)
        self.assertIn("diagnosis was asked for, and the client never reported it starting or finishing", r.stderr)
        for st in ("aiperf:diagnosis", "aiperf:verification"):
            for ev in ("SubagentStart", "SubagentStop"):
                hook("subagent.py", {"cwd": str(self.p.dir), "hook_event_name": ev, "agent_type": st, "agent_id": st,
                                     "last_assistant_message": "allreduce is 38% of the step, nsys profiles/001 shows it"})
        r = perfctl(self.p.perf, *args)
        self.assertEqual(json.loads(r.stdout)["verdict"], "accept")
        self.assertEqual(self.bash("echo x >> .perf/delegations.jsonl").returncode, 2)

    def test_an_unconfirmed_goal_keeps_project_files_closed(self):
        self.p.contract(1)  # even with a contract open
        perfctl(self.p.perf, "confirm-slo", "--by", "human", "--revoke")
        def edit(path):
            return hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(path)}})
        r = edit(self.p.dir / "train.py")
        self.assertEqual(r.returncode, 2)
        self.assertIn("confirm-slo", r.stderr)
        self.assertEqual(self.bash("echo x > train.py").returncode, 2)
        self.assertEqual(edit(self.p.dir / "notes.md").returncode, 0)
        self.assertEqual(edit(self.p.perf / "intake.json").returncode, 0)
        self.assertEqual(hook("pre_edit.py", {"cwd": str(self.p.dir), "tool_input": {"file_path": str(self.p.dir / "train.py")}},
                              {"AIPERF_HOOK_PROFILE": "minimal"}).returncode, 0)
        perfctl(self.p.perf, "pause", "--by", "human")
        self.assertEqual(edit(self.p.dir / "train.py").returncode, 0)

    def test_human_only_refusal_names_its_reason_and_the_state_of_the_goal(self):
        help_first = "perfctl next; perfctl confirm-slo --help"
        self.assertEqual(self.bash(help_first).returncode, 0)
        r = self.bash("perfctl next; perfctl confirm-slo --by me")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("sudo", r.stderr)
        self.assertEqual(r.stderr.count("decided by a human only"), 1)
        self.assertIn("already confirmed", r.stderr)
        r = self.bash("perfctl approve --last --by me")  # a confirmed goal is no approval
        self.assertNotIn("already confirmed", r.stderr)
        self.assertIn("ask them to run it", r.stderr)
        perfctl(self.p.perf, "confirm-slo", "--by", "human", "--revoke")
        r = self.bash("perfctl confirm-slo --by me")
        self.assertIn("Ask the user", r.stderr)
        self.assertNotIn("already confirmed", r.stderr)
        self.assertIn("sudo", self.bash("sudo reboot").stderr)

    def test_stopping_right_after_the_goal_was_confirmed_is_questioned_once(self):
        def stop(**env):
            return hook("stop_gate.py", {"cwd": str(self.p.dir)}, env)
        self.assertEqual(stop(AIPERF_HOOK_PROFILE="minimal").returncode, 0)
        r = stop()
        self.assertEqual(r.returncode, 2)
        self.assertIn("perfctl next", r.stderr)
        self.assertEqual(stop().returncode, 0)
        perfctl(self.p.perf, "confirm-slo", "--by", "human", "--revoke")
        self.assertEqual(stop().returncode, 0)  # waiting for the user is a good reason to stop

    def test_no_mission_no_gate(self):
        r = hook("pre_bash.py", {"cwd": "/tmp", "tool_input": {"command": "kubectl apply -f x"}})
        self.assertEqual(r.returncode, 0)


class TestPerformanceRequest(unittest.TestCase):
    """A request in plain words, with no mission open (a real session once went straight to editing)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "proj"
        self.dir.mkdir()
        self.env = {"AIPERF_MEMORY_DIR": str(Path(self.tmp.name) / "memory"), "AIPERF_FLAG_MISSION_GATE": "off"}

    def tearDown(self):
        self.tmp.cleanup()

    def ask(self, prompt, cwd=None, **env):
        return hook("prompt_submit.py", {"cwd": str(cwd or self.dir), "session_id": "s1", "prompt": prompt}, dict(self.env, **env))

    def edit(self, name="app.py", session="s1", **env):
        return hook("pre_edit.py", {"cwd": str(self.dir), "session_id": session, "tool_input": {"file_path": str(self.dir / name)}},
                    dict(self.env, **env))

    def test_points_at_the_front_door(self):
        r = self.ask("Make this service faster")
        self.assertEqual(r.returncode, 0)
        self.assertIn('"aiperf:perf"', r.stdout)
        self.assertIn(str(ROOT / "commands/perf.md"), r.stdout)

    def test_stays_quiet_otherwise(self):
        for prompt in ("Fix the failing login test", "", None):
            self.assertEqual(self.ask(prompt).stdout, "", prompt)
        self.assertEqual(self.ask("/perf make this faster").stdout, "aiperf: ask the user before anything that changes accuracy.\n")
        self.assertEqual(self.ask("Make this faster", AIPERF_HOOKS="off").stdout, "")
        self.assertEqual(self.ask("Make this faster", AIPERF_HOOK_PROFILE="minimal").stdout, "")
        p = Project()
        self.addCleanup(p.cleanup)
        self.assertEqual(self.ask("Make this faster", cwd=p.dir).stdout, "")

    def test_no_edit_is_stopped_by_default(self):
        self.ask("Make this service faster")
        self.assertEqual(self.edit().returncode, 0)

    def test_flag_stops_the_first_edit_once(self):
        on = {"AIPERF_FLAG_MISSION_GATE": "once"}
        self.assertEqual(self.edit(**on).returncode, 0)  # nothing was asked yet
        self.ask("Make this service faster", **on)
        self.assertEqual(self.edit("notes.md", **on).returncode, 0)
        self.assertEqual(self.edit(session="s2", **on).returncode, 0)
        r = self.edit(**on)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no mission is open", r.stderr)
        self.assertEqual(self.edit(**on).returncode, 0)
        self.ask("Still slow, try again", **on)
        r = hook("pre_bash.py", {"cwd": str(self.dir), "session_id": "s1", "tool_input": {"command": "echo 'x = 1' > app.py"}}, dict(self.env, **on))
        self.assertEqual(r.returncode, 2)

    def test_manual_install_names_the_bare_skill_and_a_file_that_exists(self):
        env = dict(os.environ, HOME=self.tmp.name)
        subprocess.run([sys.executable, str(ROOT / "scripts/install.py"), "--project-dir", str(self.dir)], env=env, check=True, capture_output=True)
        cdir = self.dir.resolve() / ".claude"
        self.assertIn("prompt_submit.py", (cdir / "settings.json").read_text())
        r = subprocess.run([sys.executable, str(cdir / "aiperf/scripts/hooks/prompt_submit.py")], capture_output=True, text=True, env=env,
                           input=json.dumps({"cwd": str(self.dir), "prompt": "Make this faster"}))
        self.assertIn('skill "perf"', r.stdout)
        self.assertIn(str(cdir / "commands/perf.md"), r.stdout)
        self.assertTrue((cdir / "commands/perf.md").exists())


if __name__ == "__main__":
    unittest.main()

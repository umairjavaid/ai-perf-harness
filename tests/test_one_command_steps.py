"""The commands that do several steps at once, and what keeps an accepted change in the project."""
import json
import sys
import unittest

from helpers import Project, ROOT, hook, perfctl, write

sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import nextstep, profiler, snapshot, stoprules  # noqa: E402
from aiperf.state import Mission, append_jsonl, write_json  # noqa: E402


class AcceptedChangeTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.tmp.cleanup)
        self.m = Mission(self.p.perf)
        self.app = self.p.dir / "app.py"

    def accept(self, n, old, new):
        self.app.write_text(old)
        write_json(self.m.contract_path(n), {"iteration": n, "change": {"files": ["app.py"]}})
        snapshot.take(self.m, n, "before")
        self.app.write_text(new)
        snapshot.take(self.m, n, "after")
        write_json(self.m.verdict_path(n), {"iteration": n, "verdict": "accept"})
        append_jsonl(self.m.ledger_path, {"iteration": n, "verdict": "accept", "change_key": str(n), "bottleneck": "b"})

    def test_the_newest_accepted_version_comes_back(self):
        self.accept(1, "one\n", "two!\n")
        self.accept(2, "two!\n", "three\n")
        self.assertEqual(snapshot.lost(self.m), {})
        for old in ("one\n", "two!\n"):
            self.app.write_text(old)
            self.assertEqual(snapshot.lost(self.m), {"app.py": 2})
            self.assertEqual(snapshot.reapply(self.m)["restored"], ["app.py"])
            self.assertEqual(self.app.read_text(), "three\n")

    def test_someone_elses_edit_is_not_lost_work(self):
        self.accept(1, "one\n", "two!\n")
        self.app.write_text("two! and more\n")
        self.assertEqual(snapshot.lost(self.m), {})
        self.assertEqual(snapshot.reapply(self.m)["restored"], [])
        self.assertEqual(self.app.read_text(), "two! and more\n")

    def test_an_open_contract_may_change_the_file(self):
        self.accept(1, "one\n", "two!\n")
        write_json(self.m.contract_path(2), {"iteration": 2, "change": {"files": ["app.py"]}})
        self.app.write_text("one\n")
        self.assertEqual(snapshot.lost(self.m), {})

    def test_an_accepted_revert_is_the_new_version(self):
        self.accept(1, "one\n", "two!\n")
        self.accept(2, "two!\n", "one\n")
        self.assertEqual(snapshot.lost(self.m), {})

    def test_a_paused_mission_leaves_the_files_to_the_user(self):
        self.accept(1, "one\n", "two!\n")
        self.app.write_text("one\n")
        self.assertEqual(nextstep.decide(self.m)["action"], "reapply")
        perfctl(self.p.perf, "pause", "--by", "test")
        self.assertEqual(nextstep.decide(self.m)["action"], "none")

    def test_closing_needs_a_stop_rule_or_the_users_reason(self):
        perfctl(self.p.perf, "confirm-slo", "--by", "test")
        self.assertIn("not finished", perfctl(self.p.perf, "close", check=False).stderr)
        res = json.loads(perfctl(self.p.perf, "close", "--stopped", "the user has enough").stdout)
        self.assertEqual(res["status"], "stopped")

    def test_a_new_mission_needs_a_finished_one_and_starts_unconfirmed(self):
        self.accept(1, "one\n", "two!\n")
        self.assertIsNone(self.m.archive())  # still active
        m = json.loads((self.p.perf / "mission.json").read_text())
        write(self.p.perf / "mission.json", dict(m, status="done"))
        perfctl(self.p.perf, "init", "--title", "next goal")
        self.assertEqual(self.m.mission()["status"], "draft")
        self.assertFalse(self.m.mission()["confirmed_by_user"])
        self.assertTrue((self.p.perf / "history/001/ledger.jsonl").exists())
        r = hook("pre_edit.py", {"tool_input": {"file_path": str(self.p.perf / "history/001/ledger.jsonl")}, "cwd": str(self.p.dir)})
        self.assertEqual(r.returncode, 2)


class NotesTest(unittest.TestCase):
    def test_only_a_new_note_passes_without_a_contract(self):
        p = Project()
        self.addCleanup(p.tmp.cleanup)
        (p.dir / "README.md").write_text("old\n")
        (p.dir / "prompts").mkdir()
        (p.dir / "docs").symlink_to("prompts")
        (p.dir / "link.md").symlink_to("app.py")
        for name, want in (("findings.md", 0), ("notes/findings.md", 0), ("README.md", 2), ("CLAUDE.md", 2), ("prompts/system.md", 2),
                           ("docs/system.md", 2), ("link.md", 2), ("notes/../prompts/x.md", 2), (".claude/skills/x.md", 2), ("bench.py", 2),
                           ("settings.txt", 2)):
            r = hook("pre_edit.py", {"tool_input": {"file_path": str(p.dir / name)}, "cwd": str(p.dir)})
            self.assertEqual(r.returncode, want, name)


class BreakdownTest(unittest.TestCase):
    def test_a_profiler_is_recognised_as_people_write_it(self):
        for text, want in (("nsys", "nsys"), ("nsys stats (cuda_gpu_kern_sum)", "nsys"), ("PyTorch profiler", "torch-profiler"),
                           ("torch.profiler", "torch-profiler"), ("py-spy record", "py-spy"), ("rocprofv3 --stats", "rocprofv3"),
                           ("perf record", "perf"), ("perfctl", None), ("nsys-like estimate", None), ("nsyslog", None),
                           ("timings, not nsys", None), ("", None), (None, None)):
            self.assertEqual(stoprules.profiler_of({"source_tool": text}), want, text)

    def test_lines_of_one_function_are_one_share(self):
        top = {"self": [{"frame": "f (a.py:3)", "share": 0.4}, {"frame": "f (a.py:9)", "share": 0.3}, {"frame": "g (a.py:1)", "share": 0.004}],
               "inclusive": [{"frame": "all", "share": 1.0}]}
        self.assertEqual(profiler.shares(top), [{"name": "f (a.py)", "share": 0.7}])
        self.assertEqual(profiler.shares(top, 0.5), [{"name": "f (a.py)", "share": 0.35}])

    def test_accelerator_time_is_not_taken_for_step_time(self):
        p = Project()
        self.addCleanup(p.tmp.cleanup)
        f = p.perf / "profiles/001-before-nsys.nsys-rep"
        f.parent.mkdir(exist_ok=True)
        f.write_text("raw")
        write(profiler.top_path(f), {"unit": "ns", "samples": 10, "self": [{"frame": "gemm", "share": 0.8, "ns": 8}]})
        append_jsonl(p.perf / "profiles.jsonl", {"iteration": 1, "phase": "before", "tool": "nsys", "file": "profiles/001-before-nsys.nsys-rep",
                                                 "ok": True, "sha256": profiler.sha256(f)})
        self.assertIn("--busy", perfctl(p.perf, "breakdown", "--iteration", "1", check=False).stderr)
        perfctl(p.perf, "breakdown", "--iteration", "1", "--busy", "0.5")
        self.assertEqual(json.loads((p.perf / "breakdowns/001.json").read_text())["items"][0]["share"], 0.4)

    def test_the_wrong_metric_is_refused_before_the_run(self):
        p = Project()
        self.addCleanup(p.tmp.cleanup)
        r = write(p.perf / "recipes/main.json", {"device": "cpu", "limits": {"memory_gb": 0.2}, "command": ["touch", "ran"], "cwd": "../..",
                                                 "parse": {"outcome": "seconds"}})
        got = perfctl(p.perf, "capture", "--recipe", str(r), "--out", str(p.perf / "runs/base.json"), check=False)
        self.assertIn("refused before running", got.stderr)
        self.assertFalse((p.dir / "ran").exists())


if __name__ == "__main__":
    unittest.main()

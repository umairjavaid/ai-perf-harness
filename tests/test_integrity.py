import json
import unittest

from helpers import Project, perfctl, write


class TestIntegrity(unittest.TestCase):
    """Protected files changed outside perfctl are detected, and verdicts wait for a human."""

    def setUp(self):
        self.p = Project()
        self.p.contract(1)
        self.b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        self.a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})

    def tearDown(self):
        self.p.cleanup()

    def verify(self):
        return perfctl(self.p.perf, "--json", "verify", check=False)

    def verdict(self):
        return perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/001.json"),
                       "--before", str(self.b), "--after", str(self.a), check=False)

    def problems(self):
        return json.loads(self.verify().stdout)["problems"]

    def test_clean_mission_verifies(self):
        self.assertEqual(self.verify().returncode, 0)
        self.assertEqual(self.verdict().returncode, 0)
        self.assertEqual(self.verify().returncode, 0)  # the verdict, ledger and baseline were all recorded

    def test_row_appended_outside_perfctl_blocks_verdicts(self):
        self.assertEqual(self.verdict().returncode, 0)
        led = self.p.perf / "ledger.jsonl"
        row = json.loads(led.read_text().splitlines()[-1])
        with open(led, "a") as f:  # what a script the agent wrote could do: a fake accepted row
            f.write(json.dumps(dict(row, iteration=9, gain_pct=50.0)) + "\n")
        self.assertEqual(self.verify().returncode, 5)
        self.assertIn("ledger.jsonl was changed outside perfctl", self.problems())
        self.p.contract(2, key="other.setting=1")
        r = perfctl(self.p.perf, "verdict", "--contract", str(self.p.perf / "contracts/002.json"),
                    "--before", str(self.b), "--after", str(self.a), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("verdict refused", r.stderr)
        self.assertIn("INTEGRITY", perfctl(self.p.perf, "status").stdout)

    def test_approval_forged_outside_perfctl_is_detected(self):
        write(self.p.perf / "approvals/007.json", {"iteration": 7, "command_prefixes": ["kubectl delete"], "approved_by": "me"})
        self.assertIn("approvals/007.json was created outside perfctl", self.problems())

    def test_removed_and_rewritten_files_are_detected(self):
        self.assertEqual(self.verdict().returncode, 0)
        (self.p.perf / "verdicts/001.json").unlink()
        base = json.loads((self.p.perf / "baseline.json").read_text())
        write(self.p.perf / "baseline.json", dict(base, median=1.0))
        found = self.problems()
        self.assertIn("verdicts/001.json was removed outside perfctl", found)
        self.assertIn("baseline.json was changed outside perfctl", found)

    def test_a_later_perfctl_write_does_not_bless_an_edit(self):
        import sys
        from helpers import ROOT
        sys.path.insert(0, str(ROOT / "scripts"))
        from aiperf.state import append_jsonl
        self.assertEqual(self.verdict().returncode, 0)
        with open(self.p.perf / "ledger.jsonl", "a") as f:
            f.write("{}\n")
        append_jsonl(self.p.perf / "ledger.jsonl", {"iteration": 2})  # perfctl writes the same file again later
        self.assertTrue(any(p.startswith("ledger.jsonl had been changed outside perfctl") for p in self.problems()))

    def test_edited_or_emptied_log_is_detected(self):
        log = self.p.perf / "integrity.jsonl"
        lines = log.read_text().splitlines()
        row = json.loads(lines[-1])
        row["sha256"] = "0" * 64
        log.write_text("\n".join(lines[:-1] + [json.dumps(row)]) + "\n")
        self.assertTrue(any("integrity.jsonl line" in p for p in self.problems()))
        log.write_text("")
        self.assertEqual(self.problems(), ["integrity.jsonl was emptied"])

    def test_human_accept_clears_problems_and_keeps_the_record(self):
        with open(self.p.perf / "ledger.jsonl", "a") as f:
            f.write("{}\n")
        self.assertEqual(self.verify().returncode, 5)
        self.assertNotEqual(perfctl(self.p.perf, "verify", "--accept", "--by", "human", check=False).returncode, 0)  # needs a reason
        perfctl(self.p.perf, "verify", "--accept", "--by", "human", "--reason", "my own manual fix")
        self.assertEqual(self.verify().returncode, 0)
        rows = [json.loads(x) for x in (self.p.perf / "integrity.jsonl").read_text().splitlines()]
        self.assertEqual((rows[-1]["event"], rows[-1]["by"]), ("accepted", "human"))
        self.assertIn("ledger.jsonl was created outside perfctl", rows[-1]["problems"])

    def test_verify_waits_for_a_write_in_progress(self):
        import sys
        import threading
        import time
        from helpers import ROOT
        sys.path.insert(0, str(ROOT / "scripts"))
        from aiperf import integrity
        from aiperf.state import append_jsonl
        append_jsonl(self.p.perf / "audit.jsonl", {"x": 1})
        inside = threading.Event()

        def slow_write():
            with integrity.guarded(self.p.perf / "audit.jsonl"):
                with open(self.p.perf / "audit.jsonl", "a") as f:
                    f.write('{"x": 2}\n')
                inside.set()
                time.sleep(0.5)
        t = threading.Thread(target=slow_write)
        t.start()
        inside.wait()
        self.assertEqual(integrity.verify(self.p.perf)["problems"], [])
        t.join()

    def test_accept_after_a_broken_log_starts_a_new_chain(self):
        (self.p.perf / "integrity.jsonl").write_text("not json at all\n")
        self.assertIn("is damaged", " ".join(self.problems()))  # an unreadable log is a problem, never a pass
        self.assertNotEqual(self.verify().returncode, 0)
        perfctl(self.p.perf, "verify", "--accept", "--by", "human", "--reason", "looked at it")
        self.assertEqual(self.verify().returncode, 0)
        (self.p.perf / "integrity.jsonl").write_text(json.dumps({"event": "start", "chain": "bad"}) + "\n")
        perfctl(self.p.perf, "verify", "--accept", "--by", "human", "--reason", "restored from backup")
        self.assertEqual(self.verify().returncode, 0)
        self.assertTrue(list(self.p.perf.glob("integrity.broken-*.jsonl")))

    def test_mission_from_before_tracking_starts_tracking_on_first_write(self):
        (self.p.perf / "integrity.jsonl").unlink()
        res = json.loads(self.verify().stdout)
        self.assertFalse(res["tracked"])
        self.assertEqual(self.verdict().returncode, 0)  # first protected write starts the log from the files as they are
        self.assertEqual(self.verify().returncode, 0)
        with open(self.p.perf / "tried.jsonl", "a") as f:
            f.write("{}\n")
        self.assertIn("tried.jsonl was changed outside perfctl", self.problems())


if __name__ == "__main__":
    unittest.main()

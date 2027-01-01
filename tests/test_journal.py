"""A verdict is recorded whole and once: many at the same moment, and with the process killed at every step that reaches the disk."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from helpers import ROOT, Project, perfctl
from test_light import app
from test_undo_outputs_pairs import KNOB, Loop
from test_walkthrough import Session

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import integrity, journal  # noqa: E402

KILLED = """import os, sys
sys.path.insert(0, sys.argv[1])
import perfctl
from aiperf import journal
left = int(sys.argv[2])
def reached(stage):
    global left
    left -= 1
    if left == 0:
        print(stage, file=sys.stderr, flush=True)
        os.kill(os.getpid(), 9)
journal.reached = reached
perfctl.main(sys.argv[3:])
"""


def rows(perf, name):
    f = Path(perf) / name
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


class KillTest(unittest.TestCase):
    def each_step(self, folder, args, check, least):
        """Run the command again and again from the same start, killed one step later each time, until it gets through."""
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(folder, Path(t) / "start", symlinks=True)
            stages = []
            for k in range(1, 60):
                shutil.rmtree(folder)
                shutil.copytree(Path(t) / "start", folder, symlinks=True)
                r = subprocess.run([sys.executable, "-c", KILLED, str(ROOT / "scripts"), str(k), *map(str, args)], capture_output=True, text=True, cwd=folder)
                if r.returncode == 0:
                    break
                self.assertEqual(r.returncode, -9, r.stderr)
                stages.append(r.stderr.strip().splitlines()[-1])
                with self.subTest(killed_after=stages[-1]):
                    check(stages)
        self.assertEqual(r.returncode, 0)
        self.assertGreaterEqual(len(stages), least, stages)
        self.assertEqual(stages[:2], ["intent written", "intent recorded"])

    def whole_or_nothing(self, perf, stages, verdict):
        """After the next command there is the full record or none of it, and `verify` is content."""
        decided = "intent recorded" in stages
        ends = [x for x in stages if x in ("intent recorded", "done recorded")]
        found = json.loads(perfctl(perf, "--json", "verify", check=False).stdout)["problems"]
        self.assertEqual(any("was interrupted" in p for p in found), ends[-1:] == ["intent recorded"], found)
        perfctl(perf, "next")
        self.assertEqual(json.loads(perfctl(perf, "--json", "verify", check=False).stdout)["problems"], [])
        self.assertFalse((perf / "intent.json").exists())
        self.assertEqual([r["verdict"] for r in rows(perf, "ledger.jsonl")], [verdict] if decided else [])
        self.assertEqual(len(rows(perf, "tried.jsonl")), int(decided))
        self.assertEqual((perf / "verdicts/001.json").exists(), decided)
        base = json.loads((perf / "baseline.json").read_text())
        self.assertEqual(base, rows(perf, "baselines.jsonl")[-1])
        self.assertEqual(base["iteration"], int(decided and verdict == "accept"))
        return decided

    def contract(self, ms, verdict, least):
        p = Loop(rows=5)
        self.addCleanup(p.cleanup)
        p.capture(0, "base")
        perfctl(p.perf, "baseline", "set", "--run", p.perf / "runs/000-base.json")
        p.open()
        p.capture(1, "before")
        p.knob(ms, 95)
        p.capture(1, "after")
        args = ["--perf-dir", p.perf, "verdict", "--contract", p.perf / "contracts/001.json", "--before", p.perf / "runs/001-before.json",
                "--after", p.perf / "runs/001-after.json"]

        def check(stages):
            decided = self.whole_or_nothing(p.perf, stages, verdict)
            back = decided and verdict == "reject"
            self.assertEqual((p.dir / "knob.py").read_text(), KNOB % ((100, 40, 1.0) if back else (ms, 95, 1.0)))
            r = p.verdict(check=False)  # trying again works when nothing was decided, and counts nothing twice when it was
            self.assertEqual(getattr(r, "returncode", 0), int(decided))
            self.assertEqual(len(rows(p.perf, "ledger.jsonl")), 1)
        self.each_step(p.dir, args, check, least)

    def test_an_accepted_contract(self):
        self.contract(80, "accept", 13)

    def test_a_rejected_contract_is_undone(self):
        self.contract(100, "reject", 11)

    def light(self, load, verdict, least):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s = Session(self, tmp.name)
        (s.dir / "app.py").write_text(app(0.12, 0.01))
        s.run('start "faster" --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5')
        s.run("confirm-slo --by tester", human=True)
        s.run("measure")
        s.write("app.py", app(load, 0.01))
        perf = s.dir / ".perf"

        def check(stages):
            decided = self.whole_or_nothing(perf, stages, verdict)
            kept = decided and verdict == "reject"
            self.assertEqual((s.dir / "app.py").read_text(), app(0.12 if kept else load, 0.01))
            self.assertEqual(s.run("next")["action"], "change" if decided else "check")  # a dropped version never passes for the best one
        self.each_step(s.dir, ["--perf-dir", perf, "check", "load less", "--part", "load=0.1", "--less", "none", "--does", "app.py: the same loop loads them", "--untimed", "a test",
                               "--because", "Even after a slow first run, load() builds a fresh list every time and out.json is only opened for writing"], check, least)

    def test_a_kept_version(self):
        self.light(0.0, "accept", 14)

    def test_a_dropped_version_is_put_back(self):
        self.light(0.5, "reject", 12)


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        self.b = self.p.run("b1", [100, 101, 99, 100, 100.5], mech={"link_bw_gbs": 60}, guards={"peak_mem_gb": 70})
        self.a = self.p.run("a1", [80, 81, 79.5, 80.2, 80.1], mech={"link_bw_gbs": 88}, guards={"peak_mem_gb": 70})

    def args(self, n):
        return ["verdict", "--contract", str(self.p.perf / f"contracts/{n:03d}.json"), "--before", str(self.b), "--after", str(self.a)]

    def problems(self):
        return integrity.verify(self.p.perf)["problems"]

    def test_100_pairs_of_verdicts_at_the_same_moment_leave_100_records(self):
        for n in range(1, 101):
            self.p.contract(n, key=f"setting.{n}=1", recipe=f"r{n}")  # its own recipe, so that no baseline of another one counts as drift
            for f in (self.b, self.a):
                (f.parent / f"{n:03d}-{f.name}").write_text(f.read_text().replace('"r1"', f'"r{n}"'))
            # all 100 profiles are made before any verdict, so each would be older than the accepts before it; this test is about
            # verdicts that meet, not about the age of a profile (tests/test_audit_priorities.py), so they count as taken just now
            later = time.time() + 86400
            os.utime(self.p.perf / "profiles" / f"{n:03d}.nsys-rep.txt", (later, later))

        def pair(n):
            cmd = [sys.executable, str(ROOT / "scripts/perfctl.py"), "--perf-dir", str(self.p.perf), "verdict", "--contract",
                   str(self.p.perf / f"contracts/{n:03d}.json"), *[x for k, f in (("--before", self.b), ("--after", self.a)) for x in (k, str(f.parent / f"{n:03d}-{f.name}"))]]
            return n, [x.communicate()[1] or "ok" for x in [subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) for _ in range(2)]]
        with ThreadPoolExecutor(2) as pool:  # two pairs at once, so verdicts on different contracts meet as well
            for n, said in pool.map(pair, range(1, 101)):
                self.assertEqual(sum("already has a final verdict" in x for x in said), 1, (n, said))
        for name in ("ledger.jsonl", "tried.jsonl"):
            self.assertEqual(sorted(r["iteration"] for r in rows(self.p.perf, name)), list(range(1, 101)))
        self.assertEqual(self.problems(), [])

    def test_an_intent_that_was_edited_or_brought_back_is_not_carried_out(self):
        self.p.contract(1)
        cmd = [sys.executable, "-c", KILLED, str(ROOT / "scripts"), "3", "--perf-dir", str(self.p.perf), *self.args(1)]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, -9)
        f = self.p.perf / "intent.json"
        real = f.read_text()
        f.write_text(real.replace("80.1", "10.1"))
        perfctl(self.p.perf, "next", check=False)
        self.assertEqual(rows(self.p.perf, "ledger.jsonl"), [])
        self.assertTrue(any("intent.json, which says how to finish it, was changed" in x for x in self.problems()))
        self.assertIn("refused", perfctl(self.p.perf, *self.args(1), check=False).stderr)
        f.write_text(real)
        perfctl(self.p.perf, "next")
        self.assertEqual((len(rows(self.p.perf, "ledger.jsonl")), self.problems()), (1, []))
        f.write_text(real)  # an old one, put back later
        (self.p.perf / "baseline.json").touch()
        perfctl(self.p.perf, "next")
        self.assertEqual((len(rows(self.p.perf, "ledger.jsonl")), f.exists(), self.problems()), (1, False, []))

    def test_an_edit_during_the_interruption_still_shows(self):
        self.p.contract(1)
        for k in range(3, 20):  # up to the moment when the ledger row is on disk
            cmd = [sys.executable, "-c", KILLED, str(ROOT / "scripts"), str(k), "--perf-dir", str(self.p.perf), *self.args(1)]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if "tried.jsonl written" in r.stderr:
                break
            perfctl(self.p.perf, "next")
            shutil.rmtree(self.p.dir, ignore_errors=True)
            self.p.__init__()
            self.setUp()
            self.p.contract(1)
        with open(self.p.perf / "tried.jsonl", "a") as f:
            f.write('{"iteration": 7, "verdict": "accept"}\n')
        perfctl(self.p.perf, "next", check=False)
        self.assertTrue(any("tried.jsonl had been changed outside perfctl" in x for x in self.problems()), self.problems())

    def test_verify_finds_records_that_disagree(self):
        self.p.contract(1)
        perfctl(self.p.perf, *self.args(1))
        self.assertEqual(self.problems(), [])
        row = rows(self.p.perf, "ledger.jsonl")[0]
        from aiperf.state import append_jsonl, write_json
        append_jsonl(self.p.perf / "ledger.jsonl", row)  # written by perfctl's own code, so only the contents can tell
        write_json(self.p.perf / "baseline.json", dict(json.loads((self.p.perf / "baseline.json").read_text()), median=1))
        write_json(self.p.perf / "verdicts/002.json", {"verdict": "accept"})
        found = self.problems()
        for part in ("iteration 1: the verdict file says accept, ledger.jsonl says accept, accept", "baseline.json is not the last row",
                     "iteration 2: the verdict file says accept, ledger.jsonl says nothing", "iteration 2: the verdict file says accept, tried.jsonl says nothing"):
            self.assertTrue(any(part in x for x in found), (part, found))
        perfctl(self.p.perf, "verify", "--accept", "--by", "me", "--reason", "an old record")  # a human may take it as it is
        self.assertEqual(self.problems(), [])

    def test_a_record_that_nobody_can_read_is_not_accepted(self):
        self.p.contract(1)
        perfctl(self.p.perf, *self.args(1))
        f = self.p.perf / "ledger.jsonl"
        whole = f.read_text()
        f.write_text(whole[:len(whole) // 2])  # a power failure
        take = ("verify", "--accept", "--by", "me", "--reason", "cut off")
        r = perfctl(self.p.perf, *take, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("line 1 is damaged", r.stderr)
        self.assertTrue(any("line 1 is damaged" in x for x in self.problems()))
        self.assertIn("RECOVERY.md", perfctl(self.p.perf, "verify", check=False).stdout)
        f.write_text(whole)
        self.assertEqual(self.problems(), [])


WRITER = """import sys
from pathlib import Path
from types import SimpleNamespace as Fake
sys.path.insert(0, sys.argv[1])
from aiperf import memory
who, rounds = sys.argv[2], int(sys.argv[3])
for r in range(1, rounds + 1):
    row = dict(iteration=r, bottleneck="b", regime="io", change_key="k", change="c", verdict="accept", gain_pct=1, at="t")
    m = Fake(root=Path("/nowhere/.perf"), mission=lambda: {"title": who, "created": "x"}, context=dict, context_hash=lambda: "h", tried=list, regressions=list, ledger=lambda: [row],
             verdict_path=lambda n: Path("/nowhere"), contract_path=lambda n: Path("/nowhere"))
    memory.promote(m, include_untraced=True)
"""


class MemoryTest(unittest.TestCase):
    def test_8_writers_lose_no_entry(self):
        with tempfile.TemporaryDirectory() as t:
            env = dict(os.environ, AIPERF_MEMORY_DIR=t + "/new")
            procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(ROOT / "scripts"), f"mission {i}", "100"], env=env) for i in range(8)]
            self.assertEqual([p.wait() for p in procs], [0] * 8)
            entries = rows(t + "/new", "experience.jsonl")
            self.assertEqual((len(entries), len({e["id"] for e in entries})), (800, 800))


if __name__ == "__main__":
    unittest.main()

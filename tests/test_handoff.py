"""perfctl handoff: requests to other teams must quote perfctl's own evidence."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from aiperf import handoff, profiler  # noqa: E402
from aiperf.state import Mission, append_jsonl  # noqa: E402
from helpers import Project, perfctl, write  # noqa: E402


def doc(**over):
    d = {"to": "kernel", "summary": "one GEMM takes 41% of device time", "ask": "Ship the tuned GEMM config for M=4096 in release 2.3",
         "owner": "kernel library team", "risk": "none beyond the config", "rollback": "revert the config", "deadline": "none",
         "evidence": [{"claim": "the GEMM dominates", "source": "profiles/001-before-py-spy.txt", "quote": "gemm_4096 0.41"}]}
    d.update(over)
    return d


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        f = self.p.perf / "profiles" / "001-before-py-spy.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("gemm_4096 0.41\nsoftmax 0.10\n")
        append_jsonl(self.p.perf / "profiles.jsonl", {"iteration": 1, "phase": "before", "tool": "py-spy", "file": "profiles/001-before-py-spy.txt",
                                                      "ok": True, "sha256": profiler.sha256(f)})
        self.m = Mission(self.p.perf)

    def test_sound_request_is_written_for_a_human_to_send(self):
        path = write(self.p.perf / "handoffs" / "draft.json", doc())
        res = json.loads(perfctl(self.p.perf, "handoff", "write", str(path)).stdout)
        self.assertTrue(res["ok"])
        md = (self.p.perf / res["file"]).read_text()
        self.assertIn("Ship the tuned GEMM config", md)
        self.assertIn("gemm_4096 0.41", md)
        rows = [json.loads(x) for x in (self.p.perf / "handoffs.jsonl").read_text().splitlines()]
        self.assertEqual(rows[0]["to"], "kernel")

    def test_refused_request_is_not_written(self):
        path = write(self.p.perf / "handoffs" / "draft.json", doc(evidence=[]))
        r = perfctl(self.p.perf, "handoff", "write", str(path), check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.p.perf / "handoffs.jsonl").exists())

    def test_top_json_of_a_registered_profile_counts(self):
        f = self.p.perf / "profiles" / "002-before-nsys.nsys-rep"
        f.write_bytes(b"\x00binary")
        append_jsonl(self.p.perf / "profiles.jsonl", {"iteration": 2, "phase": "before", "tool": "nsys", "file": "profiles/002-before-nsys.nsys-rep",
                                                      "ok": True, "sha256": profiler.sha256(f)})
        (self.p.perf / "profiles" / "002-before-nsys.top.json").write_text('{"self": [{"frame": "ampere_gemm", "share": 0.41}]}')
        ev = [{"claim": "gemm", "source": "profiles/002-before-nsys.top.json", "quote": "ampere_gemm"},
              {"claim": "gemm", "source": "profiles/002-before-nsys.nsys-rep", "quote": "\"share\": 0.41"}]
        self.assertTrue(handoff.check(doc(evidence=ev), self.m)["ok"])

    def test_past_deadline_is_a_warning(self):
        res = handoff.check(doc(deadline="2026-01-01"), self.m, today=date(2026, 12, 20))
        self.assertTrue(res["ok"])
        self.assertTrue(res["warnings"])

    def test_render_has_every_part(self):
        md = handoff.render(doc(kind="approval_request"))
        for part in ("Approval request", "**Ask:**", "**Owner:**", "**Deadline:**", "## Evidence", "**Risk:**", "**Rollback:**"):
            self.assertIn(part, md)


if __name__ == "__main__":
    unittest.main()

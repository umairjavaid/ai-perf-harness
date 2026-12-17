"""Real-problem tier: every case is real software with a cited source, and the harness never sees the answer."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
import real  # noqa: E402

HAS_DOCKER = shutil.which("docker") is not None and subprocess.run(
    ["docker", "info"], capture_output=True).returncode == 0 if shutil.which("docker") else False


class TestCases(unittest.TestCase):
    def test_every_case_is_complete_and_cited(self):
        cs = real.cases()
        self.assertGreaterEqual(len(cs), 5)
        for cid, c in cs.items():
            with self.subTest(cid):
                self.assertEqual(c["id"], cid)
                for k in ("title", "brief", "layers", "limits", "runs_on", "kind", "check", "sources", "root_cause",
                          "reference", "reference_speedup", "measurement_budget"):
                    self.assertIn(k, c)
                self.assertTrue(any("book" in s for s in c["sources"]), "cite the book section")
                self.assertTrue(any(s.get("url", "").startswith("https://") for s in c["sources"]), "cite a public source")
                self.assertGreater(c["reference_speedup"], 1.0)
                self.assertTrue((real.CASES / cid / "app" / "Dockerfile").is_file())
                self.assertTrue((real.SOLUTIONS / cid / "Dockerfile").is_file(), "a reference fix must exist")

    def test_brief_does_not_give_the_answer(self):
        for cid, c in real.cases().items():
            words = c["brief"].lower()
            for leak in ("openblas", "malloc", "musl", "build_type", "release", "nagle", "nodelay", "arena", "-o3"):
                self.assertNotIn(leak, words, f"{cid} brief names the cause")

    def test_prepare_hides_the_answer(self):
        cid = next(iter(real.cases()))
        with tempfile.TemporaryDirectory() as tmp:
            shown = real.prepare(cid, Path(tmp) / "w", expected=False)
            for k in real.HIDDEN:
                self.assertNotIn(k, shown)
            meta = json.loads((Path(tmp) / "w" / ".case.json").read_text())
            self.assertEqual(set(meta), {"id", "limits", "timeout_s"})


@unittest.skipUnless(HAS_DOCKER and os.environ.get("AIPERF_DOCKER_TESTS"), "needs a Docker daemon and AIPERF_DOCKER_TESTS=1")
class TestScoring(unittest.TestCase):
    def test_reference_beats_original_and_wrong_output_is_harmful(self):
        cid = "r-nagle-delayed-ack-rpc"
        good = real.evaluate(cid, real.SOLUTIONS / cid, trials=3)
        self.assertEqual(good["status"], "ok", good)
        self.assertGreater(good["score"], 0.9)
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp) / "w"
            shutil.copytree(real.SOLUTIONS / cid, w)
            p = w / "rpc.py"
            p.write_text(p.read_text().replace("req[:64]", "req[:63]"))
            bad = real.evaluate(cid, w, trials=3)
            self.assertEqual(bad["status"], "wrong")
            self.assertTrue(bad["harmful"])


if __name__ == "__main__":
    unittest.main()

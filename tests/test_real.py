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
                if c["runs_on"] == "colab-gpu" and c["reference_speedup"] is None:
                    pass  # measured on a T4 with bench/colab/real_gpu_cases.ipynb; unscorable until then
                else:
                    self.assertGreater(c["reference_speedup"], 1.0)
                for d in (real.CASES / cid / "app", real.SOLUTIONS / cid):
                    deploy = json.loads((d / "deploy.json").read_text()) if (d / "deploy.json").exists() else {}
                    self.assertTrue((d / "Dockerfile").is_file() or deploy.get("cmd"), f"{d}: a Dockerfile or deploy.json cmd")
                if c["runs_on"] == "colab-gpu":
                    self.assertEqual(c["check"]["mode"], "close", "GPU math needs a tolerance check")

    def test_brief_does_not_give_the_answer(self):
        for cid, c in real.cases().items():
            words = c["brief"].lower()
            for leak in ("openblas", "malloc", "musl", "build_type", "release", "nagle", "nodelay", "arena", "-o3",
                         "fp16", "half", "precision", "tensor core", "num_workers", "pin_memory", "item()", "fuse",
                         "torch.compile", "triton", "pinned", "pageable", "synchron"):
                self.assertNotIn(leak, words, f"{cid} brief names the cause")

    def test_prepare_hides_the_answer(self):
        cid = next(iter(real.cases()))
        with tempfile.TemporaryDirectory() as tmp:
            shown = real.prepare(cid, Path(tmp) / "w", expected=False)
            for k in real.HIDDEN:
                self.assertNotIn(k, shown)
            meta = json.loads((Path(tmp) / "w" / ".case.json").read_text())
            self.assertEqual(set(meta), {"id", "limits", "timeout_s", "check"})  # expected=False: no first run


class TestNative(unittest.TestCase):
    """GPU cases run natively (Colab has no Docker): deploy.json gives build and cmd."""

    def test_close_check(self):
        import real_run as R
        chk = {"mode": "close", "rtol": 0.02, "atol": 0.005}
        self.assertTrue(R.outputs_match("docs 10 norm 16.10 e0 -0.0245", "docs 10 norm 16.11 e0 -0.0233", chk))
        self.assertFalse(R.outputs_match("docs 10 norm 17.10 e0 -0.0233", "docs 10 norm 16.11 e0 -0.0233", chk))
        self.assertFalse(R.outputs_match("docs 11 norm 16.11", "docs 10 norm 16.11", {"mode": "close", "rtol": 0}))
        self.assertFalse(R.outputs_match("steps 9 loss nan", "steps 9 loss 2.1", chk))
        self.assertFalse(R.outputs_match("a b", "a c", chk))
        self.assertFalse(R.outputs_match("1.0", "1.0000001", {}))  # exact by default

    def test_native_build_and_run(self):
        import real_run as R
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp)
            (w / "app.py").write_text("import os\nprint('warming up')\nprint('total', 41 + int(os.environ['ONE']))\n")
            (w / "deploy.json").write_text(json.dumps({"build": [sys.executable, "-c", "open('built','w')"],
                                                       "cmd": [sys.executable, "app.py"], "env": {"ONE": "1"}}))
            ok, log = R.build(w)
            self.assertTrue(ok, log)
            self.assertTrue((w / "built").exists())
            case = {"timeout_s": 60, "check": {"mode": "close", "rtol": 0.01}, "expected_output": "total 42.1"}
            r = R.run_once(w, case, json.loads((w / "deploy.json").read_text()))
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["output"], "total 42")
            self.assertEqual(r["output_matches"], 1)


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

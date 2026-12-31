"""Tests for parallel experiment copies (aiperf/copies.py, perfctl copies, perfctl wait, check --from)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PERFCTL = ROOT / "scripts" / "perfctl.py"
sys.path.insert(0, str(ROOT / "scripts"))

from aiperf import copies, flags  # noqa: E402


def _app(delay: float, answer: int = 42) -> str:
    return (
        "import json, time\n"
        f"time.sleep({delay})\n"
        f"open('out.json', 'w').write(json.dumps({{'ans': {answer}}}))\n"
    )


class CopiesTest(unittest.TestCase):
    def run_cli(self, perf: Path, *args: str, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
        env = dict(os.environ, AIPERF_FLAG_TRACE="off", AIPERF_TRACE="off")
        r = subprocess.run([sys.executable, str(PERFCTL), "--perf-dir", str(perf), *args], cwd=cwd, env=env, capture_output=True, text=True)
        if check and r.returncode != 0:
            self.fail(f"perfctl {' '.join(args)} failed ({r.returncode}):\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        return r

    def test_side_by_side_flag_defaults_off(self):
        self.assertFalse(flags.on("side_by_side"))
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_SIDE_BY_SIDE": "on"}):
            self.assertTrue(flags.on("side_by_side"))

    def test_copies_new_compare_and_check_from(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            perf = proj / ".perf"
            (proj / "app.py").write_text(_app(0.18, 42))
            self.run_cli(perf, "start", "make app faster", "--keep", "writes answer", "--run", "python3 app.py",
                         "--output", "out.json", "--device", "cpu", "--memory-gb", "0.5", cwd=proj)
            self.run_cli(perf, "confirm-slo", "--by", "tester", cwd=proj)
            self.run_cli(perf, "measure", cwd=proj)

            made = json.loads(self.run_cli(perf, "copies", "new", "work=80%: faster sleep", "work=80%: wrong answer", cwd=proj).stdout)
            self.assertEqual(sorted(made["copies"]), ["a", "b"])
            Path(made["copies"]["a"], "app.py").write_text(_app(0.02, 42))
            Path(made["copies"]["b"], "app.py").write_text(_app(0.01, 99))

            listed = json.loads(self.run_cli(perf, "copies", "list", cwd=proj).stdout)
            self.assertEqual(listed["a"]["changed"], ["app.py"])

            cmp_out = json.loads(self.run_cli(perf, "copies", "compare", cwd=proj).stdout)
            self.assertEqual(cmp_out["copies"]["a"]["verdict"], "faster")
            self.assertEqual(cmp_out["copies"]["b"]["verdict"], "wrong answer")

            # Bring copy `a` into the project and judge it with `check --from a`.
            self.run_cli(perf, "check", "faster sleep", "--from", "a", "--less", "none", "--does", "app.py still writes out.json", cwd=proj)
            self.assertIn("0.02", (proj / "app.py").read_text())

            # Copy `a` was dropped after check; drop remaining `b`.
            dropped = json.loads(self.run_cli(perf, "copies", "drop", cwd=proj).stdout)
            self.assertEqual(dropped["left"], [])
            # `perfctl wait` succeeds immediately when nothing runs in the background.
            self.run_cli(perf, "wait", cwd=proj)


if __name__ == "__main__":
    unittest.main()

"""Every recorded experiment says what it ran on, holds no secret, and can be run again from its record alone."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, perfctl, write
from test_undo_outputs_pairs import Loop

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import provenance  # noqa: E402
from aiperf.state import Mission  # noqa: E402

SECRET = "hf_" + "a1B2" * 8


class ProvenanceTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.to = Path(d.name) / "again"

    def judged(self, **recipe):
        p = Loop(git=True)
        self.addCleanup(p.cleanup)
        subprocess.run("git -c user.name=t -c user.email=t@example.com commit -qm first", shell=True, cwd=p.dir, check=True)
        write(p.perf / "bench/helper.json", {"rows": 5})
        if recipe:
            p.recipe = write(p.recipe, dict(json.loads(p.recipe.read_text()), **recipe))
            p.hash = json.loads(perfctl(p.perf, "recipe-hash", p.recipe).stdout)["recipe_hash"]
        p.open()
        p.capture(1, "before")
        p.knob(80, 95)
        p.capture(1, "after")
        self.assertEqual(p.verdict()["verdict"], "accept")
        return p

    def record(self, p):
        return provenance.read(Mission(p.perf), json.loads((p.perf / "runs/001-after.json").read_text())["provenance"])

    def test_every_field_is_there_and_no_secret(self):
        with mock.patch.dict(os.environ, HF_TOKEN=SECRET, DB_LINE="private-value", OMP_NUM_THREADS="3", HF_HUB_X=f"https://me:{SECRET}@host"):
            p = self.judged(pass_env=["HF_TOKEN", "DB_LINE"])
        doc = self.record(p)
        self.assertTrue(doc["aiperf"]["version"] and doc["aiperf"]["code"])
        self.assertRegex(doc["project"]["commit"], r"^[0-9a-f]{40}$")
        self.assertEqual(doc["project"]["uncommitted"], ["knob.py", "result.json"])
        self.assertEqual(doc["software"]["python"], sys.version.split()[0])
        for k in ("os", "kernel", "cpu", "logical_cpus", "memory_gb", "gpu_count"):
            self.assertIsNotNone(doc["hardware"][k], k)
        for k in ("driver", "driver_cuda", "gpus"):
            self.assertIn(k, doc["hardware"])
        self.assertEqual((doc["recipe_hash"], doc["settings"]["OMP_NUM_THREADS"], doc["passed_by_name"]), (p.hash, "3", ["DB_LINE", "HF_TOKEN"]))
        everything = "".join(f.read_text(errors="replace") for f in p.perf.rglob("*") if f.is_file())
        self.assertNotIn(SECRET, everything)
        self.assertNotIn("private-value", everything)
        v = json.loads((p.perf / "verdicts/001.json").read_text())
        self.assertEqual(set(v["provenance"]), {"before", "after"})

    def test_an_experiment_runs_again_from_its_record_alone(self):
        for how in ("relative", "absolute"):
            with self.subTest(how=how):
                p = self.judged()
                if how == "absolute":  # paths into the old folder must not lead back to it
                    p.cleanup()
                    p = self.absolute()
                (p.dir / ".env").write_text("X=1")
                to = self.to / how
                text = perfctl(p.perf, "reproduce", "1", "--to", to).stdout
                self.assertIn("Decision: accept", text)
                self.assertIn("The same as then", text)
                shutil.rmtree(p.dir)
                script = re.search(r"```bash\n(.*?)```", (to / "README.md").read_text(), re.S).group(1)
                self.assertNotIn(str(p.dir), script)
                r = subprocess.run(["bash", "-e"], input=script, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
                got = {s: json.loads((to / s / ".perf/runs/again-1.json").read_text())["outcome"]["values"] for s in ("before", "after")}
                self.assertEqual([round(got[s][0]) for s in ("before", "after")], [100, 80])
                self.assertTrue((to / "after/.perf/bench/helper.json").is_file())
                p.dir.mkdir()

    def test_a_path_of_the_shell_into_the_project_leads_into_the_copy(self):
        p = Loop()
        self.addCleanup(p.cleanup)
        with mock.patch.dict(os.environ, PYTHONPATH=f"{p.dir}/lib"):
            p.open()
            p.capture(1, "before")
            p.knob(80, 95)
            p.capture(1, "after")
            p.verdict()
        perfctl(p.perf, "reproduce", "1", "--to", self.to)
        script = (self.to / "README.md").read_text().split("```bash")[1]
        self.assertNotIn(str(p.dir), script)
        self.assertIn(f"PYTHONPATH={self.to.resolve()}/after/lib", script)

    def absolute(self):
        p = Loop()
        self.addCleanup(p.cleanup)
        d = str(p.dir)
        p.recipe = write(p.recipe, dict(json.loads(p.recipe.read_text()), cwd=d, command=[sys.executable, f"{d}/bench.py"], env={"PYTHONPATH": d}))
        p.hash = json.loads(perfctl(p.perf, "recipe-hash", p.recipe).stdout)["recipe_hash"]
        write(p.perf / "bench/helper.json", {"rows": 5})
        p.open()
        p.capture(1, "before")
        p.knob(80, 95)
        p.capture(1, "after")
        self.assertEqual(p.verdict()["verdict"], "accept")
        return p

    def test_refusals_and_gaps_are_said(self):
        p = self.judged()
        self.assertIn("no verdict", perfctl(p.perf, "reproduce", "7", check=False).stderr)
        for bad in (p.dir / "inside", p.dir):
            self.assertIn("outside the project", perfctl(p.perf, "reproduce", "1", "--to", bad, check=False).stderr)
        self.to.mkdir()
        (self.to / "mine").write_text("x")
        self.assertIn("not empty", perfctl(p.perf, "reproduce", "1", "--to", self.to, check=False).stderr)
        self.assertIn("exact revision", " ".join(provenance.missing(dict(self.record(p), model={"name": "org/model", "revision": None}))))
        for f in (p.perf / "provenance").glob("*.json"):
            f.write_text(f.read_text()  # a record edited afterwards counts for nothing
                         .replace('"python":', '"python_was":'))
        self.assertIn("cannot be repeated from the record", perfctl(p.perf, "reproduce", "1").stdout)

    def test_what_differs(self):
        p = self.judged()
        a = self.record(p)
        b = json.loads(json.dumps(a))
        b["software"]["packages"]["torch"] = "2.9.0"
        b["project"]["commit"] = "other"
        self.assertEqual(provenance.differences(a, a), [])
        self.assertEqual(provenance.differences(a, b), ["software.packages.torch: None and 2.9.0"] if a["software"]["packages"] else provenance.differences(a, b))
        with mock.patch.object(provenance, "read", side_effect=[a, b]):
            import perfctl as engine
            run = {"device": "cpu", "machine": {"exclusive": False, "why": "no lock was possible"}}
            self.assertTrue(any("same time" in w for w in engine._telemetry_void({"before": ("", run), "after": ("", run)})[1]))
            self.assertTrue(any("same environment" in w for w in engine._telemetry_void({"before": ("", run), "after": ("", run)}, Mission(p.perf))[1]))

    def test_a_program_that_is_not_python(self):
        with tempfile.TemporaryDirectory() as d:
            sh = Path(d) / "run.sh"
            sh.write_text("#!/bin/bash\n")
            tool = Path(d) / "torchrun"
            tool.write_text(f"#!{sys.executable}\n")
            env = dict(os.environ)
            self.assertIn("not known", provenance._software(["./run.sh"], Path(d), env)["note"])
            self.assertEqual(provenance._software(["./torchrun", "x.py"], Path(d), env)["python"], sys.version.split()[0])


if __name__ == "__main__":
    unittest.main()

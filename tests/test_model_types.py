"""The model-type layer: detection, the type in use, agents, the next step, the output check and fixed-output recipes."""
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import ROOT, Project, perfctl, write  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from aiperf import distmatch, heavycheck, modeltypes, recipes, roster  # noqa: E402
from aiperf.state import Mission  # noqa: E402

FIXTURES = {
    "llm_serving": {"serve.py": "from vllm import LLM\nllm = LLM('m')\n"},
    "classic_serving": {"serve.py": "import tritonclient.http as httpclient\n",
                        "model/config.json": json.dumps({"architectures": ["ViTForImageClassification"]})},
    "recommender": {"model.py": "import torchrec\nfrom torchrec import EmbeddingBagCollection\n"},
    "image_generation": {"gen.py": "from diffusers import StableDiffusionPipeline\n"},
    "training": {"train.py": "loss.backward()\noptimizer.step()\n"},
}


def put(root, files):
    for rel, text in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


class TestDetect(unittest.TestCase):
    def test_each_type_from_its_fixture(self):
        for t, files in FIXTURES.items():
            p = Project()
            self.addCleanup(p.cleanup)
            put(p.dir, files)
            det = modeltypes.detect(p.dir)
            self.assertEqual(det["type"], t, det)
            self.assertIn(det["confidence"], ("high", "medium"), det)

    def test_empty_project_is_unknown_and_serving_beats_training(self):
        p = Project()
        self.addCleanup(p.cleanup)
        self.assertIsNone(modeltypes.detect(p.dir)["type"])
        put(p.dir, dict(FIXTURES["training"], **FIXTURES["image_generation"]))
        det = modeltypes.detect(p.dir)
        self.assertEqual(det["type"], "image_generation")
        self.assertTrue(det["also_training"])

    def test_repo_examples(self):
        self.assertEqual(modeltypes.detect(ROOT / "examples" / "vllm")["type"], "llm_serving")
        self.assertEqual(modeltypes.detect(ROOT / "examples" / "serving")["type"], "classic_serving")

    def test_inventory_records_and_model_command_shows(self):
        p = Project()
        self.addCleanup(p.cleanup)
        put(p.dir, FIXTURES["recommender"])
        perfctl(p.perf, "inventory", check=False)
        self.assertEqual(json.loads((p.perf / "inventory" / "model.json").read_text())["type"], "recommender")
        shown = json.loads(perfctl(p.perf, "--json", "model", "show").stdout)
        self.assertIsNone(shown["type"])  # detected but the flag is off: nothing changes
        self.assertIn("flag is off", shown["source"])
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_MODEL_TYPES": "on"}):
            shown = json.loads(perfctl(p.perf, "--json", "model", "show").stdout)
        self.assertEqual(shown["type"], "recommender")
        self.assertIn("embedding", shown["profile"]["memory"])
        self.assertEqual(set(json.loads(perfctl(p.perf, "--json", "model", "types").stdout)), set(modeltypes.TYPES))


class TestEffectiveType(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def wl(self, **kw):
        write(self.p.perf / "workload.json", dict({"hardware": "8xH100", "gpus": 8, "nodes": 2}, **kw))

    def test_declared_wins_over_detected(self):
        write(self.p.perf / "inventory" / "model.json", {"type": "llm_serving", "confidence": "high"})
        self.wl(model_type="classic_serving")
        self.assertEqual(modeltypes.effective(Mission(self.p.perf), use_detected=True)["type"], "classic_serving")

    def test_low_confidence_is_not_used(self):
        write(self.p.perf / "inventory" / "model.json", {"type": "recommender", "confidence": "low"})
        self.assertIsNone(modeltypes.effective(Mission(self.p.perf), use_detected=True)["type"])


class TestRoster(unittest.TestCase):
    NEW = {"classic-model-serving", "recommender-systems", "generative-media"}

    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def offered(self, **wl):
        write(self.p.perf / "workload.json", dict({"hardware": "8xH100", "gpus": 8, "nodes": 2, "task": "serving"}, **wl))
        return {a["id"] for a in roster.applicable(Mission(self.p.perf))["applicable"]}

    def test_unknown_type_keeps_todays_roster(self):
        ids = self.offered()
        self.assertFalse(self.NEW & ids)
        self.assertTrue({"engine-tuning", "deployment", "serving-operations"} <= ids)

    def test_each_type_gets_its_specialist(self):
        self.assertIn("classic-model-serving", self.offered(model_type="classic_serving"))
        self.assertNotIn("engine-tuning", self.offered(model_type="classic_serving"))
        self.assertIn("recommender-systems", self.offered(model_type="recommender"))
        self.assertIn("generative-media", self.offered(model_type="image_generation"))
        llm = self.offered(model_type="llm_serving")
        self.assertIn("engine-tuning", llm)
        self.assertFalse(self.NEW & llm)

    def test_every_type_names_real_agents_and_recipe_kinds(self):
        ids = roster.agent_ids()
        for t, d in modeltypes.TYPES.items():
            self.assertTrue(set(d["agents"]) <= ids, t)
            self.assertTrue(set(d["recipe_kinds"]) <= set(recipes.KINDS), t)


class TestNextStepAndGuard(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)

    def test_next_asks_for_the_type_only_with_the_flag(self):
        self.assertNotIn("model type", json.loads(perfctl(self.p.perf, "--json", "next").stdout)["why"])
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_MODEL_TYPES": "on"}):
            res = json.loads(perfctl(self.p.perf, "--json", "next").stdout)
        self.assertEqual(res["action"], "inventory")
        self.assertIn("model type", res["why"])

    def check(self, model_type, mode="block"):
        wl = {"hardware": "8xH100", "gpus": 8, "nodes": 2, "engine": "triton"}
        if model_type:
            wl["model_type"] = model_type
        write(self.p.perf / "workload.json", wl)
        c = json.loads(self.p.contract(1, key="triton.fp16=on").read_text())
        c["change"]["layer"] = "quantization"
        path = write(self.p.perf / "contracts/001.json", c)
        with mock.patch.dict(os.environ, {"AIPERF_FLAG_DISTRIBUTION_GUARD": mode}):
            r = perfctl(self.p.perf, "contract", "check", str(path), check=False)
        return r.returncode, json.loads(r.stdout)

    def test_output_check_follows_the_type(self):
        code, res = self.check(None)  # unknown: as before, token wording
        self.assertEqual(code, 2)
        self.assertIn("token probabilities", res["errors"][0])
        code, res = self.check("classic_serving")
        self.assertEqual(code, 2)
        self.assertIn("class probabilities", res["errors"][0])
        code, res = self.check("image_generation")
        self.assertEqual(code, 0)
        self.assertTrue(any("not required" in w for w in res["warnings"]))

    def test_distmatch_reads_class_probabilities(self):
        ref = {f"x{i}": [{"token": "<input>", "logprob": -0.1, "top": {"cat": -0.1, "dog": -2.4}}] for i in range(20)}
        same = distmatch.judge(distmatch.compare(ref, ref))
        self.assertEqual(same["verdict"], "pass")
        f = self.p.dir / "ref.jsonl"
        g = self.p.dir / "cand.jsonl"
        f.write_text("".join(json.dumps({"id": f"x{i}", "probs": {"cat": -0.1, "dog": -2.4}}) + "\n" for i in range(20)))
        g.write_text("".join(json.dumps({"id": f"x{i}", "probs": {"cat": -2.0, "dog": -0.15} if i < 5 else {"cat": -0.1, "dog": -2.4}}) + "\n"
                             for i in range(20)))
        res = distmatch.judge(distmatch.compare_files(f, g))
        self.assertEqual(res["positions"], 20)
        self.assertEqual(res["dist_top1_agree"], 0.75)
        self.assertEqual(res["verdict"], "fail")


class _Stub(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"outputs": []}')

    def log_message(self, *a):
        pass


class TestFixedOutputRecipes(unittest.TestCase):
    def test_recipe_kinds_and_heavy_gate(self):
        inv = {"accelerator": {"status": "none"}, "display": {"graphical_session": False}}
        for kind in ("triton", "torchserve", "onnxruntime"):
            r = recipes.build(kind, inv, model="resnet")
            self.assertEqual(r["outcome_metric"], "latency_ms_p95")
            self.assertEqual(r["parse"]["outcome"], "latency_ms_p95")
        self.assertIn("tritonserver", " ".join(recipes.build("triton", inv, model="m")["command"]))
        for cmd in ("torchserve --start --model-store s", "bentoml serve svc:Svc", "mlflow models serve -m runs:/1/m",
                    "python3 bench_http.py --external --port 1 --path /p --body b.json"):
            self.assertFalse(heavycheck.decide(cmd)["allow"], cmd)

    def test_a_refused_run_of_the_missions_own_program_names_the_line_that_may_run(self):
        p = Project()
        self.addCleanup(p.cleanup)
        write(p.dir / ".perf/recipes/main.json", {"name": "light-main", "device": "cpu", "limits": {"memory_gb": 2.0, "vram_gb": 0}, "command": ["python3", "bench_it.py"]})
        no = heavycheck.decide("time python3 bench_it.py app --trials 1 2>&1 | tail -5", p.dir / ".perf")
        self.assertFalse(no["allow"])
        line = "perfctl guard --memory-gb 2 --device cpu -- python3 bench_it.py app --trials 1"
        self.assertIn(f"`{line}`", no["reason"])
        self.assertTrue(heavycheck.decide(line + " 2>&1 | tail -5", p.dir / ".perf")["allow"])
        self.assertNotIn("mission's own", heavycheck.decide("vllm serve m; python3 bench_it.py", p.dir / ".perf")["reason"])

    def test_bench_http_against_a_local_stub(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Stub)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        p = Project()
        self.addCleanup(p.cleanup)
        body = p.dir / "request.json"
        body.write_text("{}")
        out = subprocess.run([sys.executable, str(ROOT / "examples/serving/bench_http.py"), "--external", "--port", str(port),
                              "--health", "/", "--path", "/infer", "--body", str(body), "--requests", "30", "--concurrency", "3",
                              "--trials", "2", "--warmup", "5"], capture_output=True, text=True, timeout=60)
        rows = [json.loads(x) for x in out.stdout.splitlines()]
        self.assertEqual(len(rows), 2, out.stderr)
        self.assertEqual(rows[0]["error_rate"], 0.0)
        self.assertGreater(rows[0]["throughput_rps"], 0)
        self.assertLessEqual(rows[0]["latency_ms_p50"], rows[0]["latency_ms_p99"])


if __name__ == "__main__":
    unittest.main()

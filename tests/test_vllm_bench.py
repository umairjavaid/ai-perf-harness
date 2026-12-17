"""The vLLM serving benchmark against a fake Anthropic-compatible server (no model needed)."""
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "examples" / "vllm" / "serve_bench.py"
FAKE = Path(__file__).resolve().parent / "fake_anthropic_server.py"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ServeBenchTest(unittest.TestCase):
    def run_bench(self, extra=()):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"command": [sys.executable, str(FAKE), "fake-model"], "served_name": "local-coder",
                   "port": free_port(), "args": ["--delay", "0.001"], "startup_timeout_s": 30}
            Path(d, "serve.json").write_text(json.dumps(cfg))
            r = subprocess.run([sys.executable, str(BENCH), "--serve", str(Path(d, "serve.json")), "--trials", "3",
                                "--sessions", "2", "--turns", "2", "--system-words", "300", "--file-lines", "3",
                                "--log", str(Path(d, "server.log")), *extra],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            return [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")]

    def test_trials_report_serving_metrics(self):
        rows = self.run_bench()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(row["requests"], 4)
            for k in ("session_ms", "ttft_ms_p50", "ttft_ms_p90", "tpot_ms_p50", "e2e_ms_p50", "output_tok_s",
                      "prefix_cache_hit_rate", "prefill_tok_s", "server_mem_gb"):
                self.assertIn(k, row)
            self.assertGreater(row["session_ms"], 0)
            self.assertGreater(row["prefix_cache_hit_rate"], 0)
            self.assertEqual(row["quality_score"], 1.0)
            self.assertEqual(row["tool_call_rate"], 1.0)

    def test_server_is_stopped_after_the_run(self):
        self.run_bench(["--no-quality"])
        r = subprocess.run(["pgrep", "-f", str(FAKE)], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")

    def test_workload_is_deterministic(self):
        sys.path.insert(0, str(BENCH.parent))
        import serve_bench as sb
        self.assertEqual(sb.session_requests(1, 0, 3, 4), sb.session_requests(1, 0, 3, 4))
        self.assertEqual(sb.system_prompt(500), sb.system_prompt(500))
        self.assertEqual(len(sb.session_requests(0, 0, 3, 4)[-1]), 5)


if __name__ == "__main__":
    unittest.main()


class GpuMemoryArgsTest(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("serve_bench", BENCH)
        self.sb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.sb)

    def test_fraction_from_the_guard_is_passed_to_vllm(self):
        cmd = self.sb.gpu_memory_args(["vllm", "serve", "m"], {"AIPERF_GPU_MEMORY_FRACTION": "0.68"})
        self.assertEqual(cmd[-2:], ["--gpu-memory-utilization", "0.68"])

    def test_config_may_lower_but_not_raise_it(self):
        env = {"AIPERF_GPU_MEMORY_FRACTION": "0.68"}
        self.assertEqual(self.sb.gpu_memory_args(["vllm", "--gpu-memory-utilization", "0.9"], env)[-1], "0.68")
        self.assertEqual(self.sb.gpu_memory_args(["vllm", "--gpu-memory-utilization", "0.5"], env)[-1], "0.5")

    def test_cpu_backend_and_unguarded_runs_untouched(self):
        self.assertEqual(self.sb.gpu_memory_args(["vllm"], {}), ["vllm"])
        self.assertEqual(self.sb.gpu_memory_args(["vllm"], {"AIPERF_GPU_MEMORY_FRACTION": "0.6", "VLLM_MODE": "cpu"}), ["vllm"])

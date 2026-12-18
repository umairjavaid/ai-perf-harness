"""GPU profile tables: kernel, memory-copy and CUDA API time are read from nsys CSVs and PyTorch traces."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from aiperf import profiler  # noqa: E402

KERN = ("Time (%),Total Time (ns),Instances,Avg (ns),Med (ns),Min (ns),Max (ns),StdDev (ns),Name\n"
        "75.0,7500000,10,1,1,1,1,0,gemm_kernel\n25.0,2500000,10,1,1,1,1,0,add_kernel\n")
MEM = ("Time (%),Total Time (ns),Count,Avg (ns),Med (ns),Min (ns),Max (ns),StdDev (ns),Operation\n"
       "60.0,6000000,10,1,1,1,1,0,[CUDA memcpy Host-to-Device]\n40.0,4000000,10,1,1,1,1,0,[CUDA memcpy Device-to-Host]\n")
API = ("Time (%),Total Time (ns),Num Calls,Avg (ns),Med (ns),Min (ns),Max (ns),StdDev (ns),Name\n"
       "90.0,9000000,20,1,1,1,1,0,cudaMemcpy\n10.0,1000000,20,1,1,1,1,0,cudaLaunchKernel\n")


class TestGpuTables(unittest.TestCase):
    def test_kernel_csv(self):
        t = profiler.nsys_kernel_csv(KERN)
        self.assertEqual(t["unit"], "ns")
        self.assertEqual(t["samples"], 10_000_000)
        self.assertEqual(t["self"][0], {"frame": "gemm_kernel", "share": 0.75, "ns": 7_500_000})
        self.assertEqual(t["memcpy_ns"], 0)

    def test_memcpy_csv(self):
        t = profiler.nsys_kernel_csv(MEM)
        self.assertEqual(t["samples"], 0)
        self.assertEqual(t["memcpy_ns"], 10_000_000)
        self.assertEqual(t["memcpy"][0]["frame"], "[CUDA memcpy Host-to-Device]")

    def test_cuda_api_csv(self):
        t = profiler.nsys_kernel_csv(API)
        self.assertEqual(t["cuda_api_ns"], 10_000_000)
        self.assertEqual(t["cuda_api"][0]["frame"], "cudaMemcpy")
        self.assertEqual(t["self"], [])

    def test_copy_only_csv_is_readable(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mem.csv"
            p.write_text(MEM)
            self.assertIsNotNone(profiler.gpu_kernel_top(p))

    def test_torch_trace(self):
        events = [{"ph": "X", "cat": "kernel", "name": "k", "dur": 3},
                  {"ph": "X", "cat": "gpu_memcpy", "name": "Memcpy HtoD", "dur": 2},
                  {"ph": "X", "cat": "cuda_runtime", "name": "cudaStreamSynchronize", "dur": 5}]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "trace.json"
            p.write_text(json.dumps({"traceEvents": events}))
            t = profiler.gpu_kernel_top(p)
        self.assertEqual((t["samples"], t["memcpy_ns"], t["cuda_api_ns"]), (3000, 2000, 5000))

    def test_nsys_is_wrapped_with_full_command(self):
        self.assertIn("nsys", profiler.WRAPPED)


if __name__ == "__main__":
    unittest.main()

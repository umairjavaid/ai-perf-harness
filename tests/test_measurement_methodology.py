"""Regression coverage for elapsed-time attribution, guard aggregation and experiment design."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from aiperf import interaction, profiler, stoprules, timeline, verdict


class MeasurementTests(unittest.TestCase):
    def trace(self, events):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "trace.json"
        p.write_text(json.dumps({"traceEvents": events}))
        return p

    def test_overlap_is_not_summed_as_elapsed_time(self):
        def event(name, ts, dur):
            return dict(ph="X", cat="kernel", name=name, ts=ts, dur=dur, args={"device": 0})
        p = self.trace([event("target", 0, 8), event("target", 2, 4), event("other", 4, 6)])
        t = timeline.analyze(p, 0, 10, "0", ["target"])
        self.assertEqual((t["selected_us"], t["overlap_us"], t["selected_exclusive_gpu_us"]), (8, 4, 4))
        self.assertEqual(t["selected_exclusive_gpu_fraction"], 0.4)

    def test_trace_without_device_is_ambiguous(self):
        p = self.trace([dict(ph="X", cat="kernel", name="target", ts=0, dur=1)])
        with self.assertRaises(ValueError):
            timeline.analyze(p, 0, 10, "0", ["target"])

    def test_profile_category_name_collisions_are_added(self):
        p = self.trace([dict(ph="X", cat=c, name="same", dur=d) for c, d in
                        [("gpu_memcpy", 2), ("gpu_memset", 3), ("cuda_runtime", 4), ("cuda_driver", 5)]])
        t = profiler.torch_trace_kernels(p)
        self.assertEqual(t["memcpy_ns"], 5000)
        self.assertEqual(t["cuda_api_ns"], 9000)

    def test_device_time_cannot_establish_amdahl_ceiling(self):
        rows = stoprules.rank({"items": [{"name": "gemm", "share": 0.8, "share_basis": "device_time"}]})
        self.assertIsNone(rows[0]["ceiling_x"])
        rows = stoprules.rank({"items": [{"name": "gemm", "share": 0.5, "share_basis": "elapsed_exposed"}]})
        self.assertEqual(rows[0]["ceiling_x"], 2)

    def test_guard_spike_and_missing_trial_reject(self):
        c = {"guards": [{"name": "p99", "kind": "max", "limit": 100}]}
        a = {"guards": {"p99": 90}, "guard_ranges": {"p99": {"min": 80, "max": 120, "n": 3, "expected": 3}}}
        self.assertFalse(verdict._guards(c, {}, a)[0]["held"])
        a["guard_ranges"]["p99"].update(max=95, n=2)
        self.assertFalse(verdict._guards(c, {}, a)[0]["held"])

    def test_round_guard_cannot_be_hidden_by_median(self):
        c = {"guards": [{"name": "p99", "kind": "max", "limit": 100}]}
        a = {"guards": {"p99": 90}, "guard_rounds": [{"guards": {"p99": x}} for x in (90, 90, 130)]}
        self.assertFalse(verdict._guards(c, {}, a)[0]["held"])

    def mechanism(self, table, frame, kind, **flags):
        import importlib.util
        from types import SimpleNamespace
        from unittest import mock
        spec = importlib.util.spec_from_file_location("perfctl_test", Path(__file__).resolve().parents[1] / "scripts/perfctl.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "profile.top.json").write_text(json.dumps(table))
            args = SimpleNamespace(run=str(root / "run.json"), name="metric", iteration=1, phase="before",
                                   frame=[frame], kind=kind, kernel_ms=flags.get("kernel_ms", False),
                                   giga_instructions=False, count=False)
            with mock.patch.object(profiler, "find", return_value=[{"file": "profile.txt", "tool": "nsys"}]), \
                 mock.patch.object(mod, "load", return_value={}), mock.patch.object(mod, "write_json") as write, \
                 mock.patch.object(mod, "out"):
                mod.cmd_mechanism(args, SimpleNamespace(root=root))
                return write.call_args.args[1]["mechanism"]["metric"]

    def test_all_uses_full_total_not_top_rows(self):
        t = profiler._table({str(i): 1 for i in range(500)})
        self.assertEqual(self.mechanism(t, "ALL", "self", kernel_ms=True), 0.0005)

    def test_missing_copy_table_never_uses_kernel_rows(self):
        t = profiler._table({"copy_named_kernel": 1000})
        with self.assertRaises(SystemExit):
            self.mechanism(t, "copy", "memcpy", kernel_ms=True)

    def test_interaction(self):
        blocks = [dict(baseline=100, a=95, b=95, both=80) for _ in range(4)]
        self.assertEqual(interaction.analyze(blocks, "lower")["mean_interaction"], 10)
        with self.assertRaises(ValueError):
            interaction.analyze(blocks[:2], "lower")


if __name__ == "__main__":
    unittest.main()

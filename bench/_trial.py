"""One timed trial of a benchmark workload. Run by bench/run_workload.py, never by hand.

    python3 -I bench/_trial.py <workload.py> <seed> <preimport,...>

Heavy libraries named by the task are imported before the clock starts, so their
import cost is not counted. Everything else is: the workload module's import and
run(seed). On CUDA the device is synchronized before the clock stops. Prints one
JSON line: {"seconds": ..., "output": [...]}.
"""
import importlib
import importlib.util
import json
import sys
import time


def main():
    path, seed, pre = sys.argv[1], int(sys.argv[2]), [p for p in sys.argv[3].split(",") if p]
    torch = None
    for name in pre:
        mod = importlib.import_module(name)
        if name == "torch":
            torch = mod
    cuda = bool(torch is not None and torch.cuda.is_available())
    if cuda:
        torch.cuda.init()
        torch.cuda.synchronize()
    t0 = time.perf_counter()
    spec = importlib.util.spec_from_file_location("bench_workload", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_workload"] = mod  # so worker processes can find its functions
    spec.loader.exec_module(mod)
    out = mod.run(seed)
    if cuda:
        torch.cuda.synchronize()
    secs = time.perf_counter() - t0
    peak = torch.cuda.max_memory_allocated() / 2 ** 30 if cuda else None
    print(json.dumps({"seconds": secs, "output": [float(x) for x in out], "gpu_peak_gb": peak}))


if __name__ == "__main__":
    main()

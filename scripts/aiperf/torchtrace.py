"""Runs a Python program under the PyTorch profiler, in the program's own Python, and writes a trace after some seconds (used by aiperf/gpuprofile.py).

    python torchtrace.py OUT.json SECONDS script.py args...
    python torchtrace.py OUT.json SECONDS -m module args...

The clock starts when the program first uses the GPU. The run ends there: it is a sample for a profile, never a measurement of the program's time."""
import os
import runpy
import signal
import sys
import threading
import time


def main():
    out, seconds, what = sys.argv[1], float(sys.argv[2]), sys.argv[3:]
    import torch
    from torch.profiler import ProfilerActivity, profile
    if not torch.cuda.is_available():
        sys.exit("torchtrace: this PyTorch sees no GPU")
    seen = profile(activities=[ProfilerActivity.CPU, ProfilerActivity.CUDA])
    state = {"on": False, "done": False}
    me = os.getpid()

    def end(*_):
        if state["on"] and not state["done"] and os.getpid() == me:
            state["done"] = True
            seen.__exit__(None, None, None)
            seen.export_chrome_trace(out)
            print("torchtrace: the trace is written", file=sys.stderr, flush=True)
            sys.stdout.flush()
            os._exit(0)  # the rest of the run is not needed

    def begin(*_):
        if not state["on"] and os.getpid() == me:
            state["on"] = True
            seen.__enter__()
            signal.signal(signal.SIGALRM, end)
            signal.setitimer(signal.ITIMER_REAL, seconds)

    def wait():
        while not torch.cuda.is_initialized():
            time.sleep(0.02)
        os.kill(me, signal.SIGALRM)  # the main thread starts the profiler between two of its own steps

    signal.signal(signal.SIGALRM, begin)
    threading.Thread(target=wait, daemon=True).start()
    if what[0] == "-m":
        sys.argv = what[1:]
        sys.path.insert(0, os.getcwd())
        run = lambda: runpy.run_module(what[1], run_name="__main__", alter_sys=True)  # noqa: E731
    else:
        sys.argv = what
        sys.path[0] = os.path.dirname(os.path.abspath(what[0]))
        run = lambda: runpy.run_path(what[0], run_name="__main__")  # noqa: E731
    try:
        run()
    except SystemExit as e:
        if e.code not in (None, 0):
            raise
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    if not state["on"]:
        sys.exit("torchtrace: the program ended without using the GPU, or before the profiler could start")
    torch.cuda.synchronize()
    end()


if __name__ == "__main__":
    main()

"""Does a job that should need no GPU reach for one while it runs? (D-044)

Asked only when the machine has a GPU that cannot be used and nobody approved the CPU. Reading the code (`gpuprofile.sign_of_a_gpu`) misses a GPU library that another library loads, or one that is
chosen at run time. This looks at the job itself, from outside: which libraries its processes have mapped, which GPU devices they hold open, and what they print about a GPU that is not there.

A library that computes on a GPU counts also when it was only loaded to ask whether there is one: with the GPU out of reach, that question is where a program quietly takes the CPU. One that
only monitors (NVML) or only looks for drivers (the OpenCL and Vulkan loaders) does not count.

What it cannot see: inside a container or on another machine; a process that ends within about 50 ms (a library for a GPU takes longer to load); a library that is unloaded again between two looks; and nothing at all without /proc (macOS)."""
from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from pathlib import Path

EVERY = 0.02      # seconds between two looks, for as long as its own CPU time allows:
AT_FIRST = 0.010  # seconds of CPU time for the first moments, when a program loads its libraries,
SHARE = 0.01      # and 1% of one core after that
LIBRARY = re.compile(rb"/(lib(?:cuda|cudart|cublas|cudnn|cufft|cusparse|cusolver|nccl|cudf|cuml|tensorrt|torch_cuda|torch_hip|c10_cuda|c10_hip|amdhip64|hsa-runtime64|rocblas|amdocl64|igdrcl|ze_intel_gpu|"
                     rb"nvidia-opencl|nvidia-ptxjitcompiler|nvoptix|nvcuvid|nvidia-encode|onnxruntime_providers_(?:cuda|rocm|tensorrt))(?=[._-])[\w.+-]*)$", re.M)
DEVICE = re.compile(r"/dev/(?:nvidia-uvm|kfd|dxg|dri/renderD\d+)$")  # not /dev/nvidiactl and /dev/nvidia0: monitoring opens them too
SAYS = re.compile(r"CUDA initialization: |Torch not compiled with CUDA enabled|CUDA is not available|CUDA-enabled jaxlib is not installed|GPU will not be used|Could not find cuda drivers|"
                  r"provider '(?:CUDA|Tensorrt|ROCM)ExecutionProvider' is not in available|fall(?:ing|s)? back to (?:the )?CPU", re.I)


class ReachedForTheGpu(SystemExit):
    """The run is over and does not count. It ends the command like every refusal of perfctl; `stdout` and `stderr` are what the job had printed."""

    def __init__(self, text: str, stdout: str = "", stderr: str = ""):
        super().__init__(text)
        self.stdout, self.stderr = stdout, stderr


def possible() -> bool:
    return Path("/proc/self/maps").exists()


def _children(pid: int) -> list[int]:
    out = []
    with contextlib.suppress(OSError, ValueError):
        for task in os.listdir(f"/proc/{pid}/task"):
            with contextlib.suppress(OSError):
                out += [int(x) for x in Path(f"/proc/{pid}/task/{task}/children").read_text().split()]
    return out


def look(pid: int) -> str | None:
    """What this process has of a GPU now, or None. Raises OSError when the process may not be read or is gone."""
    maps = Path(f"/proc/{pid}/maps").read_bytes()
    if m := LIBRARY.search(maps):
        return f"loaded `{m.group(1).decode(errors='replace')}`"
    if not maps:
        raise ProcessLookupError(pid)  # it is ending
    for fd in os.listdir(f"/proc/{pid}/fd")[:256]:
        with contextlib.suppress(OSError):
            to = os.readlink(f"/proc/{pid}/fd/{fd}")
            if DEVICE.search(to):
                return f"opened `{to}`"
    return None


class Watch(threading.Thread):
    """Looks at the job's processes until it finds something or the job ends. `more()`: processes that the resource guard knows, such as one that left its parent."""

    def __init__(self, pid: int, more=lambda: ()):
        super().__init__(daemon=True)
        self.pid, self.more, self.looks, self.found, self._done = pid, more, 0, None, threading.Event()

    def _once(self) -> None:
        todo, seen = [self.pid, *self.more()], set()
        while todo and not self.found:
            pid = todo.pop()
            if pid in seen:
                continue
            seen.add(pid)
            todo += _children(pid)
            with contextlib.suppress(OSError):
                got = look(pid)
                self.looks += 1
                if got:
                    with contextlib.suppress(OSError):
                        got = f"its process `{Path(f'/proc/{pid}/comm').read_text().strip()}` {got}"
                    self.found = got

    def run(self) -> None:
        begun, spent = time.monotonic(), getattr(time, "thread_time", time.process_time)
        while not self.found and not self._done.is_set():
            self._once()
            self._done.wait(max(EVERY, (spent() - AT_FIRST) / SHARE - (time.monotonic() - begun)))

    def end(self, printed: str = "") -> dict:
        """The result, after the job has ended. `printed`: its output, where the guard has it."""
        self._done.set()
        self.join(timeout=5)
        said = None if self.found else SAYS.search(printed)
        return {"looks": self.looks, "found": self.found or (f"it printed `{' '.join(said.group(0).split())}`" if said else None)}


def in_words(reports: list[dict]) -> str:
    """What the watch can say for runs that count, for the record: never more than it saw."""
    seen = [r.get("gpu_watch") or {} for r in reports]
    if any(r.get("container") for r in reports):
        return "What runs inside its container could not be watched"
    if not all(w.get("looks") for w in seen):
        return "It could not be watched while it ran, because it was too short or may not be read"
    return f"While it ran, AIPERF looked {sum(w['looks'] for w in seen)} times and saw no GPU library or device in use"

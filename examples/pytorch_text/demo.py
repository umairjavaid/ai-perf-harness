#!/usr/bin/env python3
"""A whole light mission on a real PyTorch program, with real timings on this machine and no model call.

  python3 examples/pytorch_text/demo.py [--python PY] [--dir DIR]

What is real: the program, its training, every run, every timing, the answer check and each decision perfctl makes.
What is scripted: the changes in versions/, which Claude would have to find itself, and the confirmation of the goal,
which a person gives in a real mission. For the real thing, see README.md in this folder.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from scripted import arguments, mission  # noqa: E402

CHANGES = [
    ("1_short_context.py", "only look at the last 64 characters, so each step has less to compute", "generate"),
    ("2_kv_cache.py", "keep the keys and values of earlier characters, so each step computes only the new one", "generate"),
    ("3_batch.py", "run prompts of one length as one batch, so eight prompts share each step", "generate"),
    ("4_one_matrix.py", "compute all six heads with one matrix and PyTorch's own attention, so each step makes fewer calls", "generate"),
]

if __name__ == "__main__":
    a = arguments(__doc__)
    if subprocess.run([a.python, "-c", "import torch"], capture_output=True).returncode:
        sys.exit(f"{a.python} cannot import torch. Install PyTorch (the CPU build is enough) or name another Python with --python.")
    mission(HERE, a, "generate.py", ["train.py", "generate.py"], "train.py", "generate the same texts faster", "out.json",
            "continues all eight prompts by 120 characters", "2", CHANGES,
            ("start PyTorch without looking for extra device backends", "start-up",
             lambda python: ["env", "TORCH_DEVICE_BACKEND_AUTOLOAD=0", python, HERE / "parts.py"]),
            ["start-up", "load", "generate", "--why", "generate=the script has no further change prepared"])

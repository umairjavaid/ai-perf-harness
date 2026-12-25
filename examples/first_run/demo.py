#!/usr/bin/env python3
"""A whole light mission on a real PyTorch program, with real timings on this machine and no model call.

  python3 examples/first_run/demo.py [--python PY] [--dir DIR]

What is real: the program, its training, every run, every timing, the answer check and each decision perfctl makes.
What is scripted: the changes in versions/, which Claude would have to find itself, and the confirmation of the goal,
which a person gives in a real mission. For the real thing, see README.md in this folder.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PERFCTL = HERE.parent.parent / "scripts" / "perfctl.py"

CHANGES = [
    ("1_short_context.py", "only look at the last 64 characters, so each step has less to compute"),
    ("2_kv_cache.py", "keep the keys and values of earlier characters, so each step computes only the new one"),
    ("3_batch.py", "run prompts of one length as one batch, so eight prompts share each step"),
    ("4_one_matrix.py", "compute all six heads with one matrix and PyTorch's own attention, so each step makes fewer calls"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", default=sys.executable, help="a Python that can import torch (default: this one)")
    ap.add_argument("--dir", help="new folder for the project (default: a temporary folder, which is kept)")
    a = ap.parse_args()
    if subprocess.run([a.python, "-c", "import torch"], capture_output=True).returncode:
        sys.exit(f"{a.python} cannot import torch. Install PyTorch (the CPU build is enough) or name another Python with --python.")
    python = shutil.which(a.python) or a.python

    project = Path(a.dir or tempfile.mkdtemp(prefix="aiperf-first-run-")).resolve()
    project.mkdir(parents=True, exist_ok=True)
    if a.dir and any(project.iterdir()):
        sys.exit(f"{project} is not empty")
    for name in ("train.py", "generate.py"):
        shutil.copy(HERE / name, project)

    def run(title, *cmd):
        print(f"\n== {title}", flush=True)
        r = subprocess.run([str(c) for c in cmd], cwd=project, text=True, stdout=subprocess.PIPE)
        if r.returncode:
            sys.exit(f"{r.stdout}\nfailed: {' '.join(map(str, cmd))}\nproject folder: {project}")
        return r.stdout

    def perfctl(title, *args):
        out = run(f"{title}: perfctl {args[0]}", sys.executable, PERFCTL, "--perf-dir", project / ".perf", "--json", *args)
        try:
            return json.loads(out)
        except ValueError:
            return {}

    def parts(title):
        out = perfctl(title, "time", "--", python, HERE / "parts.py")
        print("   " + ", ".join(f"{part} {seconds:.2f} s" for part, seconds in out["recorded"].items()))

    print(f"project folder: {project}")
    print(run("train the model (about a minute)", python, "train.py"), end="")
    perfctl("open the mission", "start", "generate the same texts faster", "--run", f"{python} generate.py", "--output", "out.json",
            "--keep", "continues all eight prompts by 120 characters", "--device", "cpu", "--memory-gb", "2")
    perfctl("confirm the goal (a person does this in a real mission)", "confirm-slo", "--by", "first-run-demo")
    base = perfctl("time the original", "measure")
    print(f"   {base['original']:.2f} s")
    parts("where the time goes")
    for name, why in CHANGES:
        shutil.copy(HERE / "versions" / name, project / "generate.py")
        res = perfctl(why, "check", why, "--part", "generate", "--less", "none")
        print(f"   {res['verdict']}: {res['reason']}")
        if res["verdict"] == "kept":
            parts("where the time goes now")
    res = perfctl("try the largest part that is left", "time", "--tried", "start PyTorch without looking for extra device backends",
                  "--part", "start-up", "--", "env", "TORCH_DEVICE_BACKEND_AUTOLOAD=0", python, HERE / "parts.py")
    before, after = res["parts"][0]["best_version"], res["parts"][0]["attempt"]
    print(f"   start-up {before:.2f} s, with the attempt {after:.2f} s")
    # After a kept change perfctl wants another attempt at that part, or a reason. Claude would go on; this script has no more ideas.
    perfctl("list what is left", "left", "start-up", "load", "generate", "--why", "generate=the script has no further change prepared")
    end = perfctl("time the original and the best version once more in turn", "close")
    both = end["original_and_best_in_turn"]
    print(f"   {both}")
    print(f"\nreport: {project / '.perf/reports/report.md'}")


if __name__ == "__main__":
    main()

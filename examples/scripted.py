"""Runs a whole light mission on a sample program with real timings and prepared changes, for the demo.py files. No model call."""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PERFCTL = Path(__file__).resolve().parent.parent / "scripts" / "perfctl.py"


def arguments(doc):
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", default=sys.executable, help="the Python that runs the sample program (default: this one)")
    ap.add_argument("--dir", help="new folder for the project (default: a temporary folder, which is kept)")
    return ap.parse_args()


def mission(here, a, program, files, prepare, goal, output, keep, memory_gb, changes, attempt, left):
    """changes: (file in versions/, why, part). attempt: (what, part, command) for the largest part left. left: the arguments of `perfctl left`."""
    python = shutil.which(a.python) or a.python
    project = Path(a.dir or tempfile.mkdtemp(prefix="aiperf-first-run-")).resolve()
    project.mkdir(parents=True, exist_ok=True)
    if a.dir and any(project.iterdir()):
        sys.exit(f"{project} is not empty")
    for name in files:
        shutil.copy(here / name, project)

    def run(title, *cmd, may_fail=False):
        print(f"\n== {title}", flush=True)
        r = subprocess.run([str(c) for c in cmd], cwd=project, text=True, stdout=subprocess.PIPE)
        if r.returncode and may_fail:
            return ""
        if r.returncode:
            sys.exit(f"{r.stdout}\nfailed: {' '.join(map(str, cmd))}\nproject folder: {project}")
        return r.stdout

    def perfctl(title, *args, may_fail=False):
        out = run(f"{title}: perfctl {args[0]}", sys.executable, PERFCTL, "--perf-dir", project / ".perf", "--json", *args, may_fail=may_fail)
        try:
            return json.loads(out)
        except ValueError:
            return {}

    def parts(title):
        for _ in range(3):  # on a busy machine the parts can add up to more than the measured run, and perfctl then does not record them
            out = perfctl(title, "time", "--", python, here / "parts.py")
            if "recorded" in out:
                break
        print("   " + (", ".join(f"{part} {seconds:.2f} s" for part, seconds in out["recorded"].items()) if "recorded" in out else "not recorded, the machine is too busy"))

    print(f"project folder: {project}")
    print(run(f"prepare: {prepare}", python, prepare), end="")
    perfctl("open the mission", "start", goal, "--run", f"{python} {program}", "--output", output, "--keep", keep,
            "--device", "cpu", "--memory-gb", memory_gb)
    perfctl("confirm the goal (a person does this in a real mission)", "confirm-slo", "--by", "first-run-demo")
    base = perfctl("time the original", "measure")
    print(f"   {base['original']:.2f} s")
    parts("where the time goes")
    for name, why, part in changes:
        shutil.copy(here / "versions" / name, project / program)
        res = perfctl(why, "check", why, "--part", part, "--less", "none", "--does", f"{program} still {keep}")
        print(f"   {res['verdict']}: {res['reason']}")
        if res["verdict"] == "kept":
            parts("where the time goes now")
    if attempt:
        what, part, command = attempt
        res = perfctl("try the largest part that is left", "time", "--tried", what, "--part", part, "--", *command(python))
        before, after = res["parts"][0]["best_version"], res["parts"][0]["attempt"]
        print(f"   {part} {before:.2f} s, with the attempt {after:.2f} s")
    # After a kept change perfctl wants another attempt at that part, or a reason. Claude would go on; this script has no more ideas.
    perfctl("list what is left", "left", *left)
    end = perfctl("time the original and the best version once more in turn", "close", may_fail=True)
    for _ in range(2):  # on a busy machine the parts may not add up to the whole run, and `close` asks for more ideas twice, then it names what is open
        if end:
            break
        parts("where the time goes, again")
        perfctl("list what is left", "left", *left)
        end = perfctl("time the original and the best version once more in turn", "close", may_fail=True)
    if not end:
        sys.exit(f"the mission could not be closed. Project folder: {project}")
    print(f"   {end['original_and_best_in_turn']}")
    print(f"\nreport: {project / '.perf/reports/report.md'}")

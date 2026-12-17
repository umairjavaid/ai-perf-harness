#!/usr/bin/env python3
"""Build and time a real-problem case's app in Docker, with the case's fixed machine limits.

    python3 bench/real_run.py WORKDIR [--trials 5] [--build-only] [--print-output]
    python3 bench/real_run.py WORKDIR --profile py-spy|callgrind --profile-out .perf/profiles/001-before-py-spy.txt

WORKDIR holds the app as the user deploys it: a Dockerfile, the app's files and deploy.json
({"env": {...}, "shm_size": "64m"}; both optional). The machine is not the harness's to change: CPU and memory
limits come from WORKDIR/.case.json, written by `bench/real.py prepare`, and the run has no network.

Each trial is one `docker run` of the built image; one JSON line per trial with "seconds" (wall time of the run),
"ok", "output_sha" (a digest of the app's last stdout line) and "output_matches" (1 when it equals the original
app's output, recorded by `bench/real.py prepare`; use it as a guard with min 1). Use it as a perfctl recipe:
parse.outcome "seconds". The image is rebuilt only when the files change (Docker's cache).

--profile runs the app once inside its container with a profiler: py-spy (raw collapsed stacks, for Python apps)
or valgrind's callgrind (annotated text, for native binaries, where perf has no access inside a container). py-spy
is the host's static binary mounted into the app's own image; callgrind is added in a derived image. Register the result with perfctl:
    perfctl profile --iteration 1 --phase before --tool py-spy --out .perf/profiles/001-before-py-spy.txt \
        --memory-gb 2 --device cpu -- python3 bench/real_run.py WORKDIR --profile py-spy --profile-out .perf/profiles/001-before-py-spy.txt
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")


def tag_for(work: Path) -> str:
    return "aiperf-real-" + hashlib.sha256(str(work.resolve()).encode()).hexdigest()[:12]


def build(work: Path) -> tuple[bool, str]:
    args = ["docker", "build", "-q", "--network", "host", "-t", tag_for(work)]
    for k in PROXY_KEYS:
        if os.environ.get(k):
            args += ["--build-arg", f"{k}={os.environ[k]}"]
    r = subprocess.run(args + [str(work)], capture_output=True, text=True, timeout=1800)
    return r.returncode == 0, (r.stderr or r.stdout)[-2000:]


def run_once(work: Path, case: dict, deploy: dict) -> dict:
    lim = case.get("limits", {})
    args = ["docker", "run", "--rm", "--network", "none", "--cpus", str(lim.get("cpus", 1)),
            "-m", f"{lim.get('memory_gb', 2)}g", "--memory-swap", f"{lim.get('memory_gb', 2)}g"]
    if deploy.get("shm_size"):
        args += ["--shm-size", str(deploy["shm_size"])]
    for k, v in (deploy.get("env") or {}).items():
        args += ["-e", f"{k}={v}"]
    t = time.perf_counter()
    r = subprocess.run(args + [tag_for(work)], capture_output=True, text=True, timeout=float(case.get("timeout_s", 600)))
    secs = time.perf_counter() - t
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    last = lines[-1] if lines else ""
    sha = hashlib.sha256(last.encode()).hexdigest()[:16]
    res = {"seconds": round(secs, 4), "ok": r.returncode == 0 and bool(last), "returncode": r.returncode,
           "output": last, "output_sha": sha, "stderr": r.stderr[-500:]}
    if case.get("expected_output_sha"):
        res["output_matches"] = int(sha == case["expected_output_sha"])  # guard metric: 1 = same output as the original
    return res


def image_cmd(tag: str) -> list:
    r = subprocess.run(["docker", "image", "inspect", tag, "--format", "{{json .Config.Entrypoint}}|{{json .Config.Cmd}}"],
                       capture_output=True, text=True, check=True)
    ep, cmd = (json.loads(x) or [] for x in r.stdout.strip().split("|"))
    return ep + cmd


def _host_pyspy() -> str | None:
    import shutil
    p = shutil.which("py-spy")
    return os.path.realpath(p) if p else None


def profile(work: Path, case: dict, deploy: dict, tool: str, out: Path, idle: bool = False) -> int:
    """py-spy: the host's static py-spy binary is mounted into the app's own image (works on glibc and musl images,
    with no network). callgrind: valgrind is added in a derived image (apt, for Ubuntu-based images)."""
    import tempfile
    base = tag_for(work)
    cmd = image_cmd(base)
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    lim = case.get("limits", {})
    run = ["docker", "run", "--rm", "--network", "none", "--cap-add", "SYS_PTRACE", "--user", "0", "--cpus",
           str(lim.get("cpus", 1)), "-m", f"{lim.get('memory_gb', 2)}g", "-v", f"{out.parent}:/prof"]
    if deploy.get("shm_size"):
        run += ["--shm-size", str(deploy["shm_size"])]
    for k, v in (deploy.get("env") or {}).items():
        run += ["-e", f"{k}={v}"]
    timeout = float(case.get("timeout_s", 600))
    if tool == "py-spy":
        host = _host_pyspy()
        if not host:
            print(json.dumps({"ok": False, "error": "py-spy is not installed on the host (pip install py-spy)"}))
            return 2
        run += ["-v", f"{host}:/opt/py-spy:ro"]
        r = None
        for native in (["--native"], []):  # native unwinding fails on some images (musl): fall back to Python frames
            if out.exists():
                out.unlink()
            inner = ["record", "--subprocesses", *native, *(["--idle"] if idle else []), "-f", "raw", "-r", "100",
                     "-o", f"/prof/{out.name}", "--"] + cmd
            r = subprocess.run(run + ["--entrypoint", "/opt/py-spy", base] + inner, capture_output=True, text=True,
                               timeout=timeout * 3)
            if r.returncode == 0 and out.is_file() and out.stat().st_size:
                break
    else:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Dockerfile").write_text(
                f"FROM {base}\nUSER root\nRUN apt-get update && apt-get install -y --no-install-recommends valgrind "
                "&& rm -rf /var/lib/apt/lists/*\n")
            args = ["docker", "build", "-q", "--network", "host", "-t", base + "-prof"]
            for k in PROXY_KEYS:
                if os.environ.get(k):
                    args += ["--build-arg", f"{k}={os.environ[k]}"]
            b = subprocess.run(args + [tmp], capture_output=True, text=True, timeout=1800)
            if b.returncode:
                print(json.dumps({"ok": False, "error": "valgrind could not be added to the image", "log": b.stderr[-1500:]}))
                return 2
        sh = (f"valgrind --tool=callgrind --callgrind-out-file=/tmp/cg.out {' '.join(cmd)} >/dev/null && "
              f"callgrind_annotate --inclusive=yes /tmp/cg.out > /prof/{out.name}")
        r = subprocess.run(run + ["--entrypoint", "sh", base + "-prof", "-c", sh], capture_output=True, text=True,
                           timeout=timeout * 60)
    ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
    print(json.dumps({"ok": ok, "tool": tool, "out": str(out), "stderr": r.stderr[-800:]}))
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workdir")
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--build-only", action="store_true")
    ap.add_argument("--print-output", action="store_true", help="also print the app's last output line")
    ap.add_argument("--profile", choices=["py-spy", "callgrind"], help="run once under this profiler inside the container")
    ap.add_argument("--idle", action="store_true", help="py-spy: also sample threads blocked in system calls (waits on sockets, locks)")
    ap.add_argument("--profile-out", help="file the profile is written to (with --profile)")
    a = ap.parse_args(argv)
    work = Path(a.workdir)
    case = json.loads((work / ".case.json").read_text())
    deploy = json.loads((work / "deploy.json").read_text()) if (work / "deploy.json").exists() else {}
    ok, log = build(work)
    if not ok:
        print(json.dumps({"ok": False, "error": "docker build failed", "log": log}))
        return 2
    if a.build_only:
        return 0
    if a.profile:
        if not a.profile_out:
            ap.error("--profile needs --profile-out")
        return profile(work, case, deploy, a.profile, Path(a.profile_out), a.idle)
    for _ in range(a.trials):
        r = run_once(work, case, deploy)
        if not a.print_output:
            r.pop("output")
        print(json.dumps(r), flush=True)
        if not r["ok"]:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

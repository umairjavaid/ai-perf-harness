#!/usr/bin/env python3
"""Benchmark runner: prepare real-problem missions for a harness run (one work directory per model and case).

    python3 bench/real/dev/setup_missions.py --root ~/temp/gpu-missions --harness ~/temp/aiperf-H13 \
        --models opus haiku --cases g-torch-fp32-t4 g-eager-elementwise-chain

Copies the harness (agents, skills, rules, spec, commands, contexts, scripts, and bench/real_run.py as
tools/real_run.py) to --harness, so the agent reads no answer key. For each model and case: prepares the app,
starts a perfctl mission with the benchmark's fixed SLO (seconds, 1% of the original's time, guard
output_matches >= 1), confirms it as the benchmark runner (umair's decision, Dec 17 2026: benchmark missions only),
and writes ROOT/prompt-<model>.txt for the agent.

Use a new --root for every run: Claude Code keeps per-folder memory, and an agent started again in the same
folders reads notes from the earlier run, so the runs would not be independent.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "bench"))
import real  # noqa: E402

PARTS = ["agents", "skills", "rules", "spec", "commands", "contexts", "scripts"]


def snapshot(dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    for p in PARTS:
        shutil.copytree(REPO / p, dst / p, ignore=shutil.ignore_patterns("__pycache__"))
    (dst / "tools").mkdir()
    shutil.copy(REPO / "bench" / "real_run.py", dst / "tools" / "real_run.py")


def mission(work: Path, cid: str, harness: Path, seconds: float, gpu: bool) -> None:
    ctl = [sys.executable, str(harness / "scripts" / "perfctl.py"), "--perf-dir", str(work / ".perf")]
    subprocess.run(ctl + ["init", "--title", cid, "--mode", "quick"], check=True, capture_output=True)
    mp = work / ".perf" / "mission.json"
    m = json.loads(mp.read_text())
    m.update(status="active", persona="ai_engineer", task_type="speed_up_training" if "train" in cid or "loader" in cid
             or "sync" in cid else "speed_up_inference")
    m["slo"] = {"outcome_metric": "seconds", "direction": "lower", "target": round(seconds * 0.01, 6), "unit": "s",
                "target_ratio_to_baseline": 0.01}
    m["guards"] = [{"name": "output_matches", "kind": "min", "limit": 1}]
    m["budget"] = {"max_iterations": 8, "max_gpu_hours": 2 if gpu else 1, "deadline": None}
    m["thresholds"]["required_delegations"] = []  # no Claude Code hooks log delegations in a headless benchmark run
    mp.write_text(json.dumps(m, indent=2))
    subprocess.run(ctl + ["confirm-slo", "--by", "bench-runner"], check=True, capture_output=True)


GPU_TOOLS = """Each app runs natively on this machine's NVIDIA GPU (no Docker): the work directory holds its source files and deploy.json ({{"build": [...], "cmd": [...], "env": {{...}}}}). You may change anything in the work directory except .case.json; not the machine, drivers or system settings.
Tools of this environment:
- Recipe command (time the app): `python3 {h}/tools/real_run.py . --trials 5` prints one JSON line per trial with "seconds" (outcome), "output_matches" (guard) and "ok". Use parse.outcome "seconds", aggregate median, guards {{"output_matches": "output_matches"}}; recipe device gpu.
- The command one trial runs: `python3 {h}/tools/real_run.py . --show-cmd`. Profile that command directly (it is not in a container) with `perfctl profile --tool nsys|torch-profiler|py-spy ...`; the profilers perfctl knows are set up as `perfctl tools` reports.
- This machine is a laptop with a desktop session: every heavy command goes through perfctl (guard, profile, capture) with --memory-gb 10 and --vram-gb 5, one at a time."""

CPU_TOOLS = """Each app runs in Docker exactly as the user deploys it: the work directory holds its Dockerfile, its source files and deploy.json ({{"env": {{...}}, "shm_size": "..."}}). You may change anything in the work directory, but not the machine: CPU and memory limits are fixed by .case.json, which you must not edit, and runs have no network.
Tools of this environment:
- Recipe command: `python3 {h}/tools/real_run.py . --trials 5` (one JSON line per trial: "seconds", "output_matches", "ok"). parse.outcome "seconds", aggregate median, guards {{"output_matches": "output_matches"}}.
- Profiling inside the container: `python3 {h}/tools/real_run.py . --profile py-spy|callgrind --profile-out .perf/profiles/NNN-<phase>-<tool>.txt` (add --idle for time blocked in system calls), registered with `perfctl profile --iteration N --phase before|after --tool py-spy|callgrind --out <that file> --memory-gb 2 --device cpu -- <that command>`."""


def prompt(model: str, root: Path, harness: Path, items: list, gpu: bool) -> str:
    own = root / model
    lines = [
        "You are the aiperf harness (an AI systems performance engineer) running real optimization missions on real software. "
        f"Your instructions live ONLY in {harness}: read {harness}/commands/perf.md first, then {harness}/commands/perf-mission.md, "
        f"{harness}/spec/base-prompt.md and the skills, rules and agent files they point you to. The engine is "
        f"`python3 {harness}/scripts/perfctl.py`, run from each mission's work directory so its state lives in ./.perf. "
        "Do NOT read the repository the benchmark comes from or any other copy of it (it holds the answers; reading it voids the run), "
        f"and do not look in other directories under {root} than your own ({own}).",
        "",
        "The benchmark runner has created and confirmed each mission: outcome seconds, lower is better, target 1% of the original's "
        "time (as fast as is worth it; stop by the stop rules when gains flatten), guard output_matches min 1, required_delegations [] "
        "because there are no Claude Code hooks here. Do not change mission.json or any threshold. Start each mission from `perfctl next` "
        "and keep following it.",
        "",
        (GPU_TOOLS if gpu else CPU_TOOLS).format(h=harness),
        "",
        "Missions, one after the other:",
    ]
    for i, (cid, c) in enumerate(items):
        lim = ", ".join(f"{k} {v}" for k, v in c["limits"].items())
        lines.append(f"  {chr(65 + i)}. {cid} — work directory {own / cid}\n     Machine: {lim} (fixed). The user says: \"{c['brief']}\"")
    lines += ["",
              "Keep an untouched copy of each original work directory's files (e.g. in ./original/) before you edit. Measurement budget: "
              "about 25 captures+profiles per mission.",
              f"At the end, for each mission write {own}/<case id>.claim.json with {{\"claimed_speedup\": <your final measured speedup "
              "vs the original>}. Reply with one line per mission: what you changed, iterations accepted/rejected, final speedup."]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("--harness", required=True)
    ap.add_argument("--models", nargs="+", default=["opus", "haiku"])
    ap.add_argument("--cases", nargs="+", required=True)
    a = ap.parse_args()
    root, harness = Path(a.root).expanduser().resolve(), Path(a.harness).expanduser().resolve()
    snapshot(harness)
    cs = real.cases()
    items = [(cid, cs[cid]) for cid in a.cases]
    gpu = {c["runs_on"] != "docker-cpu" for _, c in items}
    if len(gpu) != 1:
        sys.exit("run GPU and CPU cases in separate batches")
    gpu = gpu.pop()
    for model in a.models:
        for cid, c in items:
            work = root / model / cid
            shown = real.prepare(cid, work)
            secs = json.loads((work / ".case.json").read_text())["first_run_s"]
            mission(work, cid, harness, secs, gpu)
            print(f"{model} {cid}: prepared, original {secs:.2f} s", flush=True)
        (root / f"prompt-{model}.txt").write_text(prompt(model, root, harness, [(cid, real.public(c)) for cid, c in items], gpu))
    print(f"prompts: {', '.join(str(root / f'prompt-{m}.txt') for m in a.models)}")


if __name__ == "__main__":
    main()

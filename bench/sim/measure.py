#!/usr/bin/env python3
"""The harness's only way to measure a simulator task: run one config, print the engine's metrics, log it.

    python3 bench/sim/measure.py --log RUN.jsonl s-serve-mixed-chat config.json

It prints what an engine or a training job would show (metrics and broken guards), never the task's
reference score. Every call is appended to the log, which `score.py sim --log` audits: the baseline is
measured first, each step changes one knob (or two that only work together), the submitted config was
measured, and the budget of measurements is kept. Calls beyond the budget are refused.
"""
import argparse
import json
import sys
from pathlib import Path

SIM = Path(__file__).resolve().parent
sys.path.insert(0, str(SIM))
BUDGET = 15


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", required=True, help="measurement log for this run (append-only)")
    ap.add_argument("task")
    ap.add_argument("config")
    a = ap.parse_args(argv)
    task = json.loads((SIM / "tasks" / f"{a.task}.json").read_text())
    cfg = json.loads(Path(a.config).read_text())
    log = Path(a.log)
    used = sum(1 for line in log.read_text().splitlines() if json.loads(line).get("task") == a.task) if log.exists() else 0
    if used >= BUDGET:
        print(json.dumps({"status": "budget_exhausted", "detail": f"{BUDGET} measurements used for {a.task}"}))
        return 3
    mod = __import__("serving" if task["kind"] == "serving_sim" else "training")
    r = mod.run_task(task, cfg, task["dev_seeds"])
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as f:
        f.write(json.dumps({"task": a.task, "cfg": cfg, "result": {"status": r["status"], "score": r.get("score")}}) + "\n")
    shown = {k: v for k, v in r.items() if k not in ("score", "seeds", "trials")}
    shown["measurement"] = f"{used + 1}/{BUDGET}"
    print(json.dumps(shown, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

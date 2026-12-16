#!/usr/bin/env python3
"""Time a real Claude Code task served by the local model.

Copies fixture/ (a tiny repo with a failing test) to a fresh directory, runs `claude -p` with the
Anthropic endpoint pointed at the local server, then checks whether the test passes. Prints one JSON
line per trial: wall_s, success, num_turns, and Claude Code's own duration_api_ms when reported.

  python3 cc_task.py --url http://127.0.0.1:8000 --model local-coder --claude /path/to/claude --trials 3
Run it against the before deployment and the after deployment with the same flags.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TASK = ("The test in test_calc.py fails. Read calc.py, fix the bug with the Edit tool, "
        "then run `python3 test_calc.py` with Bash to confirm it prints ok.")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--model", default="local-coder")
    p.add_argument("--claude", default="claude")
    p.add_argument("--trials", type=int, default=3)
    p.add_argument("--max-turns", type=int, default=10)
    p.add_argument("--timeout", type=float, default=1800)
    a = p.parse_args(argv)
    fixture = Path(__file__).resolve().parent / "fixture"
    env = dict(os.environ, ANTHROPIC_BASE_URL=a.url, ANTHROPIC_API_KEY="dummy", ANTHROPIC_AUTH_TOKEN="dummy",
               ANTHROPIC_DEFAULT_OPUS_MODEL=a.model, ANTHROPIC_DEFAULT_SONNET_MODEL=a.model,
               ANTHROPIC_DEFAULT_HAIKU_MODEL=a.model, ANTHROPIC_MODEL=a.model, ANTHROPIC_SMALL_FAST_MODEL=a.model,
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_TELEMETRY="1")
    for k in ("CLAUDE_CODE_OAUTH_TOKEN",):
        env.pop(k, None)
    for t in range(a.trials):
        work = Path(tempfile.mkdtemp(prefix="cc_task_"))
        shutil.copytree(fixture, work, dirs_exist_ok=True)
        cmd = [a.claude, "-p", TASK, "--output-format", "json", "--model", a.model, "--max-turns", str(a.max_turns),
               "--allowedTools", "Read,Edit,Bash(python3 test_calc.py)", "--permission-mode", "acceptEdits"]
        t0 = time.time()
        try:
            r = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=a.timeout)
            out, rc = r.stdout, r.returncode
        except subprocess.TimeoutExpired:
            out, rc = "", "timeout"
        wall = time.time() - t0
        meta = {}
        try:
            meta = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except ValueError:
            pass
        test = subprocess.run([sys.executable, "test_calc.py"], cwd=work, capture_output=True, text=True)
        row = {"trial": t, "wall_s": round(wall, 1), "success": int(test.returncode == 0 and "ok" in test.stdout),
               "exit": rc, "num_turns": meta.get("num_turns"), "duration_api_ms": meta.get("duration_api_ms"),
               "workdir": str(work)}
        if rc not in (0, "timeout") and not meta:
            row["stderr"] = (r.stderr or "")[-500:]
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
